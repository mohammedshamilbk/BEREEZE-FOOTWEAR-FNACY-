"""
Database Models — Central Dashboard
====================================
Tables:
  Branch        – each shop / POS system
  User          – admin or branch staff
  Customer      – customer master
  Product       – product / SKU master
  StockEntry    – stock-in / adjustment entries
  Bill          – invoice header
  BillItem      – invoice line items
  Sale          – daily sales summary (also auto-computed)
  ActivityLog   – audit trail
  SyncQueue     – offline queue entries waiting to be pushed
"""
from datetime import datetime, timezone
import uuid

from app import db


def _utcnow():
    return datetime.now(timezone.utc)


def _uuid():
    return str(uuid.uuid4())


# ─────────────────────────────────────────────────────────────────────────────
# Branch
# ─────────────────────────────────────────────────────────────────────────────
class Branch(db.Model):
    __tablename__ = "branches"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    name        = db.Column(db.String(100), nullable=False)
    code        = db.Column(db.String(20), unique=True, nullable=False)
    address     = db.Column(db.Text)
    phone       = db.Column(db.String(20))
    is_active   = db.Column(db.Boolean, default=True)
    api_key     = db.Column(db.String(64), unique=True)   # used by POS to push data
    created_at  = db.Column(db.DateTime(timezone=True), default=_utcnow)
    updated_at  = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    # Relationships
    users       = db.relationship("User",        back_populates="branch", lazy="dynamic")
    bills       = db.relationship("Bill",        back_populates="branch", lazy="dynamic")
    stock_entries = db.relationship("StockEntry",back_populates="branch", lazy="dynamic")
    customers   = db.relationship("Customer",    back_populates="branch", lazy="dynamic")

    def to_dict(self):
        return {
            "id": self.id, "name": self.name, "code": self.code,
            "address": self.address, "phone": self.phone,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ─────────────────────────────────────────────────────────────────────────────
# User
# ─────────────────────────────────────────────────────────────────────────────
class User(db.Model):
    __tablename__ = "users"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    username    = db.Column(db.String(80), unique=True, nullable=False)
    email       = db.Column(db.String(120), unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role        = db.Column(db.String(20), default="staff")   # admin | staff | manager
    full_name   = db.Column(db.String(150))
    branch_id   = db.Column(db.String(36), db.ForeignKey("branches.id"), nullable=True)
    is_active   = db.Column(db.Boolean, default=True)
    last_login  = db.Column(db.DateTime(timezone=True))
    created_at  = db.Column(db.DateTime(timezone=True), default=_utcnow)
    updated_at  = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    branch      = db.relationship("Branch", back_populates="users")
    activity_logs = db.relationship("ActivityLog", back_populates="user", lazy="dynamic")

    def to_dict(self):
        return {
            "id": self.id, "username": self.username, "email": self.email,
            "role": self.role, "full_name": self.full_name,
            "branch_id": self.branch_id,
            "branch_name": self.branch.name if self.branch else None,
            "is_active": self.is_active,
            "last_login": self.last_login.isoformat() if self.last_login else None,
        }


# ─────────────────────────────────────────────────────────────────────────────
# Product
# ─────────────────────────────────────────────────────────────────────────────
class Product(db.Model):
    __tablename__ = "products"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    name        = db.Column(db.String(200), nullable=False)
    sku         = db.Column(db.String(50), unique=True)
    barcode     = db.Column(db.String(50), unique=True)
    category    = db.Column(db.String(100))
    unit        = db.Column(db.String(20), default="pcs")
    price       = db.Column(db.Numeric(10, 2), default=0)
    cost        = db.Column(db.Numeric(10, 2), default=0)
    is_active   = db.Column(db.Boolean, default=True)
    created_at  = db.Column(db.DateTime(timezone=True), default=_utcnow)

    stock_entries = db.relationship("StockEntry", back_populates="product", lazy="dynamic")
    bill_items  = db.relationship("BillItem",   back_populates="product", lazy="dynamic")

    def to_dict(self):
        return {
            "id": self.id, "name": self.name, "sku": self.sku,
            "barcode": self.barcode, "category": self.category,
            "unit": self.unit, "price": float(self.price),
            "cost": float(self.cost), "is_active": self.is_active,
        }


# ─────────────────────────────────────────────────────────────────────────────
# Customer
# ─────────────────────────────────────────────────────────────────────────────
class Customer(db.Model):
    __tablename__ = "customers"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    name        = db.Column(db.String(150), nullable=False)
    phone       = db.Column(db.String(20))
    email       = db.Column(db.String(120))
    address     = db.Column(db.Text)
    branch_id   = db.Column(db.String(36), db.ForeignKey("branches.id"))
    loyalty_points = db.Column(db.Integer, default=0)
    total_spent = db.Column(db.Numeric(12, 2), default=0)
    created_at  = db.Column(db.DateTime(timezone=True), default=_utcnow)
    updated_at  = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    branch      = db.relationship("Branch", back_populates="customers")
    bills       = db.relationship("Bill",   back_populates="customer", lazy="dynamic")

    def to_dict(self):
        return {
            "id": self.id, "name": self.name, "phone": self.phone,
            "email": self.email, "address": self.address,
            "branch_id": self.branch_id,
            "loyalty_points": self.loyalty_points,
            "total_spent": float(self.total_spent),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ─────────────────────────────────────────────────────────────────────────────
# Bill (Invoice)
# ─────────────────────────────────────────────────────────────────────────────
class Bill(db.Model):
    __tablename__ = "bills"

    id              = db.Column(db.String(36), primary_key=True, default=_uuid)
    bill_number     = db.Column(db.String(50), unique=True, nullable=False)
    branch_id       = db.Column(db.String(36), db.ForeignKey("branches.id"), nullable=False)
    customer_id     = db.Column(db.String(36), db.ForeignKey("customers.id"), nullable=True)
    user_id         = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False)
    subtotal        = db.Column(db.Numeric(12, 2), default=0)
    discount        = db.Column(db.Numeric(12, 2), default=0)
    tax             = db.Column(db.Numeric(12, 2), default=0)
    total           = db.Column(db.Numeric(12, 2), default=0)
    payment_method  = db.Column(db.String(30), default="cash")  # cash|card|upi|credit
    payment_status  = db.Column(db.String(20), default="paid")  # paid|partial|unpaid
    amount_paid     = db.Column(db.Numeric(12, 2), default=0)
    notes           = db.Column(db.Text)
    billed_at       = db.Column(db.DateTime(timezone=True), default=_utcnow)
    created_at      = db.Column(db.DateTime(timezone=True), default=_utcnow)
    updated_at      = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
    # Offline sync metadata
    local_id        = db.Column(db.String(36))   # ID from the POS device
    synced_at       = db.Column(db.DateTime(timezone=True))

    branch          = db.relationship("Branch",   back_populates="bills")
    customer        = db.relationship("Customer", back_populates="bills")
    user            = db.relationship("User")
    items           = db.relationship("BillItem", back_populates="bill",
                                      cascade="all, delete-orphan")

    def to_dict(self, include_items=False):
        d = {
            "id": self.id, "bill_number": self.bill_number,
            "branch_id": self.branch_id,
            "branch_name": self.branch.name if self.branch else None,
            "customer_id": self.customer_id,
            "customer_name": self.customer.name if self.customer else "Walk-in",
            "user_id": self.user_id,
            "subtotal": float(self.subtotal), "discount": float(self.discount),
            "tax": float(self.tax), "total": float(self.total),
            "payment_method": self.payment_method,
            "payment_status": self.payment_status,
            "amount_paid": float(self.amount_paid),
            "notes": self.notes,
            "billed_at": self.billed_at.isoformat() if self.billed_at else None,
        }
        if include_items:
            d["items"] = [i.to_dict() for i in self.items]
        return d


# ─────────────────────────────────────────────────────────────────────────────
# BillItem
# ─────────────────────────────────────────────────────────────────────────────
class BillItem(db.Model):
    __tablename__ = "bill_items"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    bill_id     = db.Column(db.String(36), db.ForeignKey("bills.id"), nullable=False)
    product_id  = db.Column(db.String(36), db.ForeignKey("products.id"))
    product_name = db.Column(db.String(200))   # snapshot
    sku         = db.Column(db.String(50))
    quantity    = db.Column(db.Numeric(10, 3), default=1)
    unit_price  = db.Column(db.Numeric(10, 2), default=0)
    discount    = db.Column(db.Numeric(10, 2), default=0)
    total       = db.Column(db.Numeric(12, 2), default=0)

    bill        = db.relationship("Bill",    back_populates="items")
    product     = db.relationship("Product", back_populates="bill_items")

    def to_dict(self):
        return {
            "id": self.id, "product_id": self.product_id,
            "product_name": self.product_name, "sku": self.sku,
            "quantity": float(self.quantity),
            "unit_price": float(self.unit_price),
            "discount": float(self.discount),
            "total": float(self.total),
        }


# ─────────────────────────────────────────────────────────────────────────────
# StockEntry
# ─────────────────────────────────────────────────────────────────────────────
class StockEntry(db.Model):
    __tablename__ = "stock_entries"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    branch_id   = db.Column(db.String(36), db.ForeignKey("branches.id"), nullable=False)
    product_id  = db.Column(db.String(36), db.ForeignKey("products.id"))
    product_name = db.Column(db.String(200))
    entry_type  = db.Column(db.String(20), default="in")  # in|out|adjustment|transfer
    quantity    = db.Column(db.Numeric(10, 3), nullable=False)
    reference   = db.Column(db.String(100))   # PO number, transfer ref, etc.
    notes       = db.Column(db.Text)
    user_id     = db.Column(db.String(36), db.ForeignKey("users.id"))
    entered_at  = db.Column(db.DateTime(timezone=True), default=_utcnow)
    created_at  = db.Column(db.DateTime(timezone=True), default=_utcnow)

    branch      = db.relationship("Branch",  back_populates="stock_entries")
    product     = db.relationship("Product", back_populates="stock_entries")
    user        = db.relationship("User")

    def to_dict(self):
        return {
            "id": self.id, "branch_id": self.branch_id,
            "branch_name": self.branch.name if self.branch else None,
            "product_id": self.product_id, "product_name": self.product_name,
            "entry_type": self.entry_type, "quantity": float(self.quantity),
            "reference": self.reference, "notes": self.notes,
            "entered_at": self.entered_at.isoformat() if self.entered_at else None,
        }


# ─────────────────────────────────────────────────────────────────────────────
# ActivityLog
# ─────────────────────────────────────────────────────────────────────────────
class ActivityLog(db.Model):
    __tablename__ = "activity_logs"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    user_id     = db.Column(db.String(36), db.ForeignKey("users.id"))
    branch_id   = db.Column(db.String(36))
    action      = db.Column(db.String(50))   # login|create_bill|update_stock|...
    entity_type = db.Column(db.String(50))   # bill|stock|customer|user|...
    entity_id   = db.Column(db.String(36))
    description = db.Column(db.Text)
    ip_address  = db.Column(db.String(45))
    created_at  = db.Column(db.DateTime(timezone=True), default=_utcnow)

    user        = db.relationship("User", back_populates="activity_logs")

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "username": self.user.username if self.user else "system",
            "branch_id": self.branch_id,
            "action": self.action, "entity_type": self.entity_type,
            "entity_id": self.entity_id, "description": self.description,
            "ip_address": self.ip_address,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ─────────────────────────────────────────────────────────────────────────────
# SyncQueue  (offline-first)
# ─────────────────────────────────────────────────────────────────────────────
class SyncQueue(db.Model):
    __tablename__ = "sync_queue"

    id          = db.Column(db.String(36), primary_key=True, default=_uuid)
    branch_id   = db.Column(db.String(36), db.ForeignKey("branches.id"))
    entity_type = db.Column(db.String(50))   # bill|stock|customer|...
    entity_id   = db.Column(db.String(36))
    action      = db.Column(db.String(20))   # create|update|delete
    payload     = db.Column(db.Text)         # JSON
    status      = db.Column(db.String(20), default="pending")  # pending|processing|done|error
    attempts    = db.Column(db.Integer, default=0)
    error_msg   = db.Column(db.Text)
    created_at  = db.Column(db.DateTime(timezone=True), default=_utcnow)
    processed_at = db.Column(db.DateTime(timezone=True))

    def to_dict(self):
        return {
            "id": self.id, "branch_id": self.branch_id,
            "entity_type": self.entity_type, "entity_id": self.entity_id,
            "action": self.action, "status": self.status,
            "attempts": self.attempts,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
