"""Bills / Invoices API."""
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from sqlalchemy import and_

from app import db, socketio
from app.models import Bill, BillItem, Customer, User, Branch
from app.utils import admin_required, login_required, log_activity, paginate

bills_bp = Blueprint("bills", __name__)


def _branch_filter(query, uid):
    """Restrict query to user's branch unless admin."""
    user = User.query.get(uid)
    if user and user.role != "admin":
        query = query.filter(Bill.branch_id == user.branch_id)
    return query, user


@bills_bp.get("")
@jwt_required()
def list_bills():
    uid   = get_jwt_identity()
    query = Bill.query.order_by(Bill.billed_at.desc())
    query, user = _branch_filter(query, uid)

    # Filters
    branch_id = request.args.get("branch_id")
    if branch_id and (not user or user.role == "admin"):
        query = query.filter(Bill.branch_id == branch_id)

    date_from = request.args.get("date_from")
    date_to   = request.args.get("date_to")
    if date_from:
        query = query.filter(Bill.billed_at >= date_from)
    if date_to:
        query = query.filter(Bill.billed_at <= date_to + " 23:59:59")

    user_id_filter = request.args.get("user_id")
    if user_id_filter and user and user.role == "admin":
        query = query.filter(Bill.user_id == user_id_filter)

    search = request.args.get("search")
    if search:
        query = query.filter(Bill.bill_number.ilike(f"%{search}%"))

    return jsonify(paginate(query, lambda b: b.to_dict()))


@bills_bp.post("")
@jwt_required()
def create_bill():
    uid  = get_jwt_identity()
    user = User.query.get_or_404(uid)
    data = request.get_json() or {}

    # Validate branch access
    branch_id = data.get("branch_id", user.branch_id)
    if user.role != "admin" and branch_id != user.branch_id:
        return jsonify({"error": "Cannot create bill for another branch"}), 403

    bill = Bill(
        bill_number=data.get("bill_number") or _next_bill_number(branch_id),
        branch_id=branch_id,
        customer_id=data.get("customer_id"),
        user_id=uid,
        subtotal=data.get("subtotal", 0),
        discount=data.get("discount", 0),
        tax=data.get("tax", 0),
        total=data.get("total", 0),
        payment_method=data.get("payment_method", "cash"),
        payment_status=data.get("payment_status", "paid"),
        amount_paid=data.get("amount_paid", 0),
        notes=data.get("notes"),
        local_id=data.get("local_id"),
    )
    db.session.add(bill)
    db.session.flush()   # get bill.id

    for item_data in data.get("items", []):
        item = BillItem(
            bill_id=bill.id,
            product_id=item_data.get("product_id"),
            product_name=item_data.get("product_name"),
            sku=item_data.get("sku"),
            quantity=item_data.get("quantity", 1),
            unit_price=item_data.get("unit_price", 0),
            discount=item_data.get("discount", 0),
            total=item_data.get("total", 0),
        )
        db.session.add(item)

    db.session.commit()
    log_activity("create_bill", "bill", bill.id,
                 f"Bill {bill.bill_number} created for ₹{bill.total}",
                 user_id=uid, branch_id=branch_id)

    # Real-time push to admin dashboard
    socketio.emit("new_bill", bill.to_dict(include_items=True), room="admins")

    return jsonify(bill.to_dict(include_items=True)), 201


@bills_bp.get("/<bid>")
@jwt_required()
def get_bill(bid):
    uid  = get_jwt_identity()
    bill = Bill.query.get_or_404(bid)
    user = User.query.get(uid)
    if user.role != "admin" and bill.branch_id != user.branch_id:
        return jsonify({"error": "Access denied"}), 403
    return jsonify(bill.to_dict(include_items=True))


@bills_bp.put("/<bid>")
@jwt_required()
def update_bill(bid):
    uid  = get_jwt_identity()
    bill = Bill.query.get_or_404(bid)
    user = User.query.get(uid)
    if user.role != "admin" and bill.branch_id != user.branch_id:
        return jsonify({"error": "Access denied"}), 403
    data = request.get_json() or {}
    for f in ("payment_status", "payment_method", "amount_paid", "notes"):
        if f in data:
            setattr(bill, f, data[f])
    db.session.commit()
    log_activity("update_bill", "bill", bill.id,
                 f"Bill {bill.bill_number} updated", user_id=uid)
    return jsonify(bill.to_dict(include_items=True))


def _next_bill_number(branch_id):
    from datetime import date
    branch = Branch.query.get(branch_id)
    prefix = (branch.code if branch else "GEN") + "-" + date.today().strftime("%Y%m%d") + "-"
    count  = Bill.query.filter(Bill.bill_number.startswith(prefix)).count()
    return f"{prefix}{count + 1:04d}"
