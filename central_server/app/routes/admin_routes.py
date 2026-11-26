# central_server/app/routes/admin_routes.py
"""
Admin-only management endpoints:
  - Branches CRUD
  - Web Users & Roles CRUD
  - Devices / Per-branch API keys (create & revoke)
  - Activity Log & Sync Log viewers
"""

from __future__ import annotations

from flask import Blueprint, g, jsonify, request
from sqlalchemy import desc

from ..audit import log_activity
from ..extensions import db
from ..models import ActivityLog, Branch, Device, Role, SyncLog, User
from ..security import generate_device_api_key, hash_password, require_auth
from ..validators import clean_str, to_int, utcnow, validate_code, validate_required_fields

admin_bp = Blueprint("admin", __name__, url_prefix="/api")


# ─── Branches ──────────────────────────────────────────────────────────────

@admin_bp.get("/branches")
@require_auth()
def list_branches():
    if g.current_user.role_name.upper() in ("ADMIN", "SUPER_ADMIN"):
        branches = Branch.query.filter_by(is_deleted=False).order_by(Branch.code.asc()).all()
    else:
        branches = Branch.query.filter_by(id=g.current_user.branch_id, is_deleted=False).all()
    return jsonify({"branches": [b.to_dict() for b in branches]})


@admin_bp.post("/branches")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def create_branch():
    data = request.get_json(silent=True) or {}
    err = validate_required_fields(data, ["code", "name"])
    if err:
        return jsonify({"error": err}), 400
    ok, code = validate_code(data["code"], "branch code")
    if not ok:
        return jsonify({"error": code}), 400

    if Branch.query.filter_by(code=code).first():
        return jsonify({"error": f"Branch code '{code}' already exists."}), 409

    branch = Branch(
        code=code.upper(),
        name=clean_str(data["name"], 120),
        address=clean_str(data.get("address", ""), 255),
        phone=clean_str(data.get("phone", ""), 40),
        is_active=bool(data.get("is_active", True)),
        created_by=g.current_user.username,
        updated_at=utcnow(),
    )
    db.session.add(branch)
    db.session.flush()
    log_activity(
        action="CREATE",
        entity_type="branch",
        entity_uuid=branch.uuid,
        new_values=branch.to_dict(),
        branch_id=branch.id,
        user_id=g.current_user.id,
        actor_label=g.current_user.username,
    )
    db.session.commit()
    return jsonify({"branch": branch.to_dict()}), 201


@admin_bp.put("/branches/<int:branch_id>")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def update_branch(branch_id: int):
    branch = db.session.get(Branch, branch_id)
    if not branch or branch.is_deleted:
        return jsonify({"error": "Branch not found."}), 404
    data = request.get_json(silent=True) or {}
    old_snap = branch.to_dict()
    if "name" in data:
        branch.name = clean_str(data["name"], 120)
    if "address" in data:
        branch.address = clean_str(data["address"], 255)
    if "phone" in data:
        branch.phone = clean_str(data["phone"], 40)
    if "is_active" in data:
        branch.is_active = bool(data["is_active"])
    branch.updated_at = utcnow()
    log_activity(
        action="UPDATE",
        entity_type="branch",
        entity_uuid=branch.uuid,
        old_values=old_snap,
        new_values=branch.to_dict(),
        branch_id=branch.id,
        user_id=g.current_user.id,
        actor_label=g.current_user.username,
    )
    db.session.commit()
    return jsonify({"branch": branch.to_dict()})


# ─── Users & Roles ─────────────────────────────────────────────────────────

@admin_bp.get("/roles")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def list_roles():
    roles = Role.query.order_by(Role.id.asc()).all()
    return jsonify({"roles": [r.to_dict() for r in roles]})


@admin_bp.get("/users")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def list_users():
    users = User.query.filter_by(is_deleted=False).order_by(User.id.asc()).all()
    return jsonify({"users": [u.to_dict() for u in users]})


@admin_bp.post("/users")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def create_user():
    data = request.get_json(silent=True) or {}
    err = validate_required_fields(data, ["username", "password", "full_name", "role"])
    if err:
        return jsonify({"error": err}), 400

    username = clean_str(data["username"], 64)
    if len(str(data["password"])) < 6:
        return jsonify({"error": "Password must be at least 6 characters."}), 400
    if User.query.filter_by(username=username).first():
        return jsonify({"error": f"Username '{username}' already exists."}), 409

    role_name = clean_str(data["role"], 32).upper()
    role = Role.query.filter_by(name=role_name).first()
    if not role:
        return jsonify({"error": f"Unknown role '{role_name}'."}), 400

    branch_id = data.get("branch_id")
    if role_name != "ADMIN" and not branch_id:
        return jsonify({"error": "Branch assignment is required for branch/staff users."}), 400
    if branch_id is not None and not db.session.get(Branch, int(branch_id)):
        return jsonify({"error": "Selected branch does not exist."}), 400

    user = User(
        username=username,
        password_hash=hash_password(str(data["password"])),
        full_name=clean_str(data["full_name"], 120),
        email=clean_str(data.get("email", ""), 120),
        phone=clean_str(data.get("phone", ""), 40),
        role_id=role.id,
        branch_id=int(branch_id) if branch_id is not None else None,
        is_active=bool(data.get("is_active", True)),
        created_by=g.current_user.username,
        updated_at=utcnow(),
    )
    db.session.add(user)
    db.session.flush()
    log_activity(
        action="CREATE",
        entity_type="user",
        entity_uuid=user.uuid,
        new_values=user.to_dict(),
        branch_id=user.branch_id,
        user_id=g.current_user.id,
        actor_label=g.current_user.username,
    )
    db.session.commit()
    return jsonify({"user": user.to_dict()}), 201


@admin_bp.put("/users/<int:user_id>")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def update_user(user_id: int):
    user = db.session.get(User, user_id)
    if not user or user.is_deleted:
        return jsonify({"error": "User not found."}), 404
    data = request.get_json(silent=True) or {}
    old_snap = user.to_dict()

    if "full_name" in data:
        user.full_name = clean_str(data["full_name"], 120)
    if "email" in data:
        user.email = clean_str(data["email"], 120)
    if "phone" in data:
        user.phone = clean_str(data["phone"], 40)
    if "is_active" in data:
        user.is_active = bool(data["is_active"])
    if "role" in data:
        role = Role.query.filter_by(name=clean_str(data["role"], 32).upper()).first()
        if not role:
            return jsonify({"error": "Invalid role."}), 400
        user.role_id = role.id
    if "branch_id" in data:
        user.branch_id = int(data["branch_id"]) if data["branch_id"] else None
    if data.get("password"):
        if len(str(data["password"])) < 6:
            return jsonify({"error": "Password must be at least 6 characters."}), 400
        user.password_hash = hash_password(str(data["password"]))

    user.updated_at = utcnow()
    log_activity(
        action="UPDATE",
        entity_type="user",
        entity_uuid=user.uuid,
        old_values=old_snap,
        new_values=user.to_dict(),
        branch_id=user.branch_id,
        user_id=g.current_user.id,
        actor_label=g.current_user.username,
    )
    db.session.commit()
    return jsonify({"user": user.to_dict()})


@admin_bp.delete("/users/<int:user_id>")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def delete_user(user_id: int):
    user = db.session.get(User, user_id)
    if not user or user.is_deleted:
        return jsonify({"error": "User not found."}), 404
    if user.id == g.current_user.id:
        return jsonify({"error": "Cannot delete your own active admin account."}), 400

    old_snap = user.to_dict()
    user.is_deleted = True
    user.is_active = False
    user.updated_at = utcnow()
    log_activity(
        action="DELETE",
        entity_type="user",
        entity_uuid=user.uuid,
        old_values=old_snap,
        new_values={"is_deleted": True},
        branch_id=user.branch_id,
        user_id=g.current_user.id,
        actor_label=g.current_user.username,
    )
    db.session.commit()
    return jsonify({"status": "deleted"})


# ─── Devices (Per-Device API Keys, Revocable by Admin) ─────────────────────

@admin_bp.get("/devices")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def list_devices():
    devices = Device.query.filter_by(is_deleted=False).order_by(Device.id.desc()).all()
    return jsonify({"devices": [d.to_dict() for d in devices]})


@admin_bp.post("/devices")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def create_device():
    data = request.get_json(silent=True) or {}
    err = validate_required_fields(data, ["branch_id", "device_name"])
    if err:
        return jsonify({"error": err}), 400

    branch = db.session.get(Branch, int(data["branch_id"]))
    if not branch or branch.is_deleted:
        return jsonify({"error": "Branch not found."}), 404

    raw_key, prefix, key_hash = generate_device_api_key()
    device = Device(
        branch_id=branch.id,
        device_name=clean_str(data["device_name"], 120),
        api_key_prefix=prefix,
        api_key_hash=key_hash,
        is_active=True,
        created_by=g.current_user.username,
        updated_at=utcnow(),
    )
    db.session.add(device)
    db.session.flush()
    log_activity(
        action="CREATE",
        entity_type="device",
        entity_uuid=device.uuid,
        new_values=device.to_dict(),
        branch_id=branch.id,
        user_id=g.current_user.id,
        actor_label=g.current_user.username,
    )
    db.session.commit()
    # Return plaintext key ONLY once at creation
    return jsonify({"device": device.to_dict(), "api_key": raw_key}), 201


@admin_bp.post("/devices/<int:device_id>/revoke")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def revoke_device(device_id: int):
    device = db.session.get(Device, device_id)
    if not device or device.is_deleted:
        return jsonify({"error": "Device not found."}), 404

    old_snap = device.to_dict()
    device.is_active = False
    device.revoked_at = utcnow()
    device.updated_at = utcnow()
    log_activity(
        action="REVOKE",
        entity_type="device",
        entity_uuid=device.uuid,
        old_values=old_snap,
        new_values=device.to_dict(),
        branch_id=device.branch_id,
        user_id=g.current_user.id,
        actor_label=g.current_user.username,
    )
    db.session.commit()
    return jsonify({"device": device.to_dict()})


# ─── Activity Logs & Sync Logs ─────────────────────────────────────────────

@admin_bp.get("/activity-logs")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def list_activity_logs():
    query = ActivityLog.query
    branch_id = request.args.get("branch_id", "").strip()
    entity_type = clean_str(request.args.get("entity_type", ""), 64)
    action = clean_str(request.args.get("action", ""), 32).upper()

    if branch_id.isdigit():
        query = query.filter(ActivityLog.branch_id == int(branch_id))
    if entity_type:
        query = query.filter(ActivityLog.entity_type == entity_type)
    if action:
        query = query.filter(ActivityLog.action == action)

    page = max(1, to_int(request.args.get("page", 1), 1))
    per_page = max(1, min(200, to_int(request.args.get("per_page", 40), 40)))
    total = query.count()
    logs = query.order_by(desc(ActivityLog.created_at)).offset((page - 1) * per_page).limit(per_page).all()
    return jsonify({
        "items": [l.to_dict() for l in logs],
        "pagination": {"page": page, "per_page": per_page, "total": total},
    })


@admin_bp.get("/sync-logs")
@require_auth(roles=["ADMIN", "SUPER_ADMIN"])
def list_sync_logs():
    logs = SyncLog.query.order_by(desc(SyncLog.received_at)).limit(100).all()
    return jsonify({
        "items": [
            {
                "id": s.id,
                "event_uuid": s.event_uuid,
                "branch_id": s.branch_id,
                "device_id": s.device_id,
                "entity_type": s.entity_type,
                "record_uuid": s.record_uuid,
                "operation": s.operation,
                "status": s.status,
                "message": s.message,
                "received_at": s.received_at.isoformat() if s.received_at else None,
            }
            for s in logs
        ]
    })
