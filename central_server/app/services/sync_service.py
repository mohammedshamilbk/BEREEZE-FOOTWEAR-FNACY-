# central_server/app/services/sync_service.py
"""
Idempotent batch sync processor & delta stock reconciler.

Conflict rules:
  - Duplicate event_uuid in sync_log -> ignored idempotently (never duplicated).
  - Entity fields -> Last-Write-Wins by updated_at timestamp.
  - Stock changes -> Applied as atomic deltas via item_stock_delta events,
    never overwritten by master updates.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional, Tuple

from ..audit import log_activity, sse_broadcaster
from ..extensions import db
from ..models import (
    Bill,
    BillItem,
    Branch,
    CashRegister,
    Customer,
    Device,
    Expense,
    GameSession,
    GameStation,
    Item,
    PosTransaction,
    PosUser,
    PurchaseBill,
    PurchaseBillItem,
    PurchasePayment,
    StockMovement,
    Supplier,
    SyncLog,
)
from ..validators import clean_str, iso_dt, parse_dt, to_float, to_int, utcnow

logger = logging.getLogger(__name__)


def _pick(data: dict, *keys: str, default: Any = None) -> Any:
    for k in keys:
        if k in data and data[k] is not None:
            return data[k]
    return default


def _is_stale(existing_obj: Any, incoming_ts) -> bool:
    existing_ts = parse_dt(getattr(existing_obj, "updated_at", None))
    if existing_ts and incoming_ts and incoming_ts < existing_ts:
        return True
    return False


def _record_sync_log(
    event_uuid: str,
    branch_id: int,
    device_id: Optional[int],
    entity_type: str,
    record_uuid: str,
    operation: str,
    status: str,
    message: str = "",
) -> None:
    db.session.add(
        SyncLog(
            event_uuid=event_uuid,
            branch_id=branch_id,
            device_id=device_id,
            entity_type=entity_type,
            record_uuid=record_uuid,
            operation=operation,
            status=status,
            message=message[:500],
            received_at=utcnow(),
        )
    )


def _apply_stock_delta(
    branch: Branch,
    device: Device,
    event_uuid: str,
    record_uuid: str,
    delta: int,
    data: dict,
    incoming_ts,
) -> Tuple[str, str]:
    if StockMovement.query.filter_by(event_uuid=event_uuid).first():
        return "DUPLICATE", "Stock movement already applied"

    item_code = clean_str(_pick(data, "item_code", "itemCode", default=""), 64)
    item = Item.query.filter_by(uuid=record_uuid, branch_id=branch.id).first()
    if not item and item_code:
        item = Item.query.filter_by(branch_id=branch.id, item_code=item_code).first()

    if not item:
        return "REJECTED", f"Item {record_uuid} ({item_code}) not found for stock delta"

    before_qty = int(item.stock_quantity or 0)
    after_qty = before_qty + int(delta)
    item.stock_quantity = after_qty
    existing_ts = parse_dt(item.updated_at)
    if not existing_ts or incoming_ts > existing_ts:
        item.updated_at = incoming_ts

    movement = StockMovement(
        uuid=str(uuid.uuid4()),
        event_uuid=event_uuid,
        branch_id=branch.id,
        item_uuid=item.uuid,
        item_code=item.item_code,
        delta=int(delta),
        quantity_before=before_qty,
        quantity_after=after_qty,
        reason=clean_str(data.get("reason", "SYNC_DELTA"), 80),
        created_by=f"device:{device.device_name}",
        updated_at=incoming_ts,
    )
    db.session.add(movement)
    log_activity(
        action="STOCK_DELTA",
        entity_type="item_master",
        entity_uuid=item.uuid,
        old_values={"stock_quantity": before_qty},
        new_values={"stock_quantity": after_qty, "delta": int(delta), "item_code": item.item_code},
        branch_id=branch.id,
        actor_label=f"branch:{branch.code}/{device.device_name}",
    )
    return "APPLIED", f"Stock delta {delta:+d} applied ({before_qty} -> {after_qty})"


def _upsert_item(branch: Branch, device: Device, rec_uuid: str, data: dict, incoming_ts) -> Tuple[str, str]:
    item_code = clean_str(_pick(data, "itemCode", "item_code", default=""), 64)
    item = Item.query.filter_by(uuid=rec_uuid).first()
    if not item and item_code:
        item = Item.query.filter_by(branch_id=branch.id, item_code=item_code).first()

    is_new = item is None
    old_snap = item.to_dict() if item else None

    if item and _is_stale(item, incoming_ts):
        return "DUPLICATE", "Skipped stale item update (older updated_at)"

    if is_new:
        item = Item(
            uuid=rec_uuid,
            branch_id=branch.id,
            item_code=item_code or rec_uuid[:12],
            stock_quantity=to_int(_pick(data, "initial_stock", "stockQuantity", "stock_quantity", default=0)),
        )
        db.session.add(item)

    item.local_item_id = to_int(_pick(data, "itemId", "local_item_id", default=item.local_item_id))
    item.item_code = item_code or item.item_code
    item.item_name = clean_str(_pick(data, "itemName", "item_name", default=item.item_name), 180)
    item.category = clean_str(_pick(data, "category", default="General"), 80) or "General"
    item.manufacturer = clean_str(_pick(data, "manufacturer", default=""), 100)
    item.purchase_price = to_float(_pick(data, "purchasePrice", "purchase_price", default=0))
    item.selling_price = to_float(_pick(data, "sellingPrice", "selling_price", default=0))
    barcode = clean_str(_pick(data, "barcode", default=""), 80)
    item.barcode = barcode or None
    item.reorder_level = to_int(_pick(data, "reorderLevel", "reorder_level", default=10), 10)
    item.size = clean_str(_pick(data, "size", default=""), 32)
    item.color = clean_str(_pick(data, "color", default=""), 40)
    item.material = clean_str(_pick(data, "material", default=""), 60)
    item.status = clean_str(_pick(data, "status", default="ACTIVE"), 32)
    item.is_deleted = bool(_pick(data, "is_deleted", default=False))
    item.created_by = clean_str(_pick(data, "created_by", default=f"branch:{branch.code}"), 100)
    item.updated_at = incoming_ts

    db.session.flush()
    log_activity(
        action="DELETE" if item.is_deleted else ("CREATE" if is_new else "UPDATE"),
        entity_type="item_master",
        entity_uuid=item.uuid,
        old_values=old_snap,
        new_values=item.to_dict(),
        branch_id=branch.id,
        actor_label=f"branch:{branch.code}/{device.device_name}",
    )
    return "APPLIED", "Item upserted"


def _upsert_customer(branch: Branch, device: Device, rec_uuid: str, data: dict, incoming_ts) -> Tuple[str, str]:
    code = clean_str(_pick(data, "customerCode", "customer_code", default=""), 64)
    cust = Customer.query.filter_by(uuid=rec_uuid).first()
    if not cust and code:
        cust = Customer.query.filter_by(branch_id=branch.id, customer_code=code).first()

    is_new = cust is None
    old_snap = cust.to_dict() if cust else None
    if cust and _is_stale(cust, incoming_ts):
        return "DUPLICATE", "Skipped stale customer update"

    if is_new:
        cust = Customer(uuid=rec_uuid, branch_id=branch.id, customer_code=code or rec_uuid[:12])
        db.session.add(cust)

    cust.local_customer_id = to_int(_pick(data, "customerId", "local_customer_id", default=cust.local_customer_id))
    cust.customer_code = code or cust.customer_code
    cust.customer_name = clean_str(_pick(data, "customerName", "customer_name", default="Customer"), 150)
    cust.phone = clean_str(_pick(data, "phone", default=""), 40)
    cust.email = clean_str(_pick(data, "email", default=""), 120)
    cust.address = clean_str(_pick(data, "address", default=""), 255)
    cust.city = clean_str(_pick(data, "city", default=""), 80)
    cust.state = clean_str(_pick(data, "state", default=""), 80)
    cust.pincode = clean_str(_pick(data, "pincode", default=""), 20)
    cust.credit_limit = to_float(_pick(data, "creditLimit", "credit_limit", default=0))
    cust.outstanding_amount = to_float(_pick(data, "outstandingAmount", "outstanding_amount", default=0))
    cust.customer_type = clean_str(_pick(data, "customerType", "customer_type", default="REGULAR"), 32)
    cust.loyalty_points = to_float(_pick(data, "loyaltyPoints", "loyalty_points", default=0))
    cust.registration_date = parse_dt(_pick(data, "registrationDate", "registration_date"))
    cust.last_purchase_date = parse_dt(_pick(data, "lastPurchaseDate", "last_purchase_date"))
    cust.status = clean_str(_pick(data, "status", default="ACTIVE"), 32)
    cust.is_deleted = bool(_pick(data, "is_deleted", default=False))
    cust.created_by = clean_str(_pick(data, "created_by", default=f"branch:{branch.code}"), 100)
    cust.updated_at = incoming_ts

    db.session.flush()
    log_activity(
        action="DELETE" if cust.is_deleted else ("CREATE" if is_new else "UPDATE"),
        entity_type="customer",
        entity_uuid=cust.uuid,
        old_values=old_snap,
        new_values=cust.to_dict(),
        branch_id=branch.id,
        actor_label=f"branch:{branch.code}/{device.device_name}",
    )
    return "APPLIED", "Customer upserted"


def _upsert_bill(branch: Branch, device: Device, rec_uuid: str, data: dict, incoming_ts) -> Tuple[str, str]:
    bill_number = clean_str(_pick(data, "billNumber", "bill_number", default=""), 64)
    bill = Bill.query.filter_by(uuid=rec_uuid).first()
    if not bill and bill_number:
        bill = Bill.query.filter_by(branch_id=branch.id, bill_number=bill_number).first()

    is_new = bill is None
    old_snap = bill.to_dict() if bill else None
    if bill and _is_stale(bill, incoming_ts):
        return "DUPLICATE", "Skipped stale bill update"

    if is_new:
        bill = Bill(uuid=rec_uuid, branch_id=branch.id, bill_number=bill_number or rec_uuid[:14])
        db.session.add(bill)

    bill.local_bill_id = to_int(_pick(data, "billId", "local_bill_id", default=bill.local_bill_id))
    bill.bill_number = bill_number or bill.bill_number
    bill.bill_type = clean_str(_pick(data, "billType", "bill_type", default="SALES"), 32)
    bill.bill_date = parse_dt(_pick(data, "billDate", "bill_date"), default=utcnow())
    bill.customer_uuid = _pick(data, "customer_uuid")
    cust_name = clean_str(_pick(data, "customerName", "customer_name", default=""), 150)
    cust_phone = clean_str(_pick(data, "customerPhone", "customer_phone", default=""), 40)
    if not cust_name and bill.customer_uuid:
        c = Customer.query.filter_by(uuid=bill.customer_uuid).first()
        if c:
            cust_name = c.customer_name
            cust_phone = cust_phone or c.phone
    bill.customer_name = cust_name or "Walk-In Customer"
    bill.customer_phone = cust_phone
    bill.supplier_uuid = _pick(data, "supplier_uuid")
    bill.user_uuid = _pick(data, "user_uuid")
    bill.local_user_id = to_int(_pick(data, "userId", "local_user_id", default=0))
    bill.subtotal = to_float(_pick(data, "subtotal", default=0))
    bill.total_discount = to_float(_pick(data, "totalDiscount", "total_discount", default=0))
    bill.total_amount = to_float(_pick(data, "totalAmount", "total_amount", default=0))
    bill.paid_amount = to_float(_pick(data, "paidAmount", "paid_amount", default=0))
    bill.payment_mode = clean_str(_pick(data, "paymentMode", "payment_mode", default="CASH"), 120)
    bill.status = clean_str(_pick(data, "status", default="COMPLETED"), 32)
    bill.remarks = clean_str(_pick(data, "remarks", default=""), 500)
    bill.is_deleted = bool(_pick(data, "is_deleted", default=False))
    bill.created_by = clean_str(_pick(data, "created_by", default=f"user:{bill.local_user_id}"), 100)
    bill.updated_at = incoming_ts

    db.session.flush()

    # Upsert nested line items idempotently by uuid
    for idx, item_data in enumerate(_pick(data, "items", default=[]) or []):
        bi_uuid = clean_str(item_data.get("uuid"), 36) or str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{bill.uuid}:{idx}"))
        bi = BillItem.query.filter_by(uuid=bi_uuid).first()
        if bi is None:
            bi = BillItem(uuid=bi_uuid, branch_id=branch.id, bill_id=bill.id, bill_uuid=bill.uuid)
            db.session.add(bi)
        bi.item_uuid = item_data.get("item_uuid")
        bi.local_item_id = to_int(_pick(item_data, "itemId", "local_item_id", default=0))
        bi.item_code = clean_str(_pick(item_data, "itemCode", "item_code", default="ITEM"), 64)
        bi.item_name = clean_str(_pick(item_data, "itemName", "item_name", default="Item"), 180)
        bi.quantity = to_int(_pick(item_data, "quantity", default=1), 1)
        bi.unit_price = to_float(_pick(item_data, "unitPrice", "unit_price", default=0))
        bi.discount = to_float(_pick(item_data, "discount", default=0))
        bi.total_amount = to_float(_pick(item_data, "totalAmount", "total_amount", default=0))
        bi.is_deleted = bool(item_data.get("is_deleted", False))
        bi.updated_at = incoming_ts

    db.session.flush()
    log_activity(
        action="DELETE" if bill.is_deleted else ("CREATE" if is_new else "UPDATE"),
        entity_type="bill",
        entity_uuid=bill.uuid,
        old_values=old_snap,
        new_values=bill.to_dict(include_items=True),
        branch_id=branch.id,
        actor_label=f"branch:{branch.code}/{device.device_name}",
    )
    return "APPLIED", "Bill upserted"


def _upsert_expense(branch: Branch, device: Device, rec_uuid: str, data: dict, incoming_ts) -> Tuple[str, str]:
    exp = Expense.query.filter_by(uuid=rec_uuid).first()
    is_new = exp is None
    old_snap = exp.to_dict() if exp else None
    if exp and _is_stale(exp, incoming_ts):
        return "DUPLICATE", "Skipped stale expense update"

    if is_new:
        exp = Expense(uuid=rec_uuid, branch_id=branch.id)
        db.session.add(exp)

    exp.local_expense_id = to_int(_pick(data, "expense_id", "local_expense_id", default=0))
    exp.expense_date = parse_dt(_pick(data, "expense_date"), default=utcnow())
    exp.category = clean_str(_pick(data, "category", default="General"), 100)
    exp.description = clean_str(_pick(data, "description", default=""), 255)
    exp.amount = to_float(_pick(data, "amount", default=0))
    exp.payment_mode = clean_str(_pick(data, "payment_mode", default="CASH"), 40)
    exp.user_uuid = _pick(data, "user_uuid")
    exp.local_user_id = to_int(_pick(data, "user_id", "local_user_id", default=0))
    exp.is_deleted = bool(_pick(data, "is_deleted", default=False))
    exp.created_by = clean_str(_pick(data, "created_by", default=f"branch:{branch.code}"), 100)
    exp.updated_at = incoming_ts

    db.session.flush()
    log_activity(
        action="DELETE" if exp.is_deleted else ("CREATE" if is_new else "UPDATE"),
        entity_type="expense",
        entity_uuid=exp.uuid,
        old_values=old_snap,
        new_values=exp.to_dict(),
        branch_id=branch.id,
        actor_label=f"branch:{branch.code}/{device.device_name}",
    )
    return "APPLIED", "Expense upserted"


def _upsert_pos_user(branch: Branch, rec_uuid: str, data: dict, incoming_ts) -> Tuple[str, str]:
    uname = clean_str(_pick(data, "username", default=""), 80)
    pu = PosUser.query.filter_by(uuid=rec_uuid).first()
    if not pu and uname:
        pu = PosUser.query.filter_by(branch_id=branch.id, username=uname).first()
    if pu and _is_stale(pu, incoming_ts):
        return "DUPLICATE", "Skipped stale pos user"
    if pu is None:
        pu = PosUser(uuid=rec_uuid, branch_id=branch.id, username=uname or rec_uuid[:12])
        db.session.add(pu)
    pu.local_user_id = to_int(_pick(data, "userId", "local_user_id", default=0))
    pu.full_name = clean_str(_pick(data, "fullName", "full_name", default=pu.username), 120)
    pu.role = clean_str(_pick(data, "role", default="CASHIER"), 32)
    pu.email = clean_str(_pick(data, "email", default=""), 120)
    pu.phone = clean_str(_pick(data, "phone", default=""), 40)
    pu.status = clean_str(_pick(data, "status", default="ACTIVE"), 32)
    pu.daily_sales_target = to_float(_pick(data, "dailySalesTarget", "daily_sales_target", default=0))
    pu.is_deleted = bool(_pick(data, "is_deleted", default=False))
    pu.updated_at = incoming_ts
    return "APPLIED", "POS user upserted"


def _upsert_supplier(branch: Branch, rec_uuid: str, data: dict, incoming_ts) -> Tuple[str, str]:
    code = clean_str(_pick(data, "supplierCode", "supplier_code", default=""), 64)
    sup = Supplier.query.filter_by(uuid=rec_uuid).first()
    if not sup and code:
        sup = Supplier.query.filter_by(branch_id=branch.id, supplier_code=code).first()
    if sup and _is_stale(sup, incoming_ts):
        return "DUPLICATE", "Skipped stale supplier"
    if sup is None:
        sup = Supplier(uuid=rec_uuid, branch_id=branch.id, supplier_code=code or rec_uuid[:12])
        db.session.add(sup)
    sup.local_supplier_id = to_int(_pick(data, "supplierId", "local_supplier_id", default=0))
    sup.supplier_name = clean_str(_pick(data, "supplierName", "supplier_name", default=sup.supplier_code), 150)
    sup.phone = clean_str(_pick(data, "phone", default=""), 40)
    sup.email = clean_str(_pick(data, "email", default=""), 120)
    sup.state = clean_str(_pick(data, "state", default=""), 80)
    sup.tax_regn = clean_str(_pick(data, "taxRegn", "tax_regn", default=""), 64)
    sup.gstin = clean_str(_pick(data, "gstin", default=""), 64)
    sup.outstanding_balance = to_float(_pick(data, "outstandingBalance", "outstanding_balance", default=0))
    sup.status = clean_str(_pick(data, "status", default="ACTIVE"), 32)
    sup.is_deleted = bool(_pick(data, "is_deleted", default=False))
    sup.updated_at = incoming_ts
    return "APPLIED", "Supplier upserted"


def _upsert_other_entity(branch: Branch, entity_type: str, rec_uuid: str, data: dict, incoming_ts) -> Tuple[str, str]:
    """Handle purchase_bill, purchase_bill_item, purchase_payment, cash_register, pos_transaction, game_*."""
    if entity_type == "purchase_bill":
        bno = clean_str(_pick(data, "bill_number", default=""), 64)
        obj = PurchaseBill.query.filter_by(uuid=rec_uuid).first() or (
            PurchaseBill.query.filter_by(branch_id=branch.id, bill_number=bno).first() if bno else None
        )
        if obj and _is_stale(obj, incoming_ts):
            return "DUPLICATE", "Skipped stale purchase_bill"
        if obj is None:
            obj = PurchaseBill(uuid=rec_uuid, branch_id=branch.id, bill_number=bno or rec_uuid[:12])
            db.session.add(obj)
        obj.supplier_uuid = _pick(data, "supplier_uuid")
        obj.purchase_date = parse_dt(_pick(data, "purchase_date"), default=utcnow())
        obj.total_amount = to_float(_pick(data, "total_amount", default=0))
        obj.paid_amount = to_float(_pick(data, "paid_amount", default=0))
        obj.balance_due = to_float(_pick(data, "balance_due", default=0))
        obj.status = clean_str(_pick(data, "status", default="PENDING"), 32)
        obj.is_deleted = bool(_pick(data, "is_deleted", default=False))
        obj.updated_at = incoming_ts
        return "APPLIED", "PurchaseBill upserted"

    if entity_type == "purchase_bill_item":
        obj = PurchaseBillItem.query.filter_by(uuid=rec_uuid).first()
        if obj is None:
            obj = PurchaseBillItem(uuid=rec_uuid, branch_id=branch.id)
            db.session.add(obj)
        obj.purchase_bill_uuid = _pick(data, "purchase_bill_uuid")
        obj.item_uuid = _pick(data, "item_uuid")
        obj.quantity = to_int(_pick(data, "quantity", default=1), 1)
        obj.purchase_price = to_float(_pick(data, "purchase_price", default=0))
        obj.gst = to_float(_pick(data, "gst", default=0))
        obj.line_total = to_float(_pick(data, "line_total", default=0))
        obj.is_deleted = bool(_pick(data, "is_deleted", default=False))
        obj.updated_at = incoming_ts
        return "APPLIED", "PurchaseBillItem upserted"

    if entity_type == "purchase_payment":
        obj = PurchasePayment.query.filter_by(uuid=rec_uuid).first()
        if obj is None:
            obj = PurchasePayment(uuid=rec_uuid, branch_id=branch.id)
            db.session.add(obj)
        obj.purchase_bill_uuid = _pick(data, "purchase_bill_uuid")
        obj.supplier_uuid = _pick(data, "supplier_uuid")
        obj.amount = to_float(_pick(data, "amount", default=0))
        obj.payment_mode = clean_str(_pick(data, "payment_mode", default="CASH"), 40)
        obj.payment_date = parse_dt(_pick(data, "payment_date"), default=utcnow())
        obj.reference_note = clean_str(_pick(data, "reference_note", default=""), 255)
        obj.is_deleted = bool(_pick(data, "is_deleted", default=False))
        obj.updated_at = incoming_ts
        return "APPLIED", "PurchasePayment upserted"

    if entity_type == "cash_register":
        reg_date = clean_str(_pick(data, "register_date", default=""), 32)
        obj = CashRegister.query.filter_by(uuid=rec_uuid).first() or (
            CashRegister.query.filter_by(branch_id=branch.id, register_date=reg_date).first() if reg_date else None
        )
        if obj and _is_stale(obj, incoming_ts):
            return "DUPLICATE", "Skipped stale cash_register"
        if obj is None:
            obj = CashRegister(uuid=rec_uuid, branch_id=branch.id, register_date=reg_date or rec_uuid[:10])
            db.session.add(obj)
        obj.opening_balance = to_float(_pick(data, "opening_balance", default=0))
        obj.closing_balance = to_float(_pick(data, "closing_balance", default=0))
        obj.cash_sales = to_float(_pick(data, "cash_sales", default=0))
        obj.cash_in = to_float(_pick(data, "cash_in", default=0))
        obj.cash_out = to_float(_pick(data, "cash_out", default=0))
        obj.status = clean_str(_pick(data, "status", default="OPEN"), 32)
        obj.opened_at = parse_dt(_pick(data, "opened_at"))
        obj.closed_at = parse_dt(_pick(data, "closed_at"))
        obj.is_deleted = bool(_pick(data, "is_deleted", default=False))
        obj.updated_at = incoming_ts
        return "APPLIED", "CashRegister upserted"

    if entity_type == "pos_transaction":
        obj = PosTransaction.query.filter_by(uuid=rec_uuid).first()
        if obj is None:
            obj = PosTransaction(uuid=rec_uuid, branch_id=branch.id)
            db.session.add(obj)
        obj.bill_uuid = _pick(data, "bill_uuid")
        obj.transaction_date = parse_dt(_pick(data, "transactionDate", "transaction_date"), default=utcnow())
        obj.amount = to_float(_pick(data, "amount", default=0))
        obj.payment_mode = clean_str(_pick(data, "paymentMode", "payment_mode", default=""), 120)
        obj.status = clean_str(_pick(data, "status", default="SUCCESS"), 32)
        obj.is_deleted = bool(_pick(data, "is_deleted", default=False))
        obj.updated_at = incoming_ts
        return "APPLIED", "PosTransaction upserted"

    if entity_type == "game_station":
        sname = clean_str(_pick(data, "station_name", default=""), 120)
        obj = GameStation.query.filter_by(uuid=rec_uuid).first() or (
            GameStation.query.filter_by(branch_id=branch.id, station_name=sname).first() if sname else None
        )
        if obj is None:
            obj = GameStation(uuid=rec_uuid, branch_id=branch.id, station_name=sname or rec_uuid[:16])
            db.session.add(obj)
        obj.station_type = clean_str(_pick(data, "station_type", default="CONSOLE"), 40)
        obj.hourly_rate = to_float(_pick(data, "hourly_rate", default=100))
        obj.status = clean_str(_pick(data, "status", default="AVAILABLE"), 32)
        obj.current_session_id = _pick(data, "current_session_id")
        obj.is_deleted = bool(_pick(data, "is_deleted", default=False))
        obj.updated_at = incoming_ts
        return "APPLIED", "GameStation upserted"

    if entity_type == "game_session":
        obj = GameSession.query.filter_by(uuid=rec_uuid).first()
        if obj is None:
            obj = GameSession(uuid=rec_uuid, branch_id=branch.id)
            db.session.add(obj)
        obj.station_uuid = _pick(data, "station_uuid")
        obj.customer_uuid = _pick(data, "customer_uuid")
        obj.customer_name = clean_str(_pick(data, "customer_name", default="Walk-In"), 150)
        obj.start_time = parse_dt(_pick(data, "start_time"), default=utcnow())
        obj.end_time = parse_dt(_pick(data, "end_time"))
        obj.duration_minutes = to_float(_pick(data, "duration_minutes", default=0))
        obj.rate_per_hour = to_float(_pick(data, "rate_per_hour", default=100))
        obj.total_amount = to_float(_pick(data, "total_amount", default=0))
        obj.paid_amount = to_float(_pick(data, "paid_amount", default=0))
        obj.payment_mode = clean_str(_pick(data, "payment_mode", default=""), 40)
        obj.status = clean_str(_pick(data, "status", default="ACTIVE"), 32)
        obj.user_uuid = _pick(data, "user_uuid")
        obj.is_deleted = bool(_pick(data, "is_deleted", default=False))
        obj.updated_at = incoming_ts
        return "APPLIED", "GameSession upserted"

    if entity_type == "audit_log":
        log_activity(
            action=clean_str(_pick(data, "action", default="LOCAL_AUDIT"), 32),
            entity_type=clean_str(_pick(data, "tableName", "table_name", default="local"), 64),
            entity_uuid=rec_uuid,
            old_values=_pick(data, "oldValue", "old_value"),
            new_values=_pick(data, "newValue", "new_value"),
            branch_id=branch.id,
            actor_label=f"branch:{branch.code}",
        )
        return "APPLIED", "Local audit entry mirrored"

    if entity_type == "bill_item":
        bill_uuid = _pick(data, "bill_uuid")
        bill = Bill.query.filter_by(uuid=bill_uuid).first() if bill_uuid else None
        if not bill:
            return "REJECTED", f"Parent bill {bill_uuid} missing"
        obj = BillItem.query.filter_by(uuid=rec_uuid).first()
        if obj is None:
            obj = BillItem(uuid=rec_uuid, branch_id=branch.id, bill_id=bill.id, bill_uuid=bill.uuid)
            db.session.add(obj)
        obj.item_uuid = _pick(data, "item_uuid")
        obj.item_code = clean_str(_pick(data, "itemCode", "item_code", default="ITEM"), 64)
        obj.item_name = clean_str(_pick(data, "itemName", "item_name", default="Item"), 180)
        obj.quantity = to_int(_pick(data, "quantity", default=1), 1)
        obj.unit_price = to_float(_pick(data, "unitPrice", "unit_price", default=0))
        obj.discount = to_float(_pick(data, "discount", default=0))
        obj.total_amount = to_float(_pick(data, "totalAmount", "total_amount", default=0))
        obj.is_deleted = bool(_pick(data, "is_deleted", default=False))
        obj.updated_at = incoming_ts
        return "APPLIED", "BillItem upserted"

    return "REJECTED", f"Unsupported entity_type '{entity_type}'"


def process_sync_push(branch: Branch, device: Device, events: List[dict]) -> dict:
    """Process a batch of sync events idempotently."""
    accepted_uuids: list[str] = []
    duplicates = 0
    applied = 0
    rejected: list[dict] = []

    for ev in events:
        event_uuid = clean_str(ev.get("event_uuid"), 64)
        entity_type = clean_str(ev.get("entity_type"), 64)
        record_uuid = clean_str(ev.get("record_uuid"), 64)
        operation = clean_str(ev.get("operation", "UPSERT"), 32).upper()
        data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        stock_delta = to_int(ev.get("stock_delta", data.get("stock_delta", 0)), 0)
        incoming_ts = parse_dt(ev.get("updated_at") or data.get("updated_at"), default=utcnow())

        if not event_uuid or not entity_type or not record_uuid:
            rejected.append({"event_uuid": event_uuid, "error": "Missing event_uuid, entity_type, or record_uuid"})
            continue

        # 1. Idempotency check: if event_uuid was already recorded, never duplicate!
        existing_log = SyncLog.query.filter_by(event_uuid=event_uuid).first()
        if existing_log and existing_log.status in ("APPLIED", "DUPLICATE"):
            duplicates += 1
            accepted_uuids.append(event_uuid)
            continue

        try:
            with db.session.begin_nested():
                if operation == "DELETE":
                    data["is_deleted"] = True

                if entity_type == "item_stock_delta" or operation == "STOCK_DELTA":
                    status_code, msg = _apply_stock_delta(
                        branch, device, event_uuid, record_uuid, stock_delta, data, incoming_ts
                    )
                elif entity_type == "item_master":
                    status_code, msg = _upsert_item(branch, device, record_uuid, data, incoming_ts)
                elif entity_type == "customer":
                    status_code, msg = _upsert_customer(branch, device, record_uuid, data, incoming_ts)
                elif entity_type == "bill":
                    status_code, msg = _upsert_bill(branch, device, record_uuid, data, incoming_ts)
                elif entity_type == "expense":
                    status_code, msg = _upsert_expense(branch, device, record_uuid, data, incoming_ts)
                elif entity_type == "user":
                    status_code, msg = _upsert_pos_user(branch, record_uuid, data, incoming_ts)
                elif entity_type == "supplier":
                    status_code, msg = _upsert_supplier(branch, record_uuid, data, incoming_ts)
                else:
                    status_code, msg = _upsert_other_entity(branch, entity_type, record_uuid, data, incoming_ts)

                if status_code == "REJECTED":
                    _record_sync_log(event_uuid, branch.id, device.id, entity_type, record_uuid, operation, "REJECTED", msg)
                    rejected.append({"event_uuid": event_uuid, "error": msg})
                else:
                    _record_sync_log(event_uuid, branch.id, device.id, entity_type, record_uuid, operation, status_code, msg)
                    accepted_uuids.append(event_uuid)
                    if status_code == "DUPLICATE":
                        duplicates += 1
                    else:
                        applied += 1
        except Exception as exc:
            logger.exception("Failed processing event %s (%s): %s", event_uuid, entity_type, exc)
            rejected.append({"event_uuid": event_uuid, "error": str(exc)})

    db.session.commit()

    if applied > 0:
        sse_broadcaster.publish("sync_push", {
            "branch_id": branch.id,
            "branch_code": branch.code,
            "applied": applied,
        })

    return {
        "status": "ok",
        "applied": applied,
        "duplicates": duplicates,
        "accepted_uuids": accepted_uuids,
        "rejected": rejected,
    }


def get_pull_changes(branch: Branch, since_str: str = "") -> dict:
    """Return master data updated since `since` for a branch."""
    since_dt = parse_dt(since_str)
    items_q = Item.query.filter_by(branch_id=branch.id)
    cust_q = Customer.query.filter_by(branch_id=branch.id)
    sup_q = Supplier.query.filter_by(branch_id=branch.id)

    if since_dt:
        items_q = items_q.filter(Item.updated_at > since_dt)
        cust_q = cust_q.filter(Customer.updated_at > since_dt)
        sup_q = sup_q.filter(Supplier.updated_at > since_dt)

    items = [i.to_dict() for i in items_q.order_by(Item.updated_at.asc()).limit(500).all()]
    customers = [c.to_dict() for c in cust_q.order_by(Customer.updated_at.asc()).limit(500).all()]
    suppliers = [
        {
            "uuid": s.uuid,
            "branch_id": s.branch_id,
            "supplier_code": s.supplier_code,
            "supplier_name": s.supplier_name,
            "phone": s.phone,
            "email": s.email,
            "state": s.state,
            "tax_regn": s.tax_regn,
            "gstin": s.gstin,
            "outstanding_balance": float(s.outstanding_balance or 0),
            "status": s.status,
            "updated_at": iso_dt(s.updated_at),
            "is_deleted": s.is_deleted,
        }
        for s in sup_q.order_by(Supplier.updated_at.asc()).limit(500).all()
    ]

    return {
        "status": "ok",
        "branch_code": branch.code,
        "server_time": iso_dt(utcnow()),
        "changes": {
            "items": items,
            "customers": customers,
            "suppliers": suppliers,
        },
    }
