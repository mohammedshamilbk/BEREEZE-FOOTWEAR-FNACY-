"""Activity log API."""
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity

from app.models import ActivityLog, User
from app.utils import admin_required, paginate

activity_bp = Blueprint("activity", __name__)


@activity_bp.get("")
@admin_required
def list_activity():
    query = ActivityLog.query.order_by(ActivityLog.created_at.desc())

    uid_filter  = request.args.get("user_id")
    bid_filter  = request.args.get("branch_id")
    action_f    = request.args.get("action")
    date_from   = request.args.get("date_from")
    date_to     = request.args.get("date_to")

    if uid_filter:
        query = query.filter(ActivityLog.user_id == uid_filter)
    if bid_filter:
        query = query.filter(ActivityLog.branch_id == bid_filter)
    if action_f:
        query = query.filter(ActivityLog.action == action_f)
    if date_from:
        query = query.filter(ActivityLog.created_at >= date_from)
    if date_to:
        query = query.filter(ActivityLog.created_at <= date_to + " 23:59:59")

    return jsonify(paginate(query, lambda a: a.to_dict()))
