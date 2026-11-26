"""Branches API."""
import secrets
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity

from app import db
from app.models import Branch
from app.utils import admin_required, log_activity

branches_bp = Blueprint("branches", __name__)


@branches_bp.get("")
@jwt_required()
def list_branches():
    branches = Branch.query.filter_by(is_active=True).all()
    return jsonify([b.to_dict() for b in branches])


@branches_bp.post("")
@admin_required
def create_branch():
    data = request.get_json() or {}
    if not data.get("name") or not data.get("code"):
        return jsonify({"error": "name and code required"}), 400
    if Branch.query.filter_by(code=data["code"]).first():
        return jsonify({"error": "Branch code already exists"}), 409
    branch = Branch(
        name=data["name"],
        code=data["code"].upper(),
        address=data.get("address"),
        phone=data.get("phone"),
        api_key=secrets.token_hex(32),
    )
    db.session.add(branch)
    db.session.commit()
    log_activity("create_branch", "branch", branch.id,
                 f"Branch {branch.name} created", user_id=get_jwt_identity())
    return jsonify(branch.to_dict()), 201


@branches_bp.get("/<bid>")
@jwt_required()
def get_branch(bid):
    branch = Branch.query.get_or_404(bid)
    return jsonify(branch.to_dict())


@branches_bp.put("/<bid>")
@admin_required
def update_branch(bid):
    branch = Branch.query.get_or_404(bid)
    data = request.get_json() or {}
    for f in ("name", "address", "phone", "is_active"):
        if f in data:
            setattr(branch, f, data[f])
    db.session.commit()
    return jsonify(branch.to_dict())


@branches_bp.post("/<bid>/regenerate-key")
@admin_required
def regen_key(bid):
    branch = Branch.query.get_or_404(bid)
    branch.api_key = secrets.token_hex(32)
    db.session.commit()
    return jsonify({"api_key": branch.api_key})
