# pos_billing/sync_client/migrations.py
"""
Idempotent SQLite schema migrations for offline-first multi-branch sync.

Adds sync metadata columns (uuid, updated_at, synced, branch_id, is_deleted)
to all existing tables without modifying or removing existing columns,
constraints, or local application behavior, and creates the local
sync_outbox and sync_state tables.
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Dict, Tuple

from .config import load_sync_config

logger = logging.getLogger(__name__)

# Mapping: table_name -> (primary_key_column, fallback_timestamp_column)
SYNC_TABLES: Dict[str, Tuple[str, str | None]] = {
    "user": ("userId", "createdDate"),
    "customer": ("customerId", "registrationDate"),
    "item_master": ("itemId", "modifiedDate"),
    "supplier": ("supplierId", "createdDate"),
    "bill": ("billId", "createdDate"),
    "bill_item": ("billItemId", None),
    "pos_transaction": ("transactionId", "transactionDate"),
    "cash_register": ("register_id", "opened_at"),
    "purchase_bill": ("purchase_bill_id", "created_at"),
    "purchase_bill_item": ("purchase_bill_item_id", None),
    "purchase_payment": ("payment_id", "created_at"),
    "expense": ("expense_id", "created_date"),
    "audit_log": ("logId", "actionDate"),
    "game_station": ("station_id", None),
    "game_session": ("session_id", "start_time"),
}

_EXPENSE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS expense (
    expense_id INTEGER PRIMARY KEY AUTOINCREMENT,
    expense_date TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT,
    amount REAL NOT NULL,
    payment_mode TEXT DEFAULT 'CASH',
    user_id INTEGER DEFAULT 0,
    created_date TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

_SYNC_META_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS sync_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_uuid TEXT NOT NULL UNIQUE,
    entity_type TEXT NOT NULL,
    record_uuid TEXT NOT NULL,
    local_id INTEGER DEFAULT 0,
    operation TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    stock_delta INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    retry_count INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT,
    last_error TEXT DEFAULT '',
    synced_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_outbox_status_retry
    ON sync_outbox(status, next_retry_at, id);

CREATE INDEX IF NOT EXISTS idx_sync_outbox_entity_uuid
    ON sync_outbox(entity_type, record_uuid);

CREATE TABLE IF NOT EXISTS sync_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _existing_columns(cur: sqlite3.Cursor, table_name: str) -> set[str]:
    cur.execute(f'PRAGMA table_info("{table_name}")')
    return {row[1] for row in cur.fetchall()}


def _table_exists(cur: sqlite3.Cursor, table_name: str) -> bool:
    cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    )
    return cur.fetchone() is not None


def run_sync_migrations(conn: sqlite3.Connection, branch_code: str | None = None) -> None:
    """
    Safely migrate an existing SQLite database for multi-branch sync.

    - Only runs on sqlite3 connections (skips cleanly if MySQL is ever used).
    - Never drops or modifies existing columns.
    - Backfills missing uuid, updated_at, branch_id, synced, and is_deleted values.
    """
    if not isinstance(conn, sqlite3.Connection):
        return

    cfg_branch = (branch_code or load_sync_config().branch_code or "BR-001").strip()
    now_iso = _utc_now()
    cur = conn.cursor()

    # Ensure expense table and purchase_payment.supplier_id exist upfront
    cur.executescript(_EXPENSE_TABLE_SQL)
    if _table_exists(cur, "purchase_payment"):
        pp_cols = _existing_columns(cur, "purchase_payment")
        if "supplier_id" not in pp_cols:
            cur.execute("ALTER TABLE purchase_payment ADD COLUMN supplier_id INTEGER DEFAULT 0")

    # Create local outbox & sync state tables
    cur.executescript(_SYNC_META_TABLES_SQL)

    # Add sync columns to every domain table safely
    extra_columns = [
        ("uuid", "TEXT"),
        ("updated_at", "TEXT"),
        ("synced", "INTEGER NOT NULL DEFAULT 0"),
        ("branch_id", f"TEXT NOT NULL DEFAULT '{cfg_branch}'"),
        ("is_deleted", "INTEGER NOT NULL DEFAULT 0"),
    ]

    for table_name, (pk_col, ts_col) in SYNC_TABLES.items():
        if not _table_exists(cur, table_name):
            continue

        cols = _existing_columns(cur, table_name)
        for col_name, col_def in extra_columns:
            if col_name not in cols:
                cur.execute(f'ALTER TABLE "{table_name}" ADD COLUMN {col_name} {col_def}')

        # Ensure unique index on uuid
        cur.execute(
            f'CREATE UNIQUE INDEX IF NOT EXISTS "idx_{table_name}_uuid" '
            f'ON "{table_name}"(uuid)'
        )

        # Backfill missing UUIDs for pre-existing records
        cur.execute(
            f'SELECT "{pk_col}" FROM "{table_name}" WHERE uuid IS NULL OR uuid = \'\''
        )
        missing_rows = cur.fetchall()
        for row in missing_rows:
            cur.execute(
                f'UPDATE "{table_name}" SET uuid = ? WHERE "{pk_col}" = ?',
                (str(uuid.uuid4()), row[0]),
            )

        # Backfill updated_at
        if ts_col and ts_col in cols:
            cur.execute(
                f'UPDATE "{table_name}" SET updated_at = COALESCE(NULLIF("{ts_col}", \'\'), ?) '
                f'WHERE updated_at IS NULL OR updated_at = \'\'',
                (now_iso,),
            )
        else:
            cur.execute(
                f'UPDATE "{table_name}" SET updated_at = ? '
                f'WHERE updated_at IS NULL OR updated_at = \'\'',
                (now_iso,),
            )

        # Backfill branch_id
        cur.execute(
            f'UPDATE "{table_name}" SET branch_id = ? '
            f'WHERE branch_id IS NULL OR branch_id = \'\'',
            (cfg_branch,),
        )

    # Persist branch_code in sync_state if unset
    cur.execute(
        "INSERT OR IGNORE INTO sync_state (key, value, updated_at) VALUES ('branch_code', ?, ?)",
        (cfg_branch, now_iso),
    )

    conn.commit()
    logger.debug("SQLite sync migrations verified for branch '%s'.", cfg_branch)
