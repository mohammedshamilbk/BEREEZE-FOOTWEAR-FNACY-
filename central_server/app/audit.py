# central_server/app/audit.py
"""
Central activity log recorder and Server-Sent Events (SSE) broadcaster.
"""

from __future__ import annotations

import json
import queue
import threading
from typing import Any, Dict, Generator, Optional

from flask import has_request_context, request

from .extensions import db
from .models import ActivityLog
from .validators import iso_dt, utcnow


def log_activity(
    action: str,
    entity_type: str,
    entity_uuid: str,
    old_values: Any = None,
    new_values: Any = None,
    branch_id: Optional[int] = None,
    user_id: Optional[int] = None,
    actor_label: str = "system",
) -> None:
    """Persist an activity log entry inside the active SQLAlchemy session."""
    ip_addr = ""
    if has_request_context():
        ip_addr = request.headers.get("X-Forwarded-For", request.remote_addr or "")[:64]

    entry = ActivityLog(
        branch_id=branch_id,
        user_id=user_id,
        actor_label=(actor_label or "system")[:120],
        action=action[:32],
        entity_type=entity_type[:64],
        entity_uuid=str(entity_uuid)[:64],
        old_values=json.dumps(old_values, default=str) if old_values is not None else None,
        new_values=json.dumps(new_values, default=str) if new_values is not None else None,
        ip_address=ip_addr,
        created_at=utcnow(),
    )
    db.session.add(entry)


class EventBroadcaster:
    """Lightweight thread-safe SSE pub/sub hub for near-live dashboard updates."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue] = []

    def publish(self, event_type: str, payload: Dict[str, Any]) -> None:
        msg = json.dumps({
            "event": event_type,
            "data": payload,
            "ts": iso_dt(utcnow()),
        }, default=str)
        with self._lock:
            dead = []
            for q in self._subscribers:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                if q in self._subscribers:
                    self._subscribers.remove(q)

    def stream(self, heartbeat_seconds: int = 15) -> Generator[str, None, None]:
        q: queue.Queue = queue.Queue(maxsize=100)
        with self._lock:
            self._subscribers.append(q)
        try:
            yield f"event: connected\ndata: {json.dumps({'status': 'live'})}\n\n"
            while True:
                try:
                    msg = q.get(timeout=heartbeat_seconds)
                    yield f"event: update\ndata: {msg}\n\n"
                except queue.Empty:
                    yield ": heartbeat\n\n"
        finally:
            with self._lock:
                if q in self._subscribers:
                    self._subscribers.remove(q)


sse_broadcaster = EventBroadcaster()
