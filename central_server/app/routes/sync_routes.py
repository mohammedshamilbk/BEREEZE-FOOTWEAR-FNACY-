# central_server/app/routes/sync_routes.py
"""Device-authenticated sync push/pull and health check endpoints."""

from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from ..security import require_device_auth
from ..services.sync_service import get_pull_changes, process_sync_push
from ..validators import iso_dt, utcnow

sync_bp = Blueprint("sync", __name__, url_prefix="/api")


@sync_bp.get("/health")
def health():
    return jsonify({"status": "ok", "server_time": iso_dt(utcnow())})


@sync_bp.post("/sync/push")
@require_device_auth
def sync_push():
    payload = request.get_json(silent=True) or {}
    events = payload.get("events")
    if not isinstance(events, list):
        return jsonify({"error": "Payload must contain an 'events' list."}), 400
    if len(events) > 500:
        return jsonify({"error": "Batch size exceeds maximum of 500 events."}), 400

    result = process_sync_push(g.current_branch, g.current_device, events)
    return jsonify(result)


@sync_bp.get("/sync/pull")
@require_device_auth
def sync_pull():
    since = request.args.get("since", "").strip()
    result = get_pull_changes(g.current_branch, since_str=since)
    return jsonify(result)
