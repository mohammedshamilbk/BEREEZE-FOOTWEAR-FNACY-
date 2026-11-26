"""Utility helpers shared across API modules."""
import functools
from flask import request, jsonify
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request
from app.models import User, ActivityLog
from app import db


def log_activity(action: str, entity_type: str = None,
                 entity_id: str = None, description: str = None,
                 user_id: str = None, branch_id: str = None):
    """Write an audit-trail record."""
    try:
        log = ActivityLog(
            user_id=user_id,
            branch_id=branch_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            description=description,
            ip_address=request.remote_addr,
        )
        db.session.add(log)
        db.session.commit()
    except Exception:
        db.session.rollback()


def admin_required(fn):
    """Decorator: JWT required + role must be admin."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        verify_jwt_in_request()
        uid = get_jwt_identity()
        user = User.query.get(uid)
        if not user or user.role != "admin":
            return jsonify({"error": "Admin access required"}), 403
        return fn(*args, **kwargs)
    return wrapper


def login_required(fn):
    """Decorator: JWT required, any role."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        verify_jwt_in_request()
        return fn(*args, **kwargs)
    return wrapper


def paginate(query, schema_fn, page=None, per_page=None):
    """Return a paginated JSON-friendly dict."""
    page = page or request.args.get("page", 1, type=int)
    per_page = per_page or request.args.get("per_page", 50, type=int)
    per_page = min(per_page, 200)
    pag = query.paginate(page=page, per_page=per_page, error_out=False)
    return {
        "items": [schema_fn(item) for item in pag.items],
        "total": pag.total,
        "pages": pag.pages,
        "page": pag.page,
        "per_page": pag.per_page,
        "has_next": pag.has_next,
        "has_prev": pag.has_prev,
    }
