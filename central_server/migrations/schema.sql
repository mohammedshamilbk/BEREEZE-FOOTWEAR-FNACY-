-- central_server/migrations/schema.sql
-- Reference PostgreSQL DDL matching central_server/app/models.py
-- Note: SQLAlchemy + Flask-Migrate manage live migrations automatically.

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

CREATE TABLE IF NOT EXISTS roles (
    id SERIAL PRIMARY KEY,
    name VARCHAR(32) NOT NULL UNIQUE,
    description VARCHAR(255) DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS branches (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    code VARCHAR(32) NOT NULL UNIQUE,
    name VARCHAR(120) NOT NULL,
    address VARCHAR(255) DEFAULT '',
    phone VARCHAR(40) DEFAULT '',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    branch_id INTEGER,
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    username VARCHAR(64) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(120) NOT NULL,
    email VARCHAR(120) DEFAULT '',
    phone VARCHAR(40) DEFAULT '',
    role_id INTEGER NOT NULL REFERENCES roles(id),
    branch_id INTEGER REFERENCES branches(id),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS devices (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    device_name VARCHAR(120) NOT NULL,
    api_key_prefix VARCHAR(16) NOT NULL,
    api_key_hash VARCHAR(64) NOT NULL UNIQUE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    last_seen_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS sync_log (
    id SERIAL PRIMARY KEY,
    event_uuid VARCHAR(64) NOT NULL UNIQUE,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    device_id INTEGER REFERENCES devices(id),
    entity_type VARCHAR(64) NOT NULL,
    record_uuid VARCHAR(64) NOT NULL,
    operation VARCHAR(32) NOT NULL,
    status VARCHAR(32) NOT NULL,
    message VARCHAR(500) DEFAULT '',
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS activity_log (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    branch_id INTEGER REFERENCES branches(id),
    user_id INTEGER REFERENCES users(id),
    actor_label VARCHAR(120) DEFAULT 'system',
    action VARCHAR(32) NOT NULL,
    entity_type VARCHAR(64) NOT NULL,
    entity_uuid VARCHAR(64) NOT NULL,
    old_values TEXT,
    new_values TEXT,
    ip_address VARCHAR(64) DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pos_users (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    local_user_id INTEGER DEFAULT 0,
    username VARCHAR(80) NOT NULL,
    full_name VARCHAR(120) NOT NULL,
    role VARCHAR(32) NOT NULL DEFAULT 'CASHIER',
    email VARCHAR(120) DEFAULT '',
    phone VARCHAR(40) DEFAULT '',
    status VARCHAR(32) DEFAULT 'ACTIVE',
    daily_sales_target DOUBLE PRECISION DEFAULT 0,
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (branch_id, username)
);

CREATE TABLE IF NOT EXISTS customers (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    local_customer_id INTEGER DEFAULT 0,
    customer_code VARCHAR(64) NOT NULL,
    customer_name VARCHAR(150) NOT NULL,
    phone VARCHAR(40) DEFAULT '',
    email VARCHAR(120) DEFAULT '',
    address VARCHAR(255) DEFAULT '',
    city VARCHAR(80) DEFAULT '',
    state VARCHAR(80) DEFAULT '',
    pincode VARCHAR(20) DEFAULT '',
    credit_limit DOUBLE PRECISION NOT NULL DEFAULT 0,
    outstanding_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    customer_type VARCHAR(32) DEFAULT 'REGULAR',
    loyalty_points DOUBLE PRECISION NOT NULL DEFAULT 0,
    registration_date TIMESTAMPTZ,
    last_purchase_date TIMESTAMPTZ,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (branch_id, customer_code)
);

CREATE TABLE IF NOT EXISTS items (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    local_item_id INTEGER DEFAULT 0,
    item_code VARCHAR(64) NOT NULL,
    item_name VARCHAR(180) NOT NULL,
    category VARCHAR(80) NOT NULL DEFAULT 'General',
    manufacturer VARCHAR(100) DEFAULT '',
    purchase_price DOUBLE PRECISION NOT NULL DEFAULT 0,
    selling_price DOUBLE PRECISION NOT NULL DEFAULT 0,
    barcode VARCHAR(80),
    stock_quantity INTEGER NOT NULL DEFAULT 0,
    reorder_level INTEGER NOT NULL DEFAULT 10,
    size VARCHAR(32) DEFAULT '',
    color VARCHAR(40) DEFAULT '',
    material VARCHAR(60) DEFAULT '',
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (branch_id, item_code)
);

CREATE TABLE IF NOT EXISTS stock_movements (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    event_uuid VARCHAR(64) NOT NULL UNIQUE,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    item_uuid VARCHAR(36) NOT NULL,
    item_code VARCHAR(64) DEFAULT '',
    delta INTEGER NOT NULL,
    quantity_before INTEGER NOT NULL DEFAULT 0,
    quantity_after INTEGER NOT NULL DEFAULT 0,
    reason VARCHAR(80) DEFAULT 'SYNC_DELTA',
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS suppliers (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    local_supplier_id INTEGER DEFAULT 0,
    supplier_code VARCHAR(64) NOT NULL,
    supplier_name VARCHAR(150) NOT NULL,
    phone VARCHAR(40) DEFAULT '',
    email VARCHAR(120) DEFAULT '',
    state VARCHAR(80) DEFAULT '',
    tax_regn VARCHAR(64) DEFAULT '',
    gstin VARCHAR(64) DEFAULT '',
    outstanding_balance DOUBLE PRECISION NOT NULL DEFAULT 0,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (branch_id, supplier_code)
);

CREATE TABLE IF NOT EXISTS bills (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    local_bill_id INTEGER DEFAULT 0,
    bill_number VARCHAR(64) NOT NULL,
    bill_type VARCHAR(32) NOT NULL DEFAULT 'SALES',
    bill_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    customer_uuid VARCHAR(36),
    customer_name VARCHAR(150) DEFAULT 'Walk-In Customer',
    customer_phone VARCHAR(40) DEFAULT '',
    supplier_uuid VARCHAR(36),
    user_uuid VARCHAR(36),
    local_user_id INTEGER DEFAULT 0,
    subtotal DOUBLE PRECISION NOT NULL DEFAULT 0,
    total_discount DOUBLE PRECISION NOT NULL DEFAULT 0,
    total_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    paid_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    payment_mode VARCHAR(120) DEFAULT '',
    status VARCHAR(32) NOT NULL DEFAULT 'COMPLETED',
    remarks VARCHAR(500) DEFAULT '',
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (branch_id, bill_number)
);

CREATE TABLE IF NOT EXISTS bill_items (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    bill_id INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
    bill_uuid VARCHAR(36) NOT NULL,
    item_uuid VARCHAR(36),
    local_item_id INTEGER DEFAULT 0,
    item_code VARCHAR(64) NOT NULL,
    item_name VARCHAR(180) NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1,
    unit_price DOUBLE PRECISION NOT NULL DEFAULT 0,
    discount DOUBLE PRECISION NOT NULL DEFAULT 0,
    total_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS expenses (
    id SERIAL PRIMARY KEY,
    uuid VARCHAR(36) NOT NULL UNIQUE,
    branch_id INTEGER NOT NULL REFERENCES branches(id),
    local_expense_id INTEGER DEFAULT 0,
    expense_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    category VARCHAR(100) NOT NULL,
    description VARCHAR(255) DEFAULT '',
    amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    payment_mode VARCHAR(40) DEFAULT 'CASH',
    user_uuid VARCHAR(36),
    local_user_id INTEGER DEFAULT 0,
    created_by VARCHAR(100) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE
);

-- Additional mirrored tables: pos_transactions, cash_registers, purchase_bills,
-- purchase_bill_items, purchase_payments, game_stations, game_sessions
-- are auto-generated identically via central_server/app/models.py.
