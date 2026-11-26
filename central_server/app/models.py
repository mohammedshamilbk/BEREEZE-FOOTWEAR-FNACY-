# central_server/app/models.py
"""
Central PostgreSQL / SQLAlchemy ORM Models.

Includes:
  - Central governance tables: branches, roles, users, devices, sync_log, activity_log
  - Mirrored POS tables across all 15 existing SQLite entities plus stock_movements
  - Every entity includes uuid, branch_id, created_by, updated_at, and is_deleted (soft delete)
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from .extensions import db
from .validators import iso_dt, utcnow


def _gen_uuid() -> str:
    return str(uuid.uuid4())


class SyncAuditMixin:
    """Common multi-branch sync & soft-delete metadata on every synced record."""
    uuid = db.Column(db.String(36), unique=True, nullable=False, default=_gen_uuid, index=True)
    created_by = db.Column(db.String(100), nullable=True, default="system")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    is_deleted = db.Column(db.Boolean, nullable=False, default=False, index=True)


# ═══════════════════════════════════════════════════════════════
# CENTRAL GOVERNANCE: ROLES, BRANCHES, USERS, DEVICES, LOGS
# ═══════════════════════════════════════════════════════════════

class Role(db.Model):
    __tablename__ = "roles"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(32), unique=True, nullable=False)  # ADMIN | MANAGER | STAFF | CASHIER
    description = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "description": self.description}


class Branch(db.Model, SyncAuditMixin):
    __tablename__ = "branches"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(32), unique=True, nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    address = db.Column(db.String(255), default="")
    phone = db.Column(db.String(40), default="")
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    # Note: Branch itself is the root entity; branch_id mirrors id or self code
    branch_id = db.Column(db.Integer, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "uuid": self.uuid,
            "code": self.code,
            "name": self.name,
            "address": self.address,
            "phone": self.phone,
            "is_active": self.is_active,
            "updated_at": iso_dt(self.updated_at),
            "is_deleted": self.is_deleted,
        }


class User(db.Model, SyncAuditMixin):
    """Web dashboard / central user account (Admin or Branch Staff)."""
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), default="")
    phone = db.Column(db.String(40), default="")
    role_id = db.Column(db.Integer, db.ForeignKey("roles.id"), nullable=False)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=True, index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    role = db.relationship("Role", lazy="joined")
    branch = db.relationship("Branch", foreign_keys=[branch_id], lazy="joined")

    @property
    def role_name(self) -> str:
        return self.role.name if self.role else "STAFF"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "uuid": self.uuid,
            "username": self.username,
            "full_name": self.full_name,
            "email": self.email,
            "phone": self.phone,
            "role": self.role_name,
            "role_id": self.role_id,
            "branch_id": self.branch_id,
            "branch_code": self.branch.code if self.branch else None,
            "branch_name": self.branch.name if self.branch else "All Branches (HQ)",
            "is_active": self.is_active,
            "updated_at": iso_dt(self.updated_at),
            "is_deleted": self.is_deleted,
        }


class Device(db.Model, SyncAuditMixin):
    """Per-terminal sync API keys (revocable by admin)."""
    __tablename__ = "devices"

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    device_name = db.Column(db.String(120), nullable=False)
    api_key_prefix = db.Column(db.String(16), nullable=False)
    api_key_hash = db.Column(db.String(64), unique=True, nullable=False, index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    last_seen_at = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_at = db.Column(db.DateTime(timezone=True), nullable=True)

    branch = db.relationship("Branch", foreign_keys=[branch_id], lazy="joined")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "uuid": self.uuid,
            "branch_id": self.branch_id,
            "branch_code": self.branch.code if self.branch else None,
            "branch_name": self.branch.name if self.branch else None,
            "device_name": self.device_name,
            "api_key_prefix": self.api_key_prefix,
            "is_active": self.is_active,
            "last_seen_at": iso_dt(self.last_seen_at),
            "revoked_at": iso_dt(self.revoked_at),
            "created_at": iso_dt(self.created_at),
            "updated_at": iso_dt(self.updated_at),
        }


class SyncLog(db.Model):
    """Idempotency ledger & sync batch audit per event_uuid."""
    __tablename__ = "sync_log"

    id = db.Column(db.Integer, primary_key=True)
    event_uuid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id"), nullable=True)
    entity_type = db.Column(db.String(64), nullable=False, index=True)
    record_uuid = db.Column(db.String(64), nullable=False, index=True)
    operation = db.Column(db.String(32), nullable=False)
    status = db.Column(db.String(32), nullable=False)  # APPLIED | DUPLICATE | REJECTED
    message = db.Column(db.String(500), default="")
    received_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, index=True)


class ActivityLog(db.Model):
    """Comprehensive audit trail of every create/update/delete with old/new JSON values."""
    __tablename__ = "activity_log"

    id = db.Column(db.Integer, primary_key=True)
    uuid = db.Column(db.String(36), unique=True, nullable=False, default=_gen_uuid)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=True, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    actor_label = db.Column(db.String(120), default="system")
    action = db.Column(db.String(32), nullable=False, index=True)  # CREATE | UPDATE | DELETE | STOCK_DELTA | REVOKE | LOGIN
    entity_type = db.Column(db.String(64), nullable=False, index=True)
    entity_uuid = db.Column(db.String(64), nullable=False, index=True)
    old_values = db.Column(db.Text, nullable=True)
    new_values = db.Column(db.Text, nullable=True)
    ip_address = db.Column(db.String(64), default="")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, index=True)

    branch = db.relationship("Branch", foreign_keys=[branch_id], lazy="joined")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "uuid": self.uuid,
            "branch_id": self.branch_id,
            "branch_code": self.branch.code if self.branch else "HQ",
            "user_id": self.user_id,
            "actor_label": self.actor_label,
            "action": self.action,
            "entity_type": self.entity_type,
            "entity_uuid": self.entity_uuid,
            "old_values": self.old_values,
            "new_values": self.new_values,
            "ip_address": self.ip_address,
            "created_at": iso_dt(self.created_at),
        }


# ═══════════════════════════════════════════════════════════════
# MIRRORED POS TABLES (BRANCH-SCOPED + UUID + SOFT DELETE)
# ═══════════════════════════════════════════════════════════════

class PosUser(db.Model, SyncAuditMixin):
    """Mirrors local SQLite `user` table per branch without username collisions."""
    __tablename__ = "pos_users"
    __table_args__ = (
        db.UniqueConstraint("branch_id", "username", name="uq_pos_user_branch_username"),
    )

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    local_user_id = db.Column(db.Integer, default=0)
    username = db.Column(db.String(80), nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    role = db.Column(db.String(32), nullable=False, default="CASHIER")
    email = db.Column(db.String(120), default="")
    phone = db.Column(db.String(40), default="")
    status = db.Column(db.String(32), default="ACTIVE")
    daily_sales_target = db.Column(db.Float, default=0.0)


class Customer(db.Model, SyncAuditMixin):
    __tablename__ = "customers"
    __table_args__ = (
        db.UniqueConstraint("branch_id", "customer_code", name="uq_customer_branch_code"),
    )

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    local_customer_id = db.Column(db.Integer, default=0)
    customer_code = db.Column(db.String(64), nullable=False, index=True)
    customer_name = db.Column(db.String(150), nullable=False, index=True)
    phone = db.Column(db.String(40), default="", index=True)
    email = db.Column(db.String(120), default="")
    address = db.Column(db.String(255), default="")
    city = db.Column(db.String(80), default="")
    state = db.Column(db.String(80), default="")
    pincode = db.Column(db.String(20), default="")
    credit_limit = db.Column(db.Float, nullable=False, default=0.0)
    outstanding_amount = db.Column(db.Float, nullable=False, default=0.0)
    customer_type = db.Column(db.String(32), default="REGULAR")
    loyalty_points = db.Column(db.Float, nullable=False, default=0.0)
    registration_date = db.Column(db.DateTime(timezone=True), nullable=True)
    last_purchase_date = db.Column(db.DateTime(timezone=True), nullable=True)
    status = db.Column(db.String(32), nullable=False, default="ACTIVE")

    branch = db.relationship("Branch", foreign_keys=[branch_id], lazy="joined")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "uuid": self.uuid,
            "branch_id": self.branch_id,
            "branch_code": self.branch.code if self.branch else "",
            "branch_name": self.branch.name if self.branch else "",
            "customer_code": self.customer_code,
            "customer_name": self.customer_name,
            "phone": self.phone,
            "email": self.email,
            "address": self.address,
            "city": self.city,
            "state": self.state,
            "pincode": self.pincode,
            "credit_limit": float(self.credit_limit or 0),
            "outstanding_amount": float(self.outstanding_amount or 0),
            "customer_type": self.customer_type,
            "loyalty_points": float(self.loyalty_points or 0),
            "last_purchase_date": iso_dt(self.last_purchase_date),
            "status": self.status,
            "created_by": self.created_by,
            "updated_at": iso_dt(self.updated_at),
            "is_deleted": self.is_deleted,
        }


class Item(db.Model, SyncAuditMixin):
    __tablename__ = "items"
    __table_args__ = (
        db.UniqueConstraint("branch_id", "item_code", name="uq_item_branch_code"),
    )

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    local_item_id = db.Column(db.Integer, default=0)
    item_code = db.Column(db.String(64), nullable=False, index=True)
    item_name = db.Column(db.String(180), nullable=False, index=True)
    category = db.Column(db.String(80), nullable=False, default="General")
    manufacturer = db.Column(db.String(100), default="")
    purchase_price = db.Column(db.Float, nullable=False, default=0.0)
    selling_price = db.Column(db.Float, nullable=False, default=0.0)
    barcode = db.Column(db.String(80), nullable=True, index=True)
    stock_quantity = db.Column(db.Integer, nullable=False, default=0)
    reorder_level = db.Column(db.Integer, nullable=False, default=10)
    size = db.Column(db.String(32), default="")
    color = db.Column(db.String(40), default="")
    material = db.Column(db.String(60), default="")
    status = db.Column(db.String(32), nullable=False, default="ACTIVE")

    branch = db.relationship("Branch", foreign_keys=[branch_id], lazy="joined")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "uuid": self.uuid,
            "branch_id": self.branch_id,
            "branch_code": self.branch.code if self.branch else "",
            "branch_name": self.branch.name if self.branch else "",
            "item_code": self.item_code,
            "item_name": self.item_name,
            "category": self.category,
            "manufacturer": self.manufacturer,
            "purchase_price": float(self.purchase_price or 0),
            "selling_price": float(self.selling_price or 0),
            "barcode": self.barcode or "",
            "stock_quantity": int(self.stock_quantity or 0),
            "reorder_level": int(self.reorder_level or 10),
            "size": self.size,
            "color": self.color,
            "material": self.material,
            "status": self.status,
            "is_low_stock": int(self.stock_quantity or 0) <= int(self.reorder_level or 10),
            "created_by": self.created_by,
            "updated_at": iso_dt(self.updated_at),
            "is_deleted": self.is_deleted,
        }


class StockMovement(db.Model, SyncAuditMixin):
    __tablename__ = "stock_movements"

    id = db.Column(db.Integer, primary_key=True)
    event_uuid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    item_uuid = db.Column(db.String(36), nullable=False, index=True)
    item_code = db.Column(db.String(64), default="")
    delta = db.Column(db.Integer, nullable=False)
    quantity_before = db.Column(db.Integer, nullable=False, default=0)
    quantity_after = db.Column(db.Integer, nullable=False, default=0)
    reason = db.Column(db.String(80), default="SYNC_DELTA")


class Supplier(db.Model, SyncAuditMixin):
    __tablename__ = "suppliers"
    __table_args__ = (
        db.UniqueConstraint("branch_id", "supplier_code", name="uq_supplier_branch_code"),
    )

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    local_supplier_id = db.Column(db.Integer, default=0)
    supplier_code = db.Column(db.String(64), nullable=False)
    supplier_name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(40), default="")
    email = db.Column(db.String(120), default="")
    state = db.Column(db.String(80), default="")
    tax_regn = db.Column(db.String(64), default="")
    gstin = db.Column(db.String(64), default="")
    outstanding_balance = db.Column(db.Float, nullable=False, default=0.0)
    status = db.Column(db.String(32), nullable=False, default="ACTIVE")


class Bill(db.Model, SyncAuditMixin):
    __tablename__ = "bills"
    __table_args__ = (
        db.UniqueConstraint("branch_id", "bill_number", name="uq_bill_branch_number"),
    )

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    local_bill_id = db.Column(db.Integer, default=0)
    bill_number = db.Column(db.String(64), nullable=False, index=True)
    bill_type = db.Column(db.String(32), nullable=False, default="SALES")
    bill_date = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    customer_uuid = db.Column(db.String(36), nullable=True, index=True)
    customer_name = db.Column(db.String(150), default="Walk-In Customer")
    customer_phone = db.Column(db.String(40), default="")
    supplier_uuid = db.Column(db.String(36), nullable=True)
    user_uuid = db.Column(db.String(36), nullable=True, index=True)
    local_user_id = db.Column(db.Integer, default=0)
    subtotal = db.Column(db.Float, nullable=False, default=0.0)
    total_discount = db.Column(db.Float, nullable=False, default=0.0)
    total_amount = db.Column(db.Float, nullable=False, default=0.0)
    paid_amount = db.Column(db.Float, nullable=False, default=0.0)
    payment_mode = db.Column(db.String(120), default="")
    status = db.Column(db.String(32), nullable=False, default="COMPLETED", index=True)
    remarks = db.Column(db.String(500), default="")

    branch = db.relationship("Branch", foreign_keys=[branch_id], lazy="joined")
    items = db.relationship(
        "BillItem",
        back_populates="bill",
        cascade="all, delete-orphan",
        lazy="select",
    )

    def to_dict(self, include_items: bool = False) -> dict:
        data = {
            "id": self.id,
            "uuid": self.uuid,
            "branch_id": self.branch_id,
            "branch_code": self.branch.code if self.branch else "",
            "branch_name": self.branch.name if self.branch else "",
            "bill_number": self.bill_number,
            "bill_type": self.bill_type,
            "bill_date": iso_dt(self.bill_date),
            "customer_uuid": self.customer_uuid,
            "customer_name": self.customer_name or "Walk-In Customer",
            "customer_phone": self.customer_phone or "",
            "user_uuid": self.user_uuid,
            "local_user_id": self.local_user_id,
            "created_by": self.created_by,
            "subtotal": float(self.subtotal or 0),
            "total_discount": float(self.total_discount or 0),
            "total_amount": float(self.total_amount or 0),
            "paid_amount": float(self.paid_amount or 0),
            "payment_mode": self.payment_mode or "",
            "status": self.status,
            "remarks": self.remarks or "",
            "updated_at": iso_dt(self.updated_at),
            "is_deleted": self.is_deleted,
        }
        if include_items:
            data["items"] = [i.to_dict() for i in self.items if not i.is_deleted]
        return data


class BillItem(db.Model, SyncAuditMixin):
    __tablename__ = "bill_items"

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    bill_id = db.Column(db.Integer, db.ForeignKey("bills.id", ondelete="CASCADE"), nullable=False, index=True)
    bill_uuid = db.Column(db.String(36), nullable=False, index=True)
    item_uuid = db.Column(db.String(36), nullable=True, index=True)
    local_item_id = db.Column(db.Integer, default=0)
    item_code = db.Column(db.String(64), nullable=False)
    item_name = db.Column(db.String(180), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    unit_price = db.Column(db.Float, nullable=False, default=0.0)
    discount = db.Column(db.Float, nullable=False, default=0.0)
    total_amount = db.Column(db.Float, nullable=False, default=0.0)

    bill = db.relationship("Bill", back_populates="items")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "uuid": self.uuid,
            "branch_id": self.branch_id,
            "bill_uuid": self.bill_uuid,
            "item_uuid": self.item_uuid,
            "item_code": self.item_code,
            "item_name": self.item_name,
            "quantity": int(self.quantity or 0),
            "unit_price": float(self.unit_price or 0),
            "discount": float(self.discount or 0),
            "total_amount": float(self.total_amount or 0),
            "updated_at": iso_dt(self.updated_at),
            "is_deleted": self.is_deleted,
        }


class PosTransaction(db.Model, SyncAuditMixin):
    __tablename__ = "pos_transactions"

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    bill_uuid = db.Column(db.String(36), nullable=True, index=True)
    transaction_date = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    amount = db.Column(db.Float, nullable=False, default=0.0)
    payment_mode = db.Column(db.String(120), default="")
    status = db.Column(db.String(32), nullable=False, default="SUCCESS")


class CashRegister(db.Model, SyncAuditMixin):
    __tablename__ = "cash_registers"
    __table_args__ = (
        db.UniqueConstraint("branch_id", "register_date", name="uq_cash_register_branch_date"),
    )

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    register_date = db.Column(db.String(32), nullable=False)
    opening_balance = db.Column(db.Float, nullable=False, default=0.0)
    closing_balance = db.Column(db.Float, nullable=False, default=0.0)
    cash_sales = db.Column(db.Float, nullable=False, default=0.0)
    cash_in = db.Column(db.Float, nullable=False, default=0.0)
    cash_out = db.Column(db.Float, nullable=False, default=0.0)
    status = db.Column(db.String(32), nullable=False, default="OPEN")
    opened_by = db.Column(db.Integer, nullable=True)
    closed_by = db.Column(db.Integer, nullable=True)
    opened_at = db.Column(db.DateTime(timezone=True), nullable=True)
    closed_at = db.Column(db.DateTime(timezone=True), nullable=True)


class PurchaseBill(db.Model, SyncAuditMixin):
    __tablename__ = "purchase_bills"
    __table_args__ = (
        db.UniqueConstraint("branch_id", "bill_number", name="uq_purchase_bill_branch_number"),
    )

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    bill_number = db.Column(db.String(64), nullable=False)
    supplier_uuid = db.Column(db.String(36), nullable=True)
    purchase_date = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    total_amount = db.Column(db.Float, nullable=False, default=0.0)
    paid_amount = db.Column(db.Float, nullable=False, default=0.0)
    balance_due = db.Column(db.Float, nullable=False, default=0.0)
    status = db.Column(db.String(32), nullable=False, default="PENDING")


class PurchaseBillItem(db.Model, SyncAuditMixin):
    __tablename__ = "purchase_bill_items"

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    purchase_bill_uuid = db.Column(db.String(36), nullable=True)
    item_uuid = db.Column(db.String(36), nullable=True)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    purchase_price = db.Column(db.Float, nullable=False, default=0.0)
    gst = db.Column(db.Float, nullable=False, default=0.0)
    line_total = db.Column(db.Float, nullable=False, default=0.0)


class PurchasePayment(db.Model, SyncAuditMixin):
    __tablename__ = "purchase_payments"

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    purchase_bill_uuid = db.Column(db.String(36), nullable=True)
    supplier_uuid = db.Column(db.String(36), nullable=True)
    amount = db.Column(db.Float, nullable=False, default=0.0)
    payment_mode = db.Column(db.String(40), nullable=False, default="CASH")
    payment_date = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    reference_note = db.Column(db.String(255), default="")
    paid_by = db.Column(db.Integer, nullable=True)


class Expense(db.Model, SyncAuditMixin):
    __tablename__ = "expenses"

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    local_expense_id = db.Column(db.Integer, default=0)
    expense_date = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    category = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(255), default="")
    amount = db.Column(db.Float, nullable=False, default=0.0)
    payment_mode = db.Column(db.String(40), default="CASH")
    user_uuid = db.Column(db.String(36), nullable=True)
    local_user_id = db.Column(db.Integer, default=0)

    branch = db.relationship("Branch", foreign_keys=[branch_id], lazy="joined")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "uuid": self.uuid,
            "branch_id": self.branch_id,
            "branch_code": self.branch.code if self.branch else "",
            "expense_date": iso_dt(self.expense_date),
            "category": self.category,
            "description": self.description,
            "amount": float(self.amount or 0),
            "payment_mode": self.payment_mode,
            "created_by": self.created_by,
            "updated_at": iso_dt(self.updated_at),
            "is_deleted": self.is_deleted,
        }


class GameStation(db.Model, SyncAuditMixin):
    __tablename__ = "game_stations"
    __table_args__ = (
        db.UniqueConstraint("branch_id", "station_name", name="uq_station_branch_name"),
    )

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    station_name = db.Column(db.String(120), nullable=False)
    station_type = db.Column(db.String(40), default="CONSOLE")
    hourly_rate = db.Column(db.Float, nullable=False, default=100.0)
    status = db.Column(db.String(32), nullable=False, default="AVAILABLE")
    current_session_id = db.Column(db.Integer, nullable=True)


class GameSession(db.Model, SyncAuditMixin):
    __tablename__ = "game_sessions"

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(db.Integer, db.ForeignKey("branches.id"), nullable=False, index=True)
    station_uuid = db.Column(db.String(36), nullable=True)
    customer_uuid = db.Column(db.String(36), nullable=True)
    customer_name = db.Column(db.String(150), nullable=False, default="Walk-In")
    start_time = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    end_time = db.Column(db.DateTime(timezone=True), nullable=True)
    duration_minutes = db.Column(db.Float, default=0.0)
    rate_per_hour = db.Column(db.Float, nullable=False, default=100.0)
    total_amount = db.Column(db.Float, default=0.0)
    paid_amount = db.Column(db.Float, default=0.0)
    payment_mode = db.Column(db.String(40), default="")
    status = db.Column(db.String(32), nullable=False, default="ACTIVE")
    user_uuid = db.Column(db.String(36), nullable=True)
