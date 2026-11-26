"""Auth API — register, login, refresh, logout, profile."""
from datetime import datetime, timezone
from flask import Blueprint, request, jsonify
from flask_jwt_extended import (
    create_access_token, create_refresh_token,
    jwt_required, get_jwt_identity,
)
from werkzeug.security import generate_password_hash, check_password_hash

from app import db
from app.models import User
from app.utils import log_activity, admin_required

auth_bp = Blueprint("auth", __name__)


@auth_bp.post("/register")
@admin_required
def register():
    data = request.get_json() or {}
    required = ("username", "password", "role")
    if not all(k in data for k in required):
        return jsonify({"error": "username, password and role are required"}), 400

    if User.query.filter_by(username=data["username"]).first():
        return jsonify({"error": "Username already exists"}), 409

    user = User(
        username=data["username"],
        email=data.get("email"),
        full_name=data.get("full_name"),
        role=data["role"],
        branch_id=data.get("branch_id"),
        password_hash=generate_password_hash(data["password"]),
    )
    db.session.add(user)
    db.session.commit()
    log_activity("create_user", "user", user.id, f"Created user {user.username}",
                 user_id=get_jwt_identity())
    return jsonify(user.to_dict()), 201


@auth_bp.post("/login")
def login():
    data = request.get_json() or {}
    user = User.query.filter_by(username=data.get("username")).first()
    if not user or not check_password_hash(user.password_hash, data.get("password", "")):
        return jsonify({"error": "Invalid credentials"}), 401
    if not user.is_active:
        return jsonify({"error": "Account deactivated"}), 403

    user.last_login = datetime.now(timezone.utc)
    db.session.commit()

    access  = create_access_token(identity=user.id)
    refresh = create_refresh_token(identity=user.id)
    log_activity("login", "user", user.id, f"User {user.username} logged in",
                 user_id=user.id, branch_id=user.branch_id)
    return jsonify({
        "access_token": access,
        "refresh_token": refresh,
        "user": user.to_dict(),
    })


@auth_bp.post("/refresh")
@jwt_required(refresh=True)
def refresh():
    uid = get_jwt_identity()
    access = create_access_token(identity=uid)
    return jsonify({"access_token": access})


@auth_bp.get("/me")
@jwt_required()
def me():
    uid = get_jwt_identity()
    user = User.query.get_or_404(uid)
    return jsonify(user.to_dict())


@auth_bp.put("/password")
@jwt_required()
def change_password():
    uid = get_jwt_identity()
    user = User.query.get_or_404(uid)
    data = request.get_json() or {}
    if not check_password_hash(user.password_hash, data.get("old_password", "")):
        return jsonify({"error": "Current password incorrect"}), 400
    user.password_hash = generate_password_hash(data["new_password"])
    db.session.commit()
    return jsonify({"message": "Password changed"})


@auth_bp.get("/users")
@admin_required
def list_users():
    users = User.query.all()
    return jsonify([u.to_dict() for u in users])


@auth_bp.put("/users/<uid>")
@admin_required
def update_user(uid):
    user = User.query.get_or_404(uid)
    data = request.get_json() or {}
    for field in ("full_name", "email", "role", "branch_id", "is_active"):
        if field in data:
            setattr(user, field, data[field])
    if "password" in data:
        user.password_hash = generate_password_hash(data["password"])
    db.session.commit()
    return jsonify(user.to_dict())
