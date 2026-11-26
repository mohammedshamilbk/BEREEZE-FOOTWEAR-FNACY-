"""
Offline sync API.
Branch POS systems POST their queued records here when back online.
Server processes them in order and returns results.
"""
import json
from datetime import datetime, timezone
from flask import Blueprint, request, jsonify

from app import db
from app.models import Branch, SyncQueue, Bill, BillItem, StockEntry, Customer

sync_bp = Blueprint("sync", __name__)


def _authenticate_branch():
    """Check X-API-Key header against branch api_key."""
    api_key = request.headers.get("X-API-Key")
    if not api_key:
        return None, jsonify({"error": "X-API-Key header missing"}), 401
    branch = Branch.query.filter_by(api_key=api_key, is_active=True).first()
    if not branch:
        return None, jsonify({"error": "Invalid API key"}), 403
    return branch, None, None


@sync_bp.post("/push")
def push():
    """POS system pushes a batch of offline-queued records."""
    branch, err_resp, status = _authenticate_branch()
    if err_resp:
        return err_resp, status

    payload = request.get_json() or {}
    records = payload.get("records", [])
    results = []

    for record in records:
        entity_type = record.get("entity_type")
        action      = record.get("action", "create")
        data        = record.get("data", {})
        local_id    = record.get("local_id")

        entry = SyncQueue(
            branch_id=branch.id,
            entity_type=entity_type,
            entity_id=local_id,
            action=action,
            payload=json.dumps(data),
            status="processing",
        )
        db.session.add(entry)
        db.session.flush()

        try:
            server_id = _process_record(entity_type, action, data, branch.id)
            entry.status       = "done"
            entry.processed_at = datetime.now(timezone.utc)
            results.append({"local_id": local_id, "server_id": server_id, "status": "ok"})
        except Exception as ex:
            entry.status    = "error"
            entry.error_msg = str(ex)
            results.append({"local_id": local_id, "status": "error", "error": str(ex)})

    db.session.commit()
    return jsonify({"processed": len(records), "results": results})


def _process_record(entity_type, action, data, branch_id):
    """Persist a single sync record and return the server-side ID."""
    if entity_type == "bill":
        return _sync_bill(data, branch_id)
    if entity_type == "stock":
        return _sync_stock(data, branch_id)
    if entity_type == "customer":
        return _sync_customer(data, branch_id)
    raise ValueError(f"Unknown entity_type: {entity_type}")


def _sync_bill(data, branch_id):
    # De-duplicate by local_id
    existing = Bill.query.filter_by(local_id=data.get("local_id"),
                                    branch_id=branch_id).first()
    if existing:
        return existing.id

    bill = Bill(
        bill_number=data.get("bill_number", f"SYNC-{branch_id[:6]}-{data.get('local_id', '')[:8]}"),
        branch_id=branch_id,
        customer_id=data.get("customer_id"),
        user_id=data.get("user_id"),
        subtotal=data.get("subtotal", 0),
        discount=data.get("discount", 0),
        tax=data.get("tax", 0),
        total=data.get("total", 0),
        payment_method=data.get("payment_method", "cash"),
        payment_status=data.get("payment_status", "paid"),
        amount_paid=data.get("amount_paid", 0),
        notes=data.get("notes"),
        local_id=data.get("local_id"),
        synced_at=datetime.now(timezone.utc),
    )
    db.session.add(bill)
    db.session.flush()
    for item in data.get("items", []):
        db.session.add(BillItem(
            bill_id=bill.id,
            product_id=item.get("product_id"),
            product_name=item.get("product_name"),
            sku=item.get("sku"),
            quantity=item.get("quantity", 1),
            unit_price=item.get("unit_price", 0),
            discount=item.get("discount", 0),
            total=item.get("total", 0),
        ))
    return bill.id


def _sync_stock(data, branch_id):
    entry = StockEntry(
        branch_id=branch_id,
        product_id=data.get("product_id"),
        product_name=data.get("product_name"),
        entry_type=data.get("entry_type", "in"),
        quantity=data.get("quantity", 0),
        reference=data.get("reference"),
        notes=data.get("notes"),
        user_id=data.get("user_id"),
    )
    db.session.add(entry)
    db.session.flush()
    return entry.id


def _sync_customer(data, branch_id):
    # Try to match by phone
    existing = None
    if data.get("phone"):
        existing = Customer.query.filter_by(phone=data["phone"], branch_id=branch_id).first()
    if existing:
        return existing.id
    customer = Customer(
        name=data.get("name", "Unknown"),
        phone=data.get("phone"),
        email=data.get("email"),
        address=data.get("address"),
        branch_id=branch_id,
    )
    db.session.add(customer)
    db.session.flush()
    return customer.id


@sync_bp.get("/status")
def sync_status():
    """POS polls this to confirm connectivity."""
    branch, err_resp, status = _authenticate_branch()
    if err_resp:
        return err_resp, status
    pending = SyncQueue.query.filter_by(branch_id=branch.id, status="pending").count()
    return jsonify({"online": True, "branch": branch.name, "pending_records": pending})
