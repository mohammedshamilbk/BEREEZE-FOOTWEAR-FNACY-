# central_server/app/routes/data_routes.py
"""
Authenticated reporting, search, filtering, dashboard summary, and SSE endpoints.
All queries enforce branch-level isolation via resolve_branch_scope().
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from flask import Blueprint, Response, g, jsonify, request, stream_with_context
from sqlalchemy import asc, desc, func, or_

from ..audit import log_activity, sse_broadcaster
from ..extensions import db
from ..models import Bill, BillItem, Branch, Customer, Expense, Item, PosUser, StockMovement
from ..security import require_auth, resolve_branch_scope
from ..validators import clean_str, iso_dt, parse_dt, to_float, to_int, utcnow

data_bp = Blueprint("data", __name__, url_prefix="/api")


def _parse_branch_param() -> Optional[int]:
    raw = request.args.get("branch_id", "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return -1


def _date_bounds():
    start_raw = request.args.get("start_date", "").strip()
    end_raw = request.args.get("end_date", "").strip()
    start_dt = parse_dt(f"{start_raw}T00:00:00Z") if len(start_raw) == 10 else parse_dt(start_raw)
    end_dt = parse_dt(f"{end_raw}T23:59:59.999999Z") if len(end_raw) == 10 else parse_dt(end_raw)
    return start_dt, end_dt


def _pagination():
    page = max(1, to_int(request.args.get("page", 1), 1))
    per_page = max(1, min(200, to_int(request.args.get("per_page", 25), 25)))
    return page, per_page


def query_filtered_bills(branch_id: Optional[int]):
    """Build parameterized SQLAlchemy query for bills using current request filters."""
    q_text = clean_str(request.args.get("q", ""), 120)
    user_filter = clean_str(request.args.get("user", request.args.get("user_id", "")), 64)
    status_filter = clean_str(request.args.get("status", ""), 32).upper()
    start_dt, end_dt = _date_bounds()

    query = Bill.query.filter(Bill.is_deleted.is_(False))
    if branch_id is not None:
        query = query.filter(Bill.branch_id == branch_id)
    if start_dt:
        query = query.filter(Bill.bill_date >= start_dt)
    if end_dt:
        query = query.filter(Bill.bill_date <= end_dt)
    if status_filter and status_filter != "ALL":
        query = query.filter(Bill.status == status_filter)
    if user_filter:
        if user_filter.isdigit():
            query = query.filter(
                or_(
                    Bill.local_user_id == int(user_filter),
                    Bill.created_by == f"user:{user_filter}",
                )
            )
        else:
            query = query.filter(
                or_(
                    Bill.user_uuid == user_filter,
                    Bill.created_by.ilike(f"%{user_filter}%"),
                )
            )
    if q_text:
        like = f"%{q_text}%"
        item_bill_ids = db.session.query(BillItem.bill_id).filter(
            or_(BillItem.item_name.ilike(like), BillItem.item_code.ilike(like))
        )
        query = query.filter(
            or_(
                Bill.bill_number.ilike(like),
                Bill.customer_name.ilike(like),
                Bill.customer_phone.ilike(like),
                Bill.id.in_(item_bill_ids),
            )
        )
    return query


def query_filtered_items(branch_id: Optional[int]):
    q_text = clean_str(request.args.get("q", ""), 120)
    low_only = request.args.get("low_stock", "").lower() in ("1", "true", "yes")

    query = Item.query.filter(Item.is_deleted.is_(False))
    if branch_id is not None:
        query = query.filter(Item.branch_id == branch_id)
    if low_only:
        query = query.filter(Item.stock_quantity <= Item.reorder_level)
    if q_text:
        like = f"%{q_text}%"
        query = query.filter(
            or_(
                Item.item_code.ilike(like),
                Item.item_name.ilike(like),
                Item.category.ilike(like),
                Item.manufacturer.ilike(like),
                Item.barcode.ilike(like),
            )
        )
    return query


@data_bp.get("/bills")
@require_auth()
def list_bills():
    req_branch = _parse_branch_param()
    if req_branch == -1:
        return jsonify({"error": "Invalid branch_id."}), 400
    branch_id, err_resp = resolve_branch_scope(g.current_user, req_branch)
    if err_resp:
        return err_resp

    query = query_filtered_bills(branch_id)
    sort_by = request.args.get("sort_by", "bill_date")
    sort_dir = request.args.get("sort_dir", "desc").lower()
    sort_cols = {
        "bill_date": Bill.bill_date,
        "bill_number": Bill.bill_number,
        "total_amount": Bill.total_amount,
        "customer_name": Bill.customer_name,
        "status": Bill.status,
    }
    col = sort_cols.get(sort_by, Bill.bill_date)
    query = query.order_by(asc(col) if sort_dir == "asc" else desc(col))

    page, per_page = _pagination()
    total = query.count()
    rows = query.offset((page - 1) * per_page).limit(per_page).all()
    include_items = request.args.get("include_items", "false").lower() == "true"

    return jsonify({
        "items": [b.to_dict(include_items=include_items) for b in rows],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": max(1, (total + per_page - 1) // per_page),
        },
    })


@data_bp.get("/bills/<bill_uuid>")
@require_auth()
def get_bill_detail(bill_uuid: str):
    bill = Bill.query.filter_by(uuid=bill_uuid, is_deleted=False).first()
    if not bill:
        return jsonify({"error": "Bill not found."}), 404
    _, err_resp = resolve_branch_scope(g.current_user, bill.branch_id)
    if err_resp:
        return err_resp
    return jsonify({"bill": bill.to_dict(include_items=True)})


@data_bp.get("/sales")
@require_auth()
def get_sales_analytics():
    req_branch = _parse_branch_param()
    if req_branch == -1:
        return jsonify({"error": "Invalid branch_id."}), 400
    branch_id, err_resp = resolve_branch_scope(g.current_user, req_branch)
    if err_resp:
        return err_resp

    bills = (
        query_filtered_bills(branch_id)
        .filter(Bill.status == "COMPLETED")
        .order_by(asc(Bill.bill_date))
        .all()
    )

    by_day: dict[str, dict] = defaultdict(lambda: {"date": "", "bills": 0, "revenue": 0.0, "discount": 0.0})
    by_mode: dict[str, float] = defaultdict(float)
    by_branch: dict[str, dict] = defaultdict(lambda: {"branch_code": "", "branch_name": "", "bills": 0, "revenue": 0.0})

    for b in bills:
        day_str = b.bill_date.strftime("%Y-%m-%d") if b.bill_date else "unknown"
        d_entry = by_day[day_str]
        d_entry["date"] = day_str
        d_entry["bills"] += 1
        d_entry["revenue"] += float(b.total_amount or 0)
        d_entry["discount"] += float(b.total_discount or 0)

        mode = (b.payment_mode or "CASH").split("(")[0].strip().upper() or "CASH"
        by_mode[mode] += float(b.total_amount or 0)

        bcode = b.branch.code if b.branch else str(b.branch_id)
        br_entry = by_branch[bcode]
        br_entry["branch_code"] = bcode
        br_entry["branch_name"] = b.branch.name if b.branch else bcode
        br_entry["bills"] += 1
        br_entry["revenue"] += float(b.total_amount or 0)

    total_rev = sum(float(b.total_amount or 0) for b in bills)
    return jsonify({
        "total_bills": len(bills),
        "total_revenue": round(total_rev, 2),
        "daily": sorted(by_day.values(), key=lambda x: x["date"]),
        "by_payment_mode": [{"mode": k, "amount": round(v, 2)} for k, v in by_mode.items()],
        "by_branch": list(by_branch.values()),
    })


@data_bp.get("/stock")
@require_auth()
def list_stock():
    req_branch = _parse_branch_param()
    if req_branch == -1:
        return jsonify({"error": "Invalid branch_id."}), 400
    branch_id, err_resp = resolve_branch_scope(g.current_user, req_branch)
    if err_resp:
        return err_resp

    query = query_filtered_items(branch_id)
    sort_by = request.args.get("sort_by", "item_name")
    sort_dir = request.args.get("sort_dir", "asc").lower()
    sort_cols = {
        "item_name": Item.item_name,
        "item_code": Item.item_code,
        "stock_quantity": Item.stock_quantity,
        "selling_price": Item.selling_price,
        "category": Item.category,
    }
    col = sort_cols.get(sort_by, Item.item_name)
    query = query.order_by(desc(col) if sort_dir == "desc" else asc(col))

    page, per_page = _pagination()
    total = query.count()
    rows = query.offset((page - 1) * per_page).limit(per_page).all()

    return jsonify({
        "items": [i.to_dict() for i in rows],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": max(1, (total + per_page - 1) // per_page),
        },
    })


@data_bp.put("/stock/<item_uuid>")
@require_auth(roles=["ADMIN", "MANAGER"])
def update_master_item(item_uuid: str):
    item = Item.query.filter_by(uuid=item_uuid, is_deleted=False).first()
    if not item:
        return jsonify({"error": "Item not found."}), 404
    _, err_resp = resolve_branch_scope(g.current_user, item.branch_id)
    if err_resp:
        return err_resp

    data = request.get_json(silent=True) or {}
    old_snap = item.to_dict()
    if "item_name" in data:
        item.item_name = clean_str(data["item_name"], 180)
    if "selling_price" in data:
        item.selling_price = to_float(data["selling_price"], item.selling_price)
    if "purchase_price" in data:
        item.purchase_price = to_float(data["purchase_price"], item.purchase_price)
    if "reorder_level" in data:
        item.reorder_level = to_int(data["reorder_level"], item.reorder_level)
    if "category" in data:
        item.category = clean_str(data["category"], 80)

    item.updated_at = utcnow()
    log_activity(
        action="UPDATE",
        entity_type="item_master",
        entity_uuid=item.uuid,
        old_values=old_snap,
        new_values=item.to_dict(),
        branch_id=item.branch_id,
        user_id=g.current_user.id,
        actor_label=g.current_user.username,
    )
    db.session.commit()
    return jsonify({"item": item.to_dict()})


@data_bp.get("/customers")
@require_auth()
def list_customers():
    req_branch = _parse_branch_param()
    if req_branch == -1:
        return jsonify({"error": "Invalid branch_id."}), 400
    branch_id, err_resp = resolve_branch_scope(g.current_user, req_branch)
    if err_resp:
        return err_resp

    q_text = clean_str(request.args.get("q", ""), 120)
    query = Customer.query.filter(Customer.is_deleted.is_(False))
    if branch_id is not None:
        query = query.filter(Customer.branch_id == branch_id)
    if q_text:
        like = f"%{q_text}%"
        query = query.filter(
            or_(
                Customer.customer_code.ilike(like),
                Customer.customer_name.ilike(like),
                Customer.phone.ilike(like),
                Customer.city.ilike(like),
            )
        )

    sort_by = request.args.get("sort_by", "customer_name")
    sort_dir = request.args.get("sort_dir", "asc").lower()
    sort_cols = {
        "customer_name": Customer.customer_name,
        "loyalty_points": Customer.loyalty_points,
        "outstanding_amount": Customer.outstanding_amount,
    }
    col = sort_cols.get(sort_by, Customer.customer_name)
    query = query.order_by(desc(col) if sort_dir == "desc" else asc(col))

    page, per_page = _pagination()
    total = query.count()
    rows = query.offset((page - 1) * per_page).limit(per_page).all()

    return jsonify({
        "items": [c.to_dict() for c in rows],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": max(1, (total + per_page - 1) // per_page),
        },
    })


@data_bp.get("/expenses")
@require_auth()
def list_expenses():
    req_branch = _parse_branch_param()
    if req_branch == -1:
        return jsonify({"error": "Invalid branch_id."}), 400
    branch_id, err_resp = resolve_branch_scope(g.current_user, req_branch)
    if err_resp:
        return err_resp

    start_dt, end_dt = _date_bounds()
    query = Expense.query.filter(Expense.is_deleted.is_(False))
    if branch_id is not None:
        query = query.filter(Expense.branch_id == branch_id)
    if start_dt:
        query = query.filter(Expense.expense_date >= start_dt)
    if end_dt:
        query = query.filter(Expense.expense_date <= end_dt)

    page, per_page = _pagination()
    total = query.count()
    rows = query.order_by(desc(Expense.expense_date)).offset((page - 1) * per_page).limit(per_page).all()
    return jsonify({
        "items": [e.to_dict() for e in rows],
        "pagination": {"page": page, "per_page": per_page, "total": total},
    })


@data_bp.get("/dashboard/summary")
@require_auth()
def dashboard_summary():
    req_branch = _parse_branch_param()
    if req_branch == -1:
        return jsonify({"error": "Invalid branch_id."}), 400
    branch_id, err_resp = resolve_branch_scope(g.current_user, req_branch)
    if err_resp:
        return err_resp

    now = utcnow()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start_dt, end_dt = _date_bounds()

    # 1. Today's KPI (branch-scoped)
    today_q = Bill.query.filter(
        Bill.is_deleted.is_(False),
        Bill.status == "COMPLETED",
        Bill.bill_date >= today_start,
    )
    if branch_id is not None:
        today_q = today_q.filter(Bill.branch_id == branch_id)
    today_bills = today_q.all()
    today_sales = sum(float(b.total_amount or 0) for b in today_bills)

    # 2. Filtered / Period Bills
    period_q = query_filtered_bills(branch_id).filter(Bill.status == "COMPLETED")
    period_bills = period_q.all()
    period_sales = sum(float(b.total_amount or 0) for b in period_bills)

    # 3. Totals per branch
    branches_q = Branch.query.filter(Branch.is_deleted.is_(False), Branch.is_active.is_(True))
    if branch_id is not None:
        branches_q = branches_q.filter(Branch.id == branch_id)
    branches = branches_q.order_by(Branch.code.asc()).all()

    branch_totals = []
    for br in branches:
        br_today = sum(float(b.total_amount or 0) for b in today_bills if b.branch_id == br.id)
        br_period = [b for b in period_bills if b.branch_id == br.id]
        branch_totals.append({
            "branch_id": br.id,
            "branch_code": br.code,
            "branch_name": br.name,
            "today_sales": round(br_today, 2),
            "period_sales": round(sum(float(b.total_amount or 0) for b in br_period), 2),
            "bill_count": len(br_period),
        })

    # 4. Daily Sales Trend (last 14 days or date range)
    trend_start = start_dt or (today_start - timedelta(days=13))
    trend_q = Bill.query.filter(
        Bill.is_deleted.is_(False),
        Bill.status == "COMPLETED",
        Bill.bill_date >= trend_start,
    )
    if end_dt:
        trend_q = trend_q.filter(Bill.bill_date <= end_dt)
    if branch_id is not None:
        trend_q = trend_q.filter(Bill.branch_id == branch_id)

    daily_map: dict[str, float] = defaultdict(float)
    payment_map: dict[str, float] = defaultdict(float)
    for b in trend_q.all():
        dkey = b.bill_date.strftime("%Y-%m-%d") if b.bill_date else today_start.strftime("%Y-%m-%d")
        daily_map[dkey] += float(b.total_amount or 0)
        pm = (b.payment_mode or "CASH").split("(")[0].strip().upper() or "CASH"
        payment_map[pm] += float(b.total_amount or 0)

    daily_trend = [{"date": d, "revenue": round(v, 2)} for d, v in sorted(daily_map.items())]
    payment_breakdown = [{"mode": k, "amount": round(v, 2)} for k, v in payment_map.items()]

    # 5. Top Selling Items
    top_q = (
        db.session.query(
            BillItem.item_code,
            BillItem.item_name,
            func.sum(BillItem.quantity).label("qty_sold"),
            func.sum(BillItem.total_amount).label("revenue"),
        )
        .join(Bill, Bill.id == BillItem.bill_id)
        .filter(Bill.is_deleted.is_(False), Bill.status == "COMPLETED", BillItem.is_deleted.is_(False))
    )
    if branch_id is not None:
        top_q = top_q.filter(Bill.branch_id == branch_id)
    if start_dt:
        top_q = top_q.filter(Bill.bill_date >= start_dt)
    if end_dt:
        top_q = top_q.filter(Bill.bill_date <= end_dt)
    top_items = [
        {
            "item_code": r.item_code,
            "item_name": r.item_name,
            "qty_sold": int(r.qty_sold or 0),
            "revenue": round(float(r.revenue or 0), 2),
        }
        for r in top_q.group_by(BillItem.item_code, BillItem.item_name)
        .order_by(desc("qty_sold"))
        .limit(8)
        .all()
    ]

    # 6. Low Stock Items
    low_q = Item.query.filter(
        Item.is_deleted.is_(False),
        Item.status == "ACTIVE",
        Item.stock_quantity <= Item.reorder_level,
    )
    if branch_id is not None:
        low_q = low_q.filter(Item.branch_id == branch_id)
    low_stock_items = [i.to_dict() for i in low_q.order_by(asc(Item.stock_quantity)).limit(15).all()]

    # 7. Recent Bills
    recent_q = query_filtered_bills(branch_id).order_by(desc(Bill.bill_date)).limit(12)
    recent_bills = [b.to_dict() for b in recent_q.all()]

    # 8. Expenses Total (period)
    exp_q = Expense.query.filter(Expense.is_deleted.is_(False))
    if branch_id is not None:
        exp_q = exp_q.filter(Expense.branch_id == branch_id)
    if start_dt:
        exp_q = exp_q.filter(Expense.expense_date >= start_dt)
    if end_dt:
        exp_q = exp_q.filter(Expense.expense_date <= end_dt)
    total_expenses = sum(float(e.amount or 0) for e in exp_q.all())

    # 9. Customer Count & Branch Staff Filter List
    cust_q = Customer.query.filter(Customer.is_deleted.is_(False))
    if branch_id is not None:
        cust_q = cust_q.filter(Customer.branch_id == branch_id)

    pos_users_q = PosUser.query.filter(PosUser.is_deleted.is_(False))
    if branch_id is not None:
        pos_users_q = pos_users_q.filter(PosUser.branch_id == branch_id)

    return jsonify({
        "kpis": {
            "today_sales": round(today_sales, 2),
            "today_bills": len(today_bills),
            "period_sales": round(period_sales, 2),
            "period_bills": len(period_bills),
            "total_expenses": round(total_expenses, 2),
            "low_stock_count": low_q.count(),
            "customer_count": cust_q.count(),
        },
        "branch_totals": branch_totals,
        "daily_trend": daily_trend,
        "payment_breakdown": payment_breakdown,
        "top_items": top_items,
        "low_stock_items": low_stock_items,
        "recent_bills": recent_bills,
        "staff_filters": [
            {"local_user_id": u.local_user_id, "username": u.username, "full_name": u.full_name, "branch_id": u.branch_id}
            for u in pos_users_q.order_by(PosUser.username.asc()).all()
        ],
    })


@data_bp.get("/stream")
@require_auth()
def sse_stream():
    """Server-Sent Events endpoint for near-live dashboard updates."""
    return Response(
        stream_with_context(sse_broadcaster.stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
