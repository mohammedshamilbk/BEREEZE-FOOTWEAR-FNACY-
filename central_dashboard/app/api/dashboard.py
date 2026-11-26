"""Dashboard summary API + export (Excel / PDF)."""
from io import BytesIO
from datetime import date

from flask import Blueprint, request, jsonify, send_file
from flask_jwt_extended import jwt_required, get_jwt_identity
from sqlalchemy import func

from app import db
from app.models import Bill, Branch, Customer, StockEntry, User

dashboard_bp = Blueprint("dashboard", __name__)


def _get_user(uid):
    return User.query.get(uid)


@dashboard_bp.get("/overview")
@jwt_required()
def overview():
    uid  = get_jwt_identity()
    user = _get_user(uid)

    today_str = date.today().isoformat()

    def bill_q():
        q = db.session.query
        if user.role != "admin":
            return Bill.query.filter(Bill.branch_id == user.branch_id)
        return Bill.query

    # Today's totals
    today_q = Bill.query.filter(func.date(Bill.billed_at) == today_str)
    if user.role != "admin":
        today_q = today_q.filter(Bill.branch_id == user.branch_id)
    today_agg = db.session.query(
        func.count(Bill.id).label("bills"),
        func.sum(Bill.total).label("revenue"),
    ).filter(func.date(Bill.billed_at) == today_str)
    if user.role != "admin":
        today_agg = today_agg.filter(Bill.branch_id == user.branch_id)
    t = today_agg.first()

    # Branch-wise today
    branch_q = db.session.query(
        Bill.branch_id,
        func.count(Bill.id).label("bills"),
        func.sum(Bill.total).label("revenue"),
    ).filter(func.date(Bill.billed_at) == today_str)
    if user.role != "admin":
        branch_q = branch_q.filter(Bill.branch_id == user.branch_id)
    branch_today = branch_q.group_by(Bill.branch_id).all()

    branches = {b.id: b.name for b in Branch.query.all()}

    # Stock low-level alert (< 10 units)
    low_stock_q = db.session.query(
        StockEntry.branch_id,
        StockEntry.product_name,
        func.sum(
            func.case(
                (StockEntry.entry_type.in_(["in", "adjustment"]), StockEntry.quantity),
                else_=-StockEntry.quantity,
            )
        ).label("level"),
    )
    if user.role != "admin":
        low_stock_q = low_stock_q.filter(StockEntry.branch_id == user.branch_id)
    low_stock = [
        {"branch_id": r.branch_id, "product_name": r.product_name, "level": float(r.level or 0)}
        for r in low_stock_q.group_by(
            StockEntry.branch_id, StockEntry.product_name
        ).having(func.sum(
            func.case(
                (StockEntry.entry_type.in_(["in", "adjustment"]), StockEntry.quantity),
                else_=-StockEntry.quantity,
            )
        ) < 10).all()
    ]

    return jsonify({
        "today": {
            "date": today_str,
            "bills": t.bills or 0,
            "revenue": float(t.revenue or 0),
        },
        "by_branch": [
            {
                "branch_id": r.branch_id,
                "branch_name": branches.get(r.branch_id, r.branch_id),
                "bills": r.bills,
                "revenue": float(r.revenue or 0),
            }
            for r in branch_today
        ],
        "low_stock_alerts": low_stock,
        "total_branches": Branch.query.filter_by(is_active=True).count(),
        "total_customers": Customer.query.count(),
    })


@dashboard_bp.get("/export/excel")
@jwt_required()
def export_excel():
    """Export bills to Excel (.xlsx)."""
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment
    except ImportError:
        return jsonify({"error": "openpyxl not installed. Run: pip install openpyxl"}), 500

    uid  = get_jwt_identity()
    user = _get_user(uid)
    df   = request.args.get("date_from", date.today().isoformat())
    dt   = request.args.get("date_to",   date.today().isoformat())

    query = Bill.query.filter(
        func.date(Bill.billed_at) >= df,
        func.date(Bill.billed_at) <= dt,
    ).order_by(Bill.billed_at.desc())
    if user.role != "admin":
        query = query.filter(Bill.branch_id == user.branch_id)
    bills = query.all()

    wb  = openpyxl.Workbook()
    ws  = wb.active
    ws.title = "Bills Export"

    headers = ["Bill No", "Date", "Branch", "Customer", "Subtotal",
               "Discount", "Tax", "Total", "Payment", "Status"]
    hdr_fill = PatternFill("solid", fgColor="2563EB")
    hdr_font = Font(color="FFFFFF", bold=True)
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center")

    for row, b in enumerate(bills, 2):
        ws.cell(row=row, column=1,  value=b.bill_number)
        ws.cell(row=row, column=2,  value=b.billed_at.strftime("%Y-%m-%d %H:%M") if b.billed_at else "")
        ws.cell(row=row, column=3,  value=b.branch.name if b.branch else "")
        ws.cell(row=row, column=4,  value=b.customer.name if b.customer else "Walk-in")
        ws.cell(row=row, column=5,  value=float(b.subtotal))
        ws.cell(row=row, column=6,  value=float(b.discount))
        ws.cell(row=row, column=7,  value=float(b.tax))
        ws.cell(row=row, column=8,  value=float(b.total))
        ws.cell(row=row, column=9,  value=b.payment_method)
        ws.cell(row=row, column=10, value=b.payment_status)

    # Auto-width
    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 40)

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(
        buf,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=f"bills_{df}_to_{dt}.xlsx",
    )


@dashboard_bp.get("/export/pdf")
@jwt_required()
def export_pdf():
    """Export bills summary to PDF."""
    try:
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib import colors
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
        from reportlab.lib.styles import getSampleStyleSheet
    except ImportError:
        return jsonify({"error": "reportlab not installed. Run: pip install reportlab"}), 500

    uid  = get_jwt_identity()
    user = _get_user(uid)
    df   = request.args.get("date_from", date.today().isoformat())
    dt   = request.args.get("date_to",   date.today().isoformat())

    query = Bill.query.filter(
        func.date(Bill.billed_at) >= df,
        func.date(Bill.billed_at) <= dt,
    ).order_by(Bill.billed_at.desc())
    if user.role != "admin":
        query = query.filter(Bill.branch_id == user.branch_id)
    bills = query.all()

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), topMargin=30)
    styles = getSampleStyleSheet()
    elements = [
        Paragraph(f"Bills Report: {df} to {dt}", styles["Title"]),
        Spacer(1, 12),
    ]

    table_data = [["Bill No", "Date", "Branch", "Customer", "Total", "Payment", "Status"]]
    for b in bills:
        table_data.append([
            b.bill_number,
            b.billed_at.strftime("%Y-%m-%d") if b.billed_at else "",
            b.branch.name if b.branch else "",
            b.customer.name if b.customer else "Walk-in",
            f"{float(b.total):,.2f}",
            b.payment_method,
            b.payment_status,
        ])

    tbl = Table(table_data, repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2563EB")),
        ("TEXTCOLOR",  (0, 0), (-1, 0), colors.white),
        ("FONTNAME",   (0, 0), (-1, 0), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#EFF6FF")]),
        ("GRID",       (0, 0), (-1, -1), 0.5, colors.grey),
        ("FONTSIZE",   (0, 0), (-1, -1), 8),
    ]))
    elements.append(tbl)
    doc.build(elements)
    buf.seek(0)
    return send_file(
        buf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"bills_{df}_to_{dt}.pdf",
    )
