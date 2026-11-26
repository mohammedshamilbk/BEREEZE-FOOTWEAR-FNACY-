"""Customers API."""
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity

from app import db
from app.models import Customer, User
from app.utils import paginate, log_activity

customers_bp = Blueprint("customers", __name__)


@customers_bp.get("")
@jwt_required()
def list_customers():
    uid  = get_jwt_identity()
    user = User.query.get(uid)
    query = Customer.query.order_by(Customer.name)

    if user.role != "admin":
        query = query.filter(Customer.branch_id == user.branch_id)
    else:
        bid = request.args.get("branch_id")
        if bid:
            query = query.filter(Customer.branch_id == bid)

    search = request.args.get("search")
    if search:
        query = query.filter(
            Customer.name.ilike(f"%{search}%") |
            Customer.phone.ilike(f"%{search}%")
        )
    return jsonify(paginate(query, lambda c: c.to_dict()))


@customers_bp.post("")
@jwt_required()
def create_customer():
    uid  = get_jwt_identity()
    user = User.query.get_or_404(uid)
    data = request.get_json() or {}
    branch_id = data.get("branch_id", user.branch_id)
    if not data.get("name"):
        return jsonify({"error": "name required"}), 400
    customer = Customer(
        name=data["name"],
        phone=data.get("phone"),
        email=data.get("email"),
        address=data.get("address"),
        branch_id=branch_id,
    )
    db.session.add(customer)
    db.session.commit()
    log_activity("create_customer", "customer", customer.id,
                 f"Customer {customer.name} created",
                 user_id=uid, branch_id=branch_id)
    return jsonify(customer.to_dict()), 201


@customers_bp.get("/<cid>")
@jwt_required()
def get_customer(cid):
    customer = Customer.query.get_or_404(cid)
    return jsonify(customer.to_dict())


@customers_bp.put("/<cid>")
@jwt_required()
def update_customer(cid):
    uid  = get_jwt_identity()
    user = User.query.get(uid)
    customer = Customer.query.get_or_404(cid)
    if user.role != "admin" and customer.branch_id != user.branch_id:
        return jsonify({"error": "Access denied"}), 403
    data = request.get_json() or {}
    for f in ("name", "phone", "email", "address"):
        if f in data:
            setattr(customer, f, data[f])
    db.session.commit()
    return jsonify(customer.to_dict())
