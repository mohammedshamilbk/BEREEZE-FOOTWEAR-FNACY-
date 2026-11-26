# pos_billing/sync_client/outbox.py
"""
Transactional outbox queue & sync state manager for local SQLite POS systems.

Captures inserts, updates, deletes (as soft deletes), and stock deltas inside
the same SQLite transaction as the local write so no mutation is ever lost
even if the shop loses power or internet immediately after saving a bill.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from .config import load_sync_config
from .migrations import SYNC_TABLES

logger = logging.getLogger(__name__)

# Master data tables eligible for central-to-branch pull updates
PULL_APPLY_TABLES = {
    "item_master",
    "customer",
    "supplier",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def normalize_ts(value: Any) -> str:
    """Convert any timestamp string/object to sortable UTC ISO-8601 format."""
    if not value:
        return utc_now_iso()
    s = str(value).strip()
    if s.endswith("Z") and "T" in s:
        return s
    for fmt in (
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(s[:26], fmt)
            return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        except ValueError:
            continue
    return utc_now_iso()


def get_branch_id(conn: sqlite3.Connection) -> str:
    cfg = load_sync_config()
    if cfg.branch_code:
        return cfg.branch_code
    try:
        cur = conn.cursor()
        row = cur.execute("SELECT value FROM sync_state WHERE key='branch_code'").fetchone()
        if row and row[0]:
            return str(row[0])
    except Exception:
        pass
    return "BR-001"


def _row_to_dict(cur: sqlite3.Cursor, row: Any) -> Dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, sqlite3.Row):
        return dict(row)
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def fetch_row_meta(
    cur: sqlite3.Cursor, table: str, pk_col: str, pk_val: Any
) -> Optional[Dict[str, Any]]:
    """Fetch a row as a dict before/after a write."""
    cur.execute(f'SELECT * FROM "{table}" WHERE "{pk_col}" = ?', (pk_val,))
    row = cur.fetchone()
    return _row_to_dict(cur, row) if row else None


def resolve_uuid(
    cur: sqlite3.Cursor, table: str, pk_col: str, pk_val: Any
) -> Optional[str]:
    if not pk_val:
        return None
    try:
        cur.execute(f'SELECT uuid FROM "{table}" WHERE "{pk_col}" = ?', (pk_val,))
        row = cur.fetchone()
        return str(row[0]) if row and row[0] else None
    except Exception:
        return None


def stamp_row_sync_meta(
    cur: sqlite3.Cursor,
    table: str,
    pk_col: str,
    pk_val: Any,
    branch_id: str,
    preserved_uuid: Optional[str] = None,
    synced: int = 0,
    is_deleted: int = 0,
    updated_at: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Ensure uuid, updated_at, synced, branch_id, is_deleted are populated on a row.
    Preserves existing UUID when SQLite INSERT OR REPLACE replaces a row.
    """
    ts = updated_at or utc_now_iso()
    existing = fetch_row_meta(cur, table, pk_col, pk_val)
    row_uuid = preserved_uuid or (existing.get("uuid") if existing else None) or str(uuid.uuid4())
    cur.execute(
        f'UPDATE "{table}" SET uuid=?, updated_at=?, synced=?, branch_id=?, is_deleted=? '
        f'WHERE "{pk_col}"=?',
        (row_uuid, ts, synced, branch_id, is_deleted, pk_val),
    )
    return row_uuid, ts


def enqueue_outbox_event(
    cur: sqlite3.Cursor,
    entity_type: str,
    record_uuid: str,
    operation: str,
    payload: Dict[str, Any],
    local_id: int = 0,
    stock_delta: int = 0,
    updated_at: Optional[str] = None,
) -> Optional[str]:
    """Insert an outbox event using the active cursor/transaction."""
    try:
        event_uuid = str(uuid.uuid4())
        now_iso = updated_at or utc_now_iso()
        cur.execute(
            """
            INSERT INTO sync_outbox (
                event_uuid, entity_type, record_uuid, local_id,
                operation, payload_json, stock_delta,
                created_at, updated_at, status, retry_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0)
            """,
            (
                event_uuid,
                entity_type,
                record_uuid,
                int(local_id or 0),
                operation,
                json.dumps(payload, default=str),
                int(stock_delta or 0),
                now_iso,
                now_iso,
            ),
        )
        return event_uuid
    except Exception as exc:
        logger.debug("enqueue_outbox_event skipped (%s): %s", entity_type, exc)
        return None


def build_entity_payload(
    cur: sqlite3.Cursor, table: str, row: Dict[str, Any], branch_id: str
) -> Dict[str, Any]:
    """Build normalized JSON payload with parent UUID references."""
    payload = dict(row)
    payload["branch_id"] = payload.get("branch_id") or branch_id
    payload["updated_at"] = normalize_ts(payload.get("updated_at"))
    payload["is_deleted"] = bool(payload.get("is_deleted", 0))

    if table == "bill":
        payload["customer_uuid"] = resolve_uuid(cur, "customer", "customerId", row.get("customerId"))
        payload["supplier_uuid"] = resolve_uuid(cur, "supplier", "supplierId", row.get("supplierId"))
        payload["user_uuid"] = resolve_uuid(cur, "user", "userId", row.get("userId"))
        # Attach child line items so bill + bill_items sync atomically
        cur.execute('SELECT * FROM bill_item WHERE billId=?', (row.get("billId"),))
        items_out = []
        for ir in cur.fetchall():
            idict = _row_to_dict(cur, ir)
            idict["bill_uuid"] = row.get("uuid")
            idict["item_uuid"] = resolve_uuid(cur, "item_master", "itemId", idict.get("itemId"))
            idict["branch_id"] = branch_id
            idict["updated_at"] = payload["updated_at"]
            idict["is_deleted"] = bool(idict.get("is_deleted", 0))
            items_out.append(idict)
        payload["items"] = items_out

    elif table == "bill_item":
        payload["bill_uuid"] = resolve_uuid(cur, "bill", "billId", row.get("billId"))
        payload["item_uuid"] = resolve_uuid(cur, "item_master", "itemId", row.get("itemId"))

    elif table == "pos_transaction":
        payload["bill_uuid"] = resolve_uuid(cur, "bill", "billId", row.get("billId"))

    elif table == "purchase_bill":
        payload["supplier_uuid"] = resolve_uuid(cur, "supplier", "supplierId", row.get("supplier_id"))
        payload["user_uuid"] = resolve_uuid(cur, "user", "userId", row.get("created_by"))

    elif table == "purchase_bill_item":
        payload["purchase_bill_uuid"] = resolve_uuid(
            cur, "purchase_bill", "purchase_bill_id", row.get("purchase_bill_id")
        )
        payload["item_uuid"] = resolve_uuid(cur, "item_master", "itemId", row.get("item_id"))

    elif table == "purchase_payment":
        payload["purchase_bill_uuid"] = resolve_uuid(
            cur, "purchase_bill", "purchase_bill_id", row.get("purchase_bill_id")
        )
        payload["supplier_uuid"] = resolve_uuid(cur, "supplier", "supplierId", row.get("supplier_id"))

    elif table == "expense":
        payload["user_uuid"] = resolve_uuid(cur, "user", "userId", row.get("user_id"))

    elif table == "game_session":
        payload["station_uuid"] = resolve_uuid(cur, "game_station", "station_id", row.get("station_id"))
        payload["customer_uuid"] = resolve_uuid(cur, "customer", "customerId", row.get("customer_id"))
        payload["user_uuid"] = resolve_uuid(cur, "user", "userId", row.get("user_id"))

    return payload


def enqueue_initial_upload(conn: sqlite3.Connection) -> int:
    """
    One-time upload helper: queues all pre-existing unsynced SQLite records
    into sync_outbox in foreign-key dependency order.
    """
    if not isinstance(conn, sqlite3.Connection):
        return 0
    cur = conn.cursor()
    row = cur.execute("SELECT value FROM sync_state WHERE key='initial_upload_done'").fetchone()
    if row and row[0] == "1":
        return 0

    branch_id = get_branch_id(conn)
    ordered_tables = [
        "user",
        "customer",
        "supplier",
        "item_master",
        "bill",
        "pos_transaction",
        "cash_register",
        "purchase_bill",
        "purchase_bill_item",
        "purchase_payment",
        "expense",
        "game_station",
        "game_session",
        "audit_log",
    ]
    queued = 0
    now_iso = utc_now_iso()

    for table in ordered_tables:
        pk_col, _ = SYNC_TABLES[table]
        cur.execute(
            f'SELECT * FROM "{table}" WHERE synced = 0 AND is_deleted = 0 ORDER BY "{pk_col}" ASC'
        )
        rows = [_row_to_dict(cur, r) for r in cur.fetchall()]
        for r in rows:
            rec_uuid = r.get("uuid")
            if not rec_uuid:
                rec_uuid = str(uuid.uuid4())
                cur.execute(f'UPDATE "{table}" SET uuid=? WHERE "{pk_col}"=?', (rec_uuid, r[pk_col]))
                r["uuid"] = rec_uuid

            # Avoid duplicate initial queue entry if an outbox record already exists
            exists = cur.execute(
                "SELECT 1 FROM sync_outbox WHERE entity_type=? AND record_uuid=? AND status IN ('PENDING','FAILED')",
                (table, rec_uuid),
            ).fetchone()
            if exists:
                continue

            payload = build_entity_payload(cur, table, r, branch_id)
            if table == "item_master":
                payload["initial_stock"] = int(r.get("stockQuantity") or 0)
            enqueue_outbox_event(
                cur,
                entity_type=table,
                record_uuid=rec_uuid,
                operation="UPSERT",
                payload=payload,
                local_id=int(r.get(pk_col) or 0),
                stock_delta=int(r.get("stockQuantity") or 0) if table == "item_master" else 0,
                updated_at=payload["updated_at"],
            )
            queued += 1

    cur.execute(
        "INSERT OR REPLACE INTO sync_state (key, value, updated_at) VALUES ('initial_upload_done', '1', ?)",
        (now_iso,),
    )
    conn.commit()
    if queued:
        logger.info("Initial upload queued %d existing records for sync.", queued)
    return queued


def get_pending_batch(conn: sqlite3.Connection, limit: int = 50) -> List[Dict[str, Any]]:
    now_iso = utc_now_iso()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, event_uuid, entity_type, record_uuid, local_id, operation,
               payload_json, stock_delta, created_at, updated_at, retry_count
        FROM sync_outbox
        WHERE status IN ('PENDING', 'FAILED')
          AND (next_retry_at IS NULL OR next_retry_at <= ?)
        ORDER BY id ASC
        LIMIT ?
        """,
        (now_iso, limit),
    )
    return [_row_to_dict(cur, r) for r in cur.fetchall()]


def get_outbox_pending_count(conn: sqlite3.Connection) -> int:
    try:
        cur = conn.cursor()
        row = cur.execute(
            "SELECT COUNT(*) FROM sync_outbox WHERE status IN ('PENDING', 'FAILED')"
        ).fetchone()
        return int(row[0]) if row else 0
    except Exception:
        return 0


def mark_events_synced(conn: sqlite3.Connection, event_uuids: List[str]) -> None:
    if not event_uuids:
        return
    now_iso = utc_now_iso()
    cur = conn.cursor()
    placeholders = ",".join("?" for _ in event_uuids)
    cur.execute(
        f"SELECT event_uuid, entity_type, record_uuid, updated_at FROM sync_outbox WHERE event_uuid IN ({placeholders})",
        tuple(event_uuids),
    )
    rows = cur.fetchall()
    cur.execute(
        f"UPDATE sync_outbox SET status='SYNCED', synced_at=?, last_error='' WHERE event_uuid IN ({placeholders})",
        (now_iso, *event_uuids),
    )
    for _, entity_type, record_uuid, ev_updated in rows:
        table = "item_master" if entity_type == "item_stock_delta" else entity_type
        if table in SYNC_TABLES:
            cur.execute(
                f'UPDATE "{table}" SET synced=1 WHERE uuid=? AND updated_at <= ?',
                (record_uuid, ev_updated),
            )
    conn.commit()


def mark_events_failed(
    conn: sqlite3.Connection,
    event_uuids: List[str],
    error_msg: str,
    base_backoff: int = 5,
    max_backoff: int = 300,
) -> None:
    if not event_uuids:
        return
    now = datetime.now(timezone.utc)
    cur = conn.cursor()
    placeholders = ",".join("?" for _ in event_uuids)
    cur.execute(
        f"SELECT event_uuid, retry_count FROM sync_outbox WHERE event_uuid IN ({placeholders})",
        tuple(event_uuids),
    )
    for ev_uuid, retries in cur.fetchall():
        next_retries = int(retries or 0) + 1
        delay = min(max_backoff, base_backoff * (2 ** min(next_retries - 1, 10)))
        next_retry_iso = (now + timedelta(seconds=delay)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        cur.execute(
            """
            UPDATE sync_outbox
            SET status='FAILED', retry_count=?, next_retry_at=?, last_error=?
            WHERE event_uuid=?
            """,
            (next_retries, next_retry_iso, (error_msg or "")[:500], ev_uuid),
        )
    conn.commit()


def get_sync_state(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    cur = conn.cursor()
    row = cur.execute("SELECT value FROM sync_state WHERE key=?", (key,)).fetchone()
    return str(row[0]) if row and row[0] is not None else default


def set_sync_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    now_iso = utc_now_iso()
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO sync_state (key, value, updated_at) VALUES (?, ?, ?)",
        (key, value, now_iso),
    )
    conn.commit()


def apply_pulled_changes(conn: sqlite3.Connection, changes: Dict[str, List[Dict[str, Any]]]) -> int:
    """
    Apply master-data updates pulled from central server using last-write-wins (updated_at).
    Does NOT enqueue back into sync_outbox (avoids echo loops).
    """
    if not changes:
        return 0
    cur = conn.cursor()
    applied = 0

    for item in changes.get("items", []):
        rec_uuid = item.get("uuid")
        if not rec_uuid:
            continue
        remote_ts = normalize_ts(item.get("updated_at"))
        local = cur.execute(
            "SELECT itemId, updated_at FROM item_master WHERE uuid=?",
            (rec_uuid,),
        ).fetchone()
        if local:
            local_ts = normalize_ts(local[1])
            if remote_ts <= local_ts:
                continue
            cur.execute(
                """
                UPDATE item_master
                SET itemName=?, category=?, manufacturer=?, purchasePrice=?, sellingPrice=?,
                    barcode=?, reorderLevel=?, size=?, color=?, material=?,
                    status=?, is_deleted=?, updated_at=?, synced=1
                WHERE uuid=?
                """,
                (
                    item.get("item_name", ""),
                    item.get("category", ""),
                    item.get("manufacturer", ""),
                    float(item.get("purchase_price", 0)),
                    float(item.get("selling_price", 0)),
                    item.get("barcode") or None,
                    int(item.get("reorder_level", 10)),
                    item.get("size", ""),
                    item.get("color", ""),
                    item.get("material", ""),
                    "INACTIVE" if item.get("is_deleted") else item.get("status", "ACTIVE"),
                    1 if item.get("is_deleted") else 0,
                    remote_ts,
                    rec_uuid,
                ),
            )
            applied += 1
        else:
            # Also match by itemCode if seeded locally first
            by_code = cur.execute(
                "SELECT itemId, updated_at FROM item_master WHERE itemCode=?",
                (item.get("item_code", ""),),
            ).fetchone()
            if by_code:
                continue
            cur.execute(
                """
                INSERT INTO item_master (
                    itemCode, itemName, category, manufacturer, purchasePrice, sellingPrice,
                    barcode, stockQuantity, reorderLevel, size, color, material,
                    status, uuid, updated_at, synced, branch_id, is_deleted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    item.get("item_code", ""),
                    item.get("item_name", ""),
                    item.get("category", "General"),
                    item.get("manufacturer", ""),
                    float(item.get("purchase_price", 0)),
                    float(item.get("selling_price", 0)),
                    item.get("barcode") or None,
                    int(item.get("stock_quantity", 0)),
                    int(item.get("reorder_level", 10)),
                    item.get("size", ""),
                    item.get("color", ""),
                    item.get("material", ""),
                    item.get("status", "ACTIVE"),
                    rec_uuid,
                    remote_ts,
                    item.get("branch_id") or get_branch_id(conn),
                    1 if item.get("is_deleted") else 0,
                ),
            )
            applied += 1

    for cust in changes.get("customers", []):
        rec_uuid = cust.get("uuid")
        if not rec_uuid:
            continue
        remote_ts = normalize_ts(cust.get("updated_at"))
        local = cur.execute(
            "SELECT customerId, updated_at FROM customer WHERE uuid=?",
            (rec_uuid,),
        ).fetchone()
        if local:
            if remote_ts <= normalize_ts(local[1]):
                continue
            cur.execute(
                """
                UPDATE customer
                SET customerName=?, phone=?, email=?, address=?, city=?, state=?, pincode=?,
                    creditLimit=?, outstandingAmount=?, customerType=?, loyaltyPoints=?,
                    status=?, is_deleted=?, updated_at=?, synced=1
                WHERE uuid=?
                """,
                (
                    cust.get("customer_name", ""),
                    cust.get("phone", ""),
                    cust.get("email", ""),
                    cust.get("address", ""),
                    cust.get("city", ""),
                    cust.get("state", ""),
                    cust.get("pincode", ""),
                    float(cust.get("credit_limit", 0)),
                    float(cust.get("outstanding_amount", 0)),
                    cust.get("customer_type", "REGULAR"),
                    float(cust.get("loyalty_points", 0)),
                    cust.get("status", "ACTIVE"),
                    1 if cust.get("is_deleted") else 0,
                    remote_ts,
                    rec_uuid,
                ),
            )
            applied += 1
        else:
            by_code = cur.execute(
                "SELECT customerId FROM customer WHERE customerCode=?",
                (cust.get("customer_code", ""),),
            ).fetchone()
            if by_code:
                continue
            cur.execute(
                """
                INSERT INTO customer (
                    customerCode, customerName, phone, email, address, city, state, pincode,
                    creditLimit, outstandingAmount, customerType, loyaltyPoints,
                    status, uuid, updated_at, synced, branch_id, is_deleted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    cust.get("customer_code", ""),
                    cust.get("customer_name", ""),
                    cust.get("phone", ""),
                    cust.get("email", ""),
                    cust.get("address", ""),
                    cust.get("city", ""),
                    cust.get("state", ""),
                    cust.get("pincode", ""),
                    float(cust.get("credit_limit", 0)),
                    float(cust.get("outstanding_amount", 0)),
                    cust.get("customer_type", "REGULAR"),
                    float(cust.get("loyalty_points", 0)),
                    cust.get("status", "ACTIVE"),
                    rec_uuid,
                    remote_ts,
                    cust.get("branch_id") or get_branch_id(conn),
                    1 if cust.get("is_deleted") else 0,
                ),
            )
            applied += 1

    for sup in changes.get("suppliers", []):
        rec_uuid = sup.get("uuid")
        if not rec_uuid:
            continue
        remote_ts = normalize_ts(sup.get("updated_at"))
        local = cur.execute(
            "SELECT supplierId, updated_at FROM supplier WHERE uuid=?",
            (rec_uuid,),
        ).fetchone()
        if local:
            if remote_ts <= normalize_ts(local[1]):
                continue
            cur.execute(
                """
                UPDATE supplier
                SET supplierName=?, phone=?, email=?, state=?, taxRegn=?, gstin=?,
                    outstandingBalance=?, status=?, is_deleted=?, updated_at=?, synced=1
                WHERE uuid=?
                """,
                (
                    sup.get("supplier_name", ""),
                    sup.get("phone", ""),
                    sup.get("email", ""),
                    sup.get("state", ""),
                    sup.get("tax_regn", ""),
                    sup.get("gstin", ""),
                    float(sup.get("outstanding_balance", 0)),
                    sup.get("status", "ACTIVE"),
                    1 if sup.get("is_deleted") else 0,
                    remote_ts,
                    rec_uuid,
                ),
            )
            applied += 1
        else:
            by_code = cur.execute(
                "SELECT supplierId FROM supplier WHERE supplierCode=?",
                (sup.get("supplier_code", ""),),
            ).fetchone()
            if by_code:
                continue
            cur.execute(
                """
                INSERT INTO supplier (
                    supplierCode, supplierName, phone, email, state, taxRegn, gstin,
                    outstandingBalance, status, uuid, updated_at, synced, branch_id, is_deleted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    sup.get("supplier_code", ""),
                    sup.get("supplier_name", ""),
                    sup.get("phone", ""),
                    sup.get("email", ""),
                    sup.get("state", ""),
                    sup.get("tax_regn", ""),
                    sup.get("gstin", ""),
                    float(sup.get("outstanding_balance", 0)),
                    sup.get("status", "ACTIVE"),
                    rec_uuid,
                    remote_ts,
                    sup.get("branch_id") or get_branch_id(conn),
                    1 if sup.get("is_deleted") else 0,
                ),
            )
            applied += 1

    conn.commit()
    return applied
