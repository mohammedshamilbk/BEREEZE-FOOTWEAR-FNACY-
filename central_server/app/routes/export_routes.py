# central_server/app/routes/export_routes.py
"""Excel (openpyxl) and PDF (reportlab) export endpoints."""

from __future__ import annotations

from datetime import datetime, timezone

from flask import Blueprint, Response, g, jsonify, request
from sqlalchemy import desc

from ..models import Bill
from ..security import require_auth, resolve_branch_scope
from ..services.export_service import build_excel_workbook, build_pdf_report
from .data_routes import _parse_branch_param, query_filtered_bills, query_filtered_items

export_bp = Blueprint("export", __name__, url_prefix="/api/export")


def _filters_description(branch_id: int | None) -> str:
    parts = [f"branch={branch_id or 'ALL'}"]
    if request.args.get("start_date"):
        parts.append(f"from={request.args.get('start_date')}")
    if request.args.get("end_date"):
        parts.append(f"to={request.args.get('end_date')}")
    if request.args.get("q"):
        parts.append(f"search={request.args.get('q')}")
    return ", ".join(parts)


@export_bp.get("/excel")
@require_auth()
def export_excel():
    req_branch = _parse_branch_param()
    if req_branch == -1:
        return jsonify({"error": "Invalid branch_id."}), 400
    branch_id, err_resp = resolve_branch_scope(g.current_user, req_branch)
    if err_resp:
        return err_resp

    bills = query_filtered_bills(branch_id).order_by(desc(Bill.bill_date)).limit(5000).all()
    items = query_filtered_items(branch_id).limit(5000).all()
    content = build_excel_workbook(bills, items, _filters_description(branch_id))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return Response(
        content,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=bereeze_report_{stamp}.xlsx"},
    )


@export_bp.get("/pdf")
@require_auth()
def export_pdf():
    req_branch = _parse_branch_param()
    if req_branch == -1:
        return jsonify({"error": "Invalid branch_id."}), 400
    branch_id, err_resp = resolve_branch_scope(g.current_user, req_branch)
    if err_resp:
        return err_resp

    bills = query_filtered_bills(branch_id).order_by(desc(Bill.bill_date)).limit(1000).all()
    content = build_pdf_report(bills, _filters_description(branch_id))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return Response(
        content,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=bereeze_report_{stamp}.pdf"},
    )
