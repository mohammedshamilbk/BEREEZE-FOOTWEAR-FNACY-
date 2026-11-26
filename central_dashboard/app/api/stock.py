"""Stock API."""
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from sqlalchemy import func

from app import db
from app.models import StockEntry, Product, User
from app.utils import log_activity, paginate

stock_bp = Blueprint("stock", __name__)


@stock_bp.get("")
@jwt_required()
def list_entries():
    uid  = get_jwt_identity()
    user = User.query.get(uid)
    query = StockEntry.query.order_by(StockEntry.entered_at.desc())

    if user.role != "admin":
        query = query.filter(StockEntry.branch_id == user.branch_id)
    else:
        bid = request.args.get("branch_id")
        if bid:
            query = query.filter(StockEntry.branch_id == bid)

    df = request.args.get("date_from")
    dt = request.args.get("date_to")
    if df:
        query = query.filter(StockEntry.entered_at >= df)
    if dt:
        query = query.filter(StockEntry.entered_at <= dt + " 23:59:59")

    return jsonify(paginate(query, lambda s: s.to_dict()))


@stock_bp.post("")
@jwt_required()
def create_entry():
    uid  = get_jwt_identity()
    user = User.query.get_or_404(uid)
    data = request.get_json() or {}
    branch_id = data.get("branch_id", user.branch_id)
    if user.role != "admin" and branch_id != user.branch_id:
        return jsonify({"error": "Access denied"}), 403

    entry = StockEntry(
        branch_id=branch_id,
        product_id=data.get("product_id"),
        product_name=data.get("product_name"),
        entry_type=data.get("entry_type", "in"),
        quantity=data.get("quantity", 0),
        reference=data.get("reference"),
        notes=data.get("notes"),
        user_id=uid,
    )
    db.session.add(entry)
    db.session.commit()
    log_activity("create_stock", "stock", entry.id,
                 f"Stock {entry.entry_type}: {entry.quantity} of {entry.product_name}",
                 user_id=uid, branch_id=branch_id)
    return jsonify(entry.to_dict()), 201


@stock_bp.get("/levels")
@jwt_required()
def stock_levels():
    """Current stock level per product per branch (sum in - sum out)."""
    uid  = get_jwt_identity()
    user = User.query.get(uid)

    query = db.session.query(
        StockEntry.branch_id,
        StockEntry.product_id,
        StockEntry.product_name,
        func.sum(
            func.case(
                (StockEntry.entry_type.in_(["in", "adjustment"]), StockEntry.quantity),
                else_=-StockEntry.quantity,
            )
        ).label("level"),
    )

    if user.role != "admin":
        query = query.filter(StockEntry.branch_id == user.branch_id)
    elif request.args.get("branch_id"):
        query = query.filter(StockEntry.branch_id == request.args["branch_id"])

    rows = query.group_by(
        StockEntry.branch_id, StockEntry.product_id, StockEntry.product_name
    ).all()

    return jsonify([{
        "branch_id": r.branch_id,
        "product_id": r.product_id,
        "product_name": r.product_name,
        "level": float(r.level or 0),
    } for r in rows])
