"""Sales summary API."""
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from sqlalchemy import func, cast, Date
from datetime import date, timedelta

from app import db
from app.models import Bill, User

sales_bp = Blueprint("sales", __name__)


@sales_bp.get("/summary")
@jwt_required()
def summary():
    uid  = get_jwt_identity()
    user = User.query.get(uid)

    date_from = request.args.get("date_from", date.today().isoformat())
    date_to   = request.args.get("date_to",   date.today().isoformat())
    branch_id = request.args.get("branch_id")

    query = db.session.query(
        Bill.branch_id,
        func.date(Bill.billed_at).label("sale_date"),
        func.count(Bill.id).label("bill_count"),
        func.sum(Bill.total).label("total_sales"),
        func.sum(Bill.discount).label("total_discount"),
        func.sum(Bill.tax).label("total_tax"),
    ).filter(
        func.date(Bill.billed_at) >= date_from,
        func.date(Bill.billed_at) <= date_to,
        Bill.payment_status.in_(["paid", "partial"]),
    )

    if user.role != "admin":
        query = query.filter(Bill.branch_id == user.branch_id)
    elif branch_id:
        query = query.filter(Bill.branch_id == branch_id)

    rows = query.group_by(Bill.branch_id, func.date(Bill.billed_at)).all()

    result = []
    for r in rows:
        result.append({
            "branch_id": r.branch_id,
            "sale_date": str(r.sale_date),
            "bill_count": r.bill_count,
            "total_sales": float(r.total_sales or 0),
            "total_discount": float(r.total_discount or 0),
            "total_tax": float(r.total_tax or 0),
        })
    return jsonify(result)


@sales_bp.get("/today")
@jwt_required()
def today():
    uid  = get_jwt_identity()
    user = User.query.get(uid)
    today_str = date.today().isoformat()

    query = db.session.query(
        func.count(Bill.id).label("bills"),
        func.sum(Bill.total).label("revenue"),
        func.sum(Bill.discount).label("discounts"),
    ).filter(func.date(Bill.billed_at) == today_str)

    if user.role != "admin":
        query = query.filter(Bill.branch_id == user.branch_id)

    r = query.first()
    return jsonify({
        "date": today_str,
        "bills": r.bills or 0,
        "revenue": float(r.revenue or 0),
        "discounts": float(r.discounts or 0),
    })
