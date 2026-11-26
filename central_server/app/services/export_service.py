# central_server/app/services/export_service.py
"""
Excel (openpyxl) and PDF (reportlab) export generators for central reports.
"""

from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import List

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..models import Bill, Item


def build_excel_workbook(bills: List[Bill], items: List[Item], filters_desc: str) -> bytes:
    """Create a multi-tab styled .xlsx workbook containing Summary, Bills, and Stock."""
    wb = openpyxl.Workbook()
    ws_summary = wb.active
    ws_summary.title = "Branch Summary"

    header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    title_font = Font(name="Calibri", size=14, bold=True, color="0F172A")
    border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    ws_summary["A1"] = "BEREEZE FOOTWEAR FANCY - CENTRAL REPORT"
    ws_summary["A1"].font = title_font
    ws_summary["A2"] = f"Filters: {filters_desc}"
    ws_summary["A3"] = f"Generated (UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}"

    completed_bills = [b for b in bills if b.status == "COMPLETED" and not b.is_deleted]
    total_revenue = sum(float(b.total_amount or 0) for b in completed_bills)
    total_discount = sum(float(b.total_discount or 0) for b in completed_bills)
    low_stock = [i for i in items if not i.is_deleted and int(i.stock_quantity or 0) <= int(i.reorder_level or 10)]

    ws_summary.append([])
    ws_summary.append(["Metric", "Value"])
    for c in range(1, 3):
        cell = ws_summary.cell(row=5, column=c)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = border

    metrics = [
        ("Total Bills (Filtered)", len(bills)),
        ("Completed Bills", len(completed_bills)),
        ("Gross Sales (INR)", round(total_revenue, 2)),
        ("Total Discounts (INR)", round(total_discount, 2)),
        ("Tracked SKUs", len(items)),
        ("Low Stock SKUs", len(low_stock)),
    ]
    for idx, (k, v) in enumerate(metrics, start=6):
        ws_summary.cell(row=idx, column=1, value=k).border = border
        val_cell = ws_summary.cell(row=idx, column=2, value=v)
        val_cell.border = border
        val_cell.alignment = Alignment(horizontal="right")

    # Sheet 2: Bills
    ws_bills = wb.create_sheet("Bills")
    bill_headers = [
        "Branch", "Bill Number", "Bill Date", "Customer", "Phone",
        "Payment Mode", "Subtotal", "Discount", "Total Amount", "Paid", "Status",
    ]
    ws_bills.append(bill_headers)
    for col in range(1, len(bill_headers) + 1):
        c = ws_bills.cell(row=1, column=col)
        c.fill = header_fill
        c.font = header_font
        c.border = border

    for b in bills:
        ws_bills.append([
            b.branch.code if b.branch else "",
            b.bill_number,
            b.bill_date.strftime("%Y-%m-%d %H:%M") if b.bill_date else "",
            b.customer_name or "Walk-In",
            b.customer_phone or "",
            b.payment_mode or "",
            round(float(b.subtotal or 0), 2),
            round(float(b.total_discount or 0), 2),
            round(float(b.total_amount or 0), 2),
            round(float(b.paid_amount or 0), 2),
            b.status,
        ])

    # Sheet 3: Stock
    ws_stock = wb.create_sheet("Stock Inventory")
    stock_headers = [
        "Branch", "Item Code", "Item Name", "Category", "Brand",
        "Cost Price", "Selling Price", "Stock Qty", "Reorder Level", "Status",
    ]
    ws_stock.append(stock_headers)
    for col in range(1, len(stock_headers) + 1):
        c = ws_stock.cell(row=1, column=col)
        c.fill = header_fill
        c.font = header_font
        c.border = border

    for it in items:
        ws_stock.append([
            it.branch.code if it.branch else "",
            it.item_code,
            it.item_name,
            it.category,
            it.manufacturer,
            round(float(it.purchase_price or 0), 2),
            round(float(it.selling_price or 0), 2),
            int(it.stock_quantity or 0),
            int(it.reorder_level or 10),
            "LOW STOCK" if int(it.stock_quantity or 0) <= int(it.reorder_level or 10) else it.status,
        ])

    for ws in (ws_summary, ws_bills, ws_stock):
        for col_idx in range(1, ws.max_column + 1):
            col_letter = get_column_letter(col_idx)
            max_len = 12
            for row_idx in range(1, ws.max_row + 1):
                val = ws.cell(row=row_idx, column=col_idx).value
                if val is not None:
                    max_len = max(max_len, len(str(val)))
            ws.column_dimensions[col_letter].width = min(max_len + 4, 42)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_pdf_report(bills: List[Bill], filters_desc: str) -> bytes:
    """Create a clean A4 PDF sales & bills report using ReportLab."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
    )
    styles = getSampleStyleSheet()
    elements = [
        Paragraph("<b>Bereeze Footwear Fancy — Central Sales Report</b>", styles["Title"]),
        Paragraph(f"Filters: {filters_desc}", styles["Normal"]),
        Paragraph(
            f"Generated (UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}",
            styles["Small"] if "Small" in styles else styles["Normal"],
        ),
        Spacer(1, 8),
    ]

    completed = [b for b in bills if b.status == "COMPLETED" and not b.is_deleted]
    total_sales = sum(float(b.total_amount or 0) for b in completed)
    total_disc = sum(float(b.total_discount or 0) for b in completed)

    summary_table = Table(
        [
            ["Total Bills", "Completed Bills", "Total Discounts (INR)", "Gross Revenue (INR)"],
            [str(len(bills)), str(len(completed)), f"{total_disc:,.2f}", f"{total_sales:,.2f}"],
        ],
        colWidths=[42 * mm, 42 * mm, 48 * mm, 48 * mm],
    )
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F766E")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#F8FAFC")),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(summary_table)
    elements.append(Spacer(1, 12))

    rows = [["Branch", "Bill No", "Date", "Customer", "Mode", "Total (INR)", "Status"]]
    for b in bills[:250]:
        rows.append([
            b.branch.code if b.branch else "-",
            b.bill_number[:18],
            b.bill_date.strftime("%Y-%m-%d %H:%M") if b.bill_date else "-",
            (b.customer_name or "Walk-In")[:20],
            (b.payment_mode or "-")[:14],
            f"{float(b.total_amount or 0):,.2f}",
            b.status,
        ])

    tbl = Table(rows, colWidths=[20 * mm, 32 * mm, 30 * mm, 36 * mm, 24 * mm, 22 * mm, 20 * mm])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("ALIGN", (5, 1), (5, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    elements.append(tbl)

    doc.build(elements)
    return buf.getvalue()
