# central_server/app/routes/auth_routes.py
"""Authentication endpoints: login, logout, current profile, and CSRF token."""

from __future__ import annotations

from flask import Blueprint, current_app, g, jsonify, request, session

from ..audit import log_activity
from ..extensions import db
from ..models import User
from ..security import (
    create_jwt_token,
    get_or_create_csrf_token,
    login_rate_limiter,
    require_auth,
    verify_password,
)
from ..validators import clean_str, validate_required_fields

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")


@auth_bp.get("/csrf-token")
def csrf_token():
    return jsonify({"csrf_token": get_or_create_csrf_token()})


@auth_bp.post("/login")
def login():
    data = request.get_json(silent=True) or {}
    err = validate_required_fields(data, ["username", "password"])
    if err:
        return jsonify({"error": err}), 400

    username = clean_str(data.get("username"), 64)
    password = str(data.get("password") or "")
    client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "unknown")

    max_attempts = current_app.config["LOGIN_RATE_LIMIT_MAX_ATTEMPTS"]
    window_secs = current_app.config["LOGIN_RATE_LIMIT_WINDOW_SECONDS"]
    limited, retry_after = login_rate_limiter.is_limited(client_ip, username, max_attempts, window_secs)
    if limited:
        resp = jsonify({"error": f"Too many failed login attempts. Try again in {retry_after}s."})
        resp.status_code = 429
        resp.headers["Retry-After"] = str(retry_after)
        return resp

    user = User.query.filter_by(username=username, is_deleted=False).first()
    if not user or not verify_password(password, user.password_hash):
        login_rate_limiter.record_failure(client_ip, username, window_secs)
        return jsonify({"error": "Invalid username or password."}), 401

    if not user.is_active:
        return jsonify({"error": "Account is deactivated."}), 403

    login_rate_limiter.reset(client_ip, username)
    session.clear()
    session.permanent = True
    session["user_id"] = user.id
    csrf = get_or_create_csrf_token()
    token = create_jwt_token(user)

    log_activity(
        action="LOGIN",
        entity_type="user",
        entity_uuid=user.uuid,
        new_values={"username": user.username, "role": user.role_name},
        branch_id=user.branch_id,
        user_id=user.id,
        actor_label=user.username,
    )
    db.session.commit()

    return jsonify({
        "access_token": token,
        "token_type": "Bearer",
        "csrf_token": csrf,
        "user": user.to_dict(),
    })


@auth_bp.post("/logout")
@require_auth()
def logout():
    user = g.current_user
    log_activity(
        action="LOGOUT",
        entity_type="user",
        entity_uuid=user.uuid,
        branch_id=user.branch_id,
        user_id=user.id,
        actor_label=user.username,
    )
    db.session.commit()
    session.clear()
    return jsonify({"status": "logged_out"})


@auth_bp.get("/me")
@require_auth()
def me():
    return jsonify({"user": g.current_user.to_dict(), "csrf_token": get_or_create_csrf_token()})
