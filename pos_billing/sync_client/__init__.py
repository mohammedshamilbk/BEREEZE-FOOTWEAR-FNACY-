# pos_billing/sync_client/__init__.py
"""
Offline-first synchronization client for local POS SQLite branches.

Adds non-intrusive UUID/sync metadata, transactional outbox queuing,
delta stock tracking, exponential-backoff background sync, and a compact
Tkinter status badge without altering existing POS workflows.
"""

from .config import SyncConfig, load_sync_config, save_sync_config
from .migrations import run_sync_migrations
from .worker import SyncWorker, get_sync_worker, start_sync_worker, stop_sync_worker

__all__ = [
    "SyncConfig",
    "load_sync_config",
    "save_sync_config",
    "run_sync_migrations",
    "SyncWorker",
    "get_sync_worker",
    "start_sync_worker",
    "stop_sync_worker",
]
