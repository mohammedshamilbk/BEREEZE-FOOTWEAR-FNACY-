# pos_billing/sync_client/dao_hooks.py
"""
Non-intrusive DAO write hooks for capturing local SQLite mutations into sync_outbox.

All hooks silently no-op on non-SQLite connections and catch exceptions so
local billing/POS operations never fail due to sync metadata tracking.
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from typing import Any, Dict, Optional

from .migrations import SYNC_TABLES
from .outbox import (
    build_entity_payload,
    enqueue_outbox_event,
    fetch_row_meta,
    get_branch_id,
    stamp_row_sync_meta,
    utc_now_iso,
)

logger = logging.getLogger(__name__)


def _is_sqlite_cursor(cur: Any) -> bool:
    return isinstance(getattr(cur, "connection", None), sqlite3.Connection)


def _has_sync_columns(cur: sqlite3.Cursor, table: str) -> bool:
    try:
        cur.execute(f'PRAGMA table_info("{table}")')
        cols = {r[1] for r in cur.fetchall()}
        return "uuid" in cols and "synced" in cols
    except Exception:
        return False


def notify_sync_worker() -> None:
    """Wake the background sync worker (if running) without blocking the UI."""
    try:
        from .worker import get_sync_worker
        worker = get_sync_worker()
        worker.refresh_pending_count()
        if worker.config.is_configured():
            worker.trigger_sync_now()
    except Exception:
        pass


def fetch_existing_row(
    cur: Any, table: str, pk_col: str, pk_val: Any, alt_col: str | None = None, alt_val: Any = None
) -> Optional[Dict[str, Any]]:
    """Fetch existing row metadata prior to INSERT OR REPLACE or DELETE."""
    if not _is_sqlite_cursor(cur) or not _has_sync_columns(cur, table):
        return None
    try:
        if pk_val:
            row = fetch_row_meta(cur, table, pk_col, pk_val)
            if row:
                return row
        if alt_col and alt_val:
            cur.execute(f'SELECT * FROM "{table}" WHERE "{alt_col}" = ?', (alt_val,))
            r = cur.fetchone()
            if r:
                if isinstance(r, sqlite3.Row):
                    return dict(r)
                cols = [d[0] for d in cur.description]
                return dict(zip(cols, r))
    except Exception as exc:
        logger.debug("fetch_existing_row failed (%s): %s", table, exc)
    return None


def hook_row_saved(
    cur: Any,
    table: str,
    pk_col: str,
    pk_val: Any,
    preserved_uuid: Optional[str] = None,
    preserved_created_col: Optional[str] = None,
    preserved_created_val: Optional[str] = None,
) -> None:
    """Stamp sync metadata and enqueue an UPSERT event inside the active transaction."""
    if not pk_val or not _is_sqlite_cursor(cur) or not _has_sync_columns(cur, table):
        return
    try:
        branch_id = get_branch_id(cur.connection)
        if preserved_created_col and preserved_created_val:
            cur.execute(
                f'UPDATE "{table}" SET "{preserved_created_col}"=? WHERE "{pk_col}"=?',
                (preserved_created_val, pk_val),
            )
        row_uuid, ts = stamp_row_sync_meta(
            cur, table, pk_col, pk_val, branch_id, preserved_uuid=preserved_uuid, synced=0, is_deleted=0
        )
        row = fetch_row_meta(cur, table, pk_col, pk_val)
        if not row:
            return
        payload = build_entity_payload(cur, table, row, branch_id)
        enqueue_outbox_event(
            cur,
            entity_type=table,
            record_uuid=row_uuid,
            operation="UPSERT",
            payload=payload,
            local_id=int(pk_val),
            updated_at=ts,
        )
    except Exception as exc:
        logger.debug("hook_row_saved failed (%s:%s): %s", table, pk_val, exc)


def hook_item_saved(
    cur: Any,
    item_id: int,
    prev_row: Optional[Dict[str, Any]],
) -> None:
    """
    Record item_master UPSERT plus an atomic item_stock_delta event if stock changed.
    """
    if not item_id or not _is_sqlite_cursor(cur) or not _has_sync_columns(cur, "item_master"):
        return
    try:
        branch_id = get_branch_id(cur.connection)
        prev_uuid = prev_row.get("uuid") if prev_row else None
        prev_created = prev_row.get("createdDate") if prev_row else None
        if prev_created:
            cur.execute(
                "UPDATE item_master SET createdDate=?, modifiedDate=? WHERE itemId=?",
                (prev_created, utc_now_iso(), item_id),
            )
        row_uuid, ts = stamp_row_sync_meta(
            cur, "item_master", "itemId", item_id, branch_id, preserved_uuid=prev_uuid, synced=0, is_deleted=0
        )
        row = fetch_row_meta(cur, "item_master", "itemId", item_id)
        if not row:
            return
        new_qty = int(row.get("stockQuantity") or 0)
        payload = build_entity_payload(cur, "item_master", row, branch_id)
        is_new = prev_row is None
        if is_new:
            payload["initial_stock"] = new_qty

        enqueue_outbox_event(
            cur,
            entity_type="item_master",
            record_uuid=row_uuid,
            operation="UPSERT",
            payload=payload,
            local_id=int(item_id),
            stock_delta=new_qty if is_new else 0,
            updated_at=ts,
        )

        # If existing item's stockQuantity changed via Inventory edit, also emit a delta event
        if not is_new:
            old_qty = int(prev_row.get("stockQuantity") or 0)
            delta = new_qty - old_qty
            if delta != 0:
                enqueue_outbox_event(
                    cur,
                    entity_type="item_stock_delta",
                    record_uuid=row_uuid,
                    operation="STOCK_DELTA",
                    payload={
                        "uuid": row_uuid,
                        "item_code": row.get("itemCode"),
                        "branch_id": branch_id,
                        "stock_delta": delta,
                        "local_stock_after": new_qty,
                        "reason": "INVENTORY_EDIT",
                        "updated_at": ts,
                    },
                    local_id=int(item_id),
                    stock_delta=delta,
                    updated_at=ts,
                )
    except Exception as exc:
        logger.debug("hook_item_saved failed (%s): %s", item_id, exc)


def hook_stock_updated(cur: Any, item_id: int, old_qty: Optional[int], new_qty: int) -> None:
    """Record stock change as a delta event rather than an overwritten total."""
    if not item_id or old_qty is None or not _is_sqlite_cursor(cur) or not _has_sync_columns(cur, "item_master"):
        return
    try:
        delta = int(new_qty) - int(old_qty)
        branch_id = get_branch_id(cur.connection)
        row_uuid, ts = stamp_row_sync_meta(cur, "item_master", "itemId", item_id, branch_id, synced=0)
        row = fetch_row_meta(cur, "item_master", "itemId", item_id)
        if not row:
            return
        enqueue_outbox_event(
            cur,
            entity_type="item_stock_delta",
            record_uuid=row_uuid,
            operation="STOCK_DELTA",
            payload={
                "uuid": row_uuid,
                "item_code": row.get("itemCode"),
                "branch_id": branch_id,
                "stock_delta": delta,
                "local_stock_after": int(new_qty),
                "reason": "POS_SALE_OR_ADJUST",
                "updated_at": ts,
            },
            local_id=int(item_id),
            stock_delta=delta,
            updated_at=ts,
        )
    except Exception as exc:
        logger.debug("hook_stock_updated failed (%s): %s", item_id, exc)


def hook_bill_saved(cur: Any, bill_id: int) -> None:
    """Stamp UUIDs on bill + all bill_item children and enqueue atomic bill payload."""
    if not bill_id or not _is_sqlite_cursor(cur) or not _has_sync_columns(cur, "bill"):
        return
    try:
        branch_id = get_branch_id(cur.connection)
        ts = utc_now_iso()
        bill_uuid, _ = stamp_row_sync_meta(cur, "bill", "billId", bill_id, branch_id, synced=0, updated_at=ts)

        # Stamp every child bill_item with its own UUID
        cur.execute("SELECT billItemId, uuid FROM bill_item WHERE billId=?", (bill_id,))
        for bi_id, existing_bi_uuid in cur.fetchall():
            bi_uuid = existing_bi_uuid or str(uuid.uuid4())
            cur.execute(
                "UPDATE bill_item SET uuid=?, updated_at=?, synced=0, branch_id=?, is_deleted=0 WHERE billItemId=?",
                (bi_uuid, ts, branch_id, bi_id),
            )

        row = fetch_row_meta(cur, "bill", "billId", bill_id)
        if not row:
            return
        payload = build_entity_payload(cur, "bill", row, branch_id)
        enqueue_outbox_event(
            cur,
            entity_type="bill",
            record_uuid=bill_uuid,
            operation="UPSERT",
            payload=payload,
            local_id=int(bill_id),
            updated_at=ts,
        )
    except Exception as exc:
        logger.debug("hook_bill_saved failed (%s): %s", bill_id, exc)


def hook_row_deleted(cur: Any, table: str, pk_col: str, pk_val: Any) -> None:
    """Capture row UUID before local DELETE and emit soft-delete outbox event."""
    if not pk_val or not _is_sqlite_cursor(cur) or not _has_sync_columns(cur, table):
        return
    try:
        row = fetch_row_meta(cur, table, pk_col, pk_val)
        if not row or not row.get("uuid"):
            return
        branch_id = row.get("branch_id") or get_branch_id(cur.connection)
        ts = utc_now_iso()
        payload = build_entity_payload(cur, table, row, branch_id)
        payload["is_deleted"] = True
        payload["updated_at"] = ts
        enqueue_outbox_event(
            cur,
            entity_type=table,
            record_uuid=str(row["uuid"]),
            operation="DELETE",
            payload=payload,
            local_id=int(pk_val),
            updated_at=ts,
        )
    except Exception as exc:
        logger.debug("hook_row_deleted failed (%s:%s): %s", table, pk_val, exc)
