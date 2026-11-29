# pos_billing/sync_client/worker.py
"""
Background synchronization worker thread for the local POS app.

Runs a daemon loop that:
  1. Queues any pre-existing unsynced data once (initial upload).
  2. Pushes pending outbox events in batches with exponential backoff.
  3. Pulls updated master data since last_pull_at.
  4. Exposes thread-safe status (ONLINE / OFFLINE / SYNCING / DISABLED + pending count).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from dataclasses import dataclass
from typing import Callable, Optional

from ..database.connection import close_connection, get_connection
from .client import SyncClient, SyncClientError
from .config import SyncConfig, load_sync_config
from .migrations import run_sync_migrations
from .outbox import (
    apply_pulled_changes,
    enqueue_initial_upload,
    get_outbox_pending_count,
    get_pending_batch,
    get_sync_state,
    mark_events_failed,
    mark_events_synced,
    set_sync_state,
    utc_now_iso,
)

logger = logging.getLogger(__name__)


@dataclass
class SyncStatusSnapshot:
    state: str          # DISABLED | OFFLINE | ONLINE | SYNCING
    pending_count: int
    last_sync_at: str
    last_error: str
    branch_code: str


class SyncWorker:
    """Daemon thread managing offline-first batch push and master-data pull."""

    def __init__(
        self,
        config: Optional[SyncConfig] = None,
        client_factory: Optional[Callable[[SyncConfig], SyncClient]] = None,
    ) -> None:
        self.config = config or load_sync_config()
        self._client_factory = client_factory
        self._lock = threading.Lock()
        self._wake_event = threading.Event()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._state = "DISABLED" if not self.config.is_configured() else "OFFLINE"
        self._pending_count = 0
        self._last_sync_at = ""
        self._last_error = ""

    def reload_config(self) -> None:
        self.config = load_sync_config()
        with self._lock:
            if not self.config.is_configured():
                self._state = "DISABLED"
            elif self._state == "DISABLED":
                self._state = "OFFLINE"
        self.trigger_sync_now()

    def get_status(self) -> SyncStatusSnapshot:
        with self._lock:
            return SyncStatusSnapshot(
                state=self._state,
                pending_count=self._pending_count,
                last_sync_at=self._last_sync_at,
                last_error=self._last_error,
                branch_code=self.config.branch_code,
            )

    def _set_status(self, state: str | None = None, pending: int | None = None, err: str | None = None, synced_at: str | None = None) -> None:
        with self._lock:
            if state is not None:
                self._state = state
            if pending is not None:
                self._pending_count = pending
            if err is not None:
                self._last_error = err
            if synced_at is not None:
                self._last_sync_at = synced_at

    def refresh_pending_count(self) -> int:
        conn = get_connection()
        try:
            if isinstance(conn, sqlite3.Connection):
                cnt = get_outbox_pending_count(conn)
                self._set_status(pending=cnt)
                return cnt
        except Exception:
            pass
        finally:
            close_connection(conn)
        return 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="POSSyncWorker")
        self._thread.start()
        logger.info("POS background sync worker started (branch=%s).", self.config.branch_code)

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def trigger_sync_now(self) -> None:
        self._wake_event.set()

    def _make_client(self) -> SyncClient:
        if self._client_factory:
            return self._client_factory(self.config)
        return SyncClient(
            base_url=self.config.central_url,
            api_key=self.config.api_key,
            branch_code=self.config.branch_code,
            timeout=self.config.request_timeout_seconds,
        )

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.run_once()
            except Exception as exc:
                logger.debug("Sync loop cycle error: %s", exc)
            self._wake_event.wait(timeout=self.config.sync_interval_seconds)
            self._wake_event.clear()

    def run_once(self) -> SyncStatusSnapshot:
        """Execute one complete push + pull cycle. Safe for direct test calls."""
        conn = get_connection()
        try:
            if not isinstance(conn, sqlite3.Connection):
                self._set_status(state="DISABLED", err="Sync requires SQLite local mode")
                return self.get_status()

            run_sync_migrations(conn, branch_code=self.config.branch_code)
            enqueue_initial_upload(conn)
            pending_cnt = get_outbox_pending_count(conn)
            self._set_status(pending=pending_cnt)

            if not self.config.is_configured():
                self._set_status(state="DISABLED", err="")
                return self.get_status()

            client = self._make_client()
            self._set_status(state="SYNCING", err="")

            # 1. Push pending outbox in batches
            while True:
                batch = get_pending_batch(conn, limit=self.config.batch_size)
                if not batch:
                    break

                events_payload = []
                batch_uuids = []
                for row in batch:
                    batch_uuids.append(row["event_uuid"])
                    events_payload.append({
                        "event_uuid": row["event_uuid"],
                        "entity_type": row["entity_type"],
                        "record_uuid": row["record_uuid"],
                        "local_id": row["local_id"],
                        "operation": row["operation"],
                        "stock_delta": row["stock_delta"],
                        "updated_at": row["updated_at"],
                        "data": json.loads(row["payload_json"]),
                    })

                try:
                    resp = client.push_batch(events_payload)
                except SyncClientError as exc:
                    mark_events_failed(
                        conn,
                        batch_uuids,
                        str(exc),
                        base_backoff=self.config.base_backoff_seconds,
                        max_backoff=self.config.max_backoff_seconds,
                    )
                    self._set_status(
                        state="OFFLINE",
                        pending=get_outbox_pending_count(conn),
                        err=str(exc),
                    )
                    return self.get_status()

                acked = resp.get("accepted_uuids") or []
                rejected = resp.get("rejected", [])
                if acked:
                    mark_events_synced(conn, acked)
                if rejected:
                    rej_ids = [r.get("event_uuid") for r in rejected if r.get("event_uuid")]
                    if rej_ids:
                        mark_events_failed(
                            conn,
                            rej_ids,
                            "; ".join(r.get("error", "rejected") for r in rejected[:3]),
                            base_backoff=self.config.base_backoff_seconds,
                            max_backoff=self.config.max_backoff_seconds,
                        )
                if not acked and not rejected:
                    # Fallback if server acknowledged count without list
                    mark_events_synced(conn, batch_uuids)

                if len(batch) < self.config.batch_size:
                    break

            # 2. Pull updated master data since last_pull_at
            since = get_sync_state(conn, "last_pull_at", "")
            try:
                pull_resp = client.pull_changes(since=since)
                changes = pull_resp.get("changes", {})
                apply_pulled_changes(conn, changes)
                server_time = pull_resp.get("server_time") or utc_now_iso()
                set_sync_state(conn, "last_pull_at", server_time)
            except SyncClientError as exc:
                self._set_status(
                    state="OFFLINE",
                    pending=get_outbox_pending_count(conn),
                    err=str(exc),
                )
                return self.get_status()

            final_pending = get_outbox_pending_count(conn)
            self._set_status(
                state="ONLINE",
                pending=final_pending,
                err="",
                synced_at=utc_now_iso(),
            )
            return self.get_status()
        finally:
            close_connection(conn)


_worker_singleton: Optional[SyncWorker] = None
_worker_lock = threading.Lock()


def get_sync_worker() -> SyncWorker:
    global _worker_singleton
    with _worker_lock:
        if _worker_singleton is None:
            _worker_singleton = SyncWorker()
        return _worker_singleton


def start_sync_worker() -> SyncWorker:
    worker = get_sync_worker()
    worker.start()
    return worker


def stop_sync_worker() -> None:
    global _worker_singleton
    with _worker_lock:
        if _worker_singleton is not None:
            _worker_singleton.stop()
            _worker_singleton = None
