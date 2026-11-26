# Bereeze Footwear Fancy — Multi-Branch POS & Central Cloud Admin

An offline-first **Point of Sale (POS), Inventory, Billing & Multi-Branch Cloud Management System** built with **Python**, **Tkinter + SQLite** (at each shop/branch) and **Flask + SQLAlchemy + PostgreSQL + Chart.js** (central admin server).

![Python](https://img.shields.io/badge/Python-3.10%2B-blue?logo=python&logoColor=white)
![Desktop](https://img.shields.io/badge/Shop%20POS-Tkinter%20%2B%20SQLite-teal)
![Server](https://img.shields.io/badge/Central%20Server-Flask%20%2B%20PostgreSQL-0f766e)
![Tests](https://img.shields.io/badge/Tests-22%2F22%20Passing-brightgreen)
![Security](https://img.shields.io/badge/Security-bcrypt%20%7C%20CSRF%20%7C%20RBAC-purple)

---

## Table of Contents

- [Overview](#-overview)
- [Key Features](#-key-features)
- [Project Architecture](#-project-architecture)
- [Quick Start](#-quick-start)
- [Connecting a Branch POS to Central Server](#-connecting-a-branch-pos-to-central-server)
- [Central REST API Reference](#-central-rest-api-reference)
- [Security](#-security)
- [Running Automated Tests](#-running-automated-tests)
- [Production Deployment](#-production-deployment)

---

## Overview

**Bereeze Footwear Fancy** runs independently at each shop/branch on a local **SQLite** database (`pos_data.sqlite`) so billing, barcode printing, UPI QR generation, and stock management continue working seamlessly even when the internet goes down.

A lightweight, non-intrusive sync client (`pos_billing/sync_client/`) queues every local insert, update, soft delete, and stock delta inside an atomic SQLite outbox (`sync_outbox`) and pushes batches in the background with exponential backoff to one central **Flask + PostgreSQL** server (`central_server/`).

---

## Key Features

### Shop / Branch POS (`pos_billing/`)
- **Zero-Disruption Local Operation:** All existing billing workflows, receipt printing, dynamic UPI QR codes, thermal barcode labels, customer loyalty, supplier ledgers, expenses, and day-end cash closing run locally against SQLite.
- **Safe Schema Migration:** Automatically adds `uuid`, `updated_at`, `synced`, `branch_id`, and `is_deleted` columns via `PRAGMA table_info` + `ALTER TABLE` on startup without altering existing tables or data.
- **Offline-First Sync & Outbox:**
  - Captures writes inside the same SQLite transaction as the POS operation.
  - Sends stock changes as **deltas** (`item_stock_delta`) rather than overwriting totals.
  - Uses **Last-Write-Wins** (`updated_at`) for master data and pulls central updates (`GET /api/sync/pull`).
  - Performs an automatic one-time initial upload of pre-existing local records.
  - Retries failed syncs in the background with **exponential backoff**.
- **Live Status Pill:** Top-bar indicator (`Online`, `Offline`, `Syncing`, `Local Mode` + `Pending: N`) with click-to-configure branch credentials.

### Central Flask + PostgreSQL Web Server (`central_server/`)
- **Multi-Branch Admin Dashboard:** Mobile-responsive HTML/CSS/JS UI with **Chart.js** visualizations (daily sales trend, branch revenue comparison, payment mode breakdown), today's KPIs, totals per branch, top items, low stock alerts, and recent bills.
- **Near-Live Updates:** Server-Sent Events (`/api/stream`) with automatic 8-second polling fallback.
- **Search, Filter & Export:** Filter by branch, date range, and staff user; global search across bill numbers, customers, phones, and items; column sorting and pagination; one-click **Excel** (`openpyxl`) and **PDF** (`reportlab`) exports.
- **Role-Based Views:**
  - **Admin:** Sees all branches, manages branches, users, roles, per-device revocable API keys, and inspects old/new JSON diffs in the Activity Log.
  - **Branch / Staff (`MANAGER`, `STAFF`, `CASHIER`):** Strictly locked to their assigned branch on every endpoint.

---

## Project Architecture

```text
Bereezefootwearfancy/
├── pos_billing/                        # Branch POS application
│   ├── main.py                         # Entry point (FastAPI Web POS default; --desktop for Tkinter)
│   ├── database/
│   │   ├── connection.py               # SQLite / MySQL connection manager
│   │   ├── db_init.py                  # Schema initializer + safe sync migration hook
│   │   ├── dao.py                      # Parameterized DAOs + atomic outbox/delta hooks
│   │   └── models.py                   # Python dataclasses
│   ├── sync_client/                    # Offline-first branch sync engine (stdlib only)
│   │   ├── config.py                   # Loads config/sync_config.json & POS_* env vars
│   │   ├── migrations.py               # Safe ALTER TABLE + sync_outbox + sync_state
│   │   ├── outbox.py                   # Transactional outbox, initial upload, LWW pull
│   │   ├── dao_hooks.py                # Write/delete/stock-delta hooks for dao.py
│   │   ├── client.py                   # HTTP JSON client (X-API-Key auth)
│   │   ├── worker.py                   # Background daemon with exponential backoff
│   │   └── status_widget.py            # Tkinter header status badge & settings modal
│   ├── ui/                             # Tkinter desktop UI (with SyncStatusWidget)
│   ├── backend/                        # Local FastAPI Web POS backend
│   ├── web/                            # Local Web POS PWA assets
│   └── utils/                          # Backups, Excel exports, barcode/receipt printers, UPI QR
│
├── central_server/                     # Central Flask + PostgreSQL server & admin dashboard
│   ├── run.py                          # Local dev launcher (http://127.0.0.1:5000)
│   ├── wsgi.py                         # Production Gunicorn WSGI entry point
│   ├── config.py                       # Development / Production / Testing configs
│   ├── requirements.txt                # Central server Python dependencies
│   ├── .env.example                    # Environment variables template
│   ├── Dockerfile                      # Production Gunicorn container
│   ├── docker-compose.prod.yml         # PostgreSQL + Flask/Gunicorn + Nginx stack
│   ├── deploy/
│   │   ├── nginx.conf                  # HTTPS reverse proxy (Let's Encrypt SSL + SSE)
│   │   └── backup_postgres.sh          # Daily pg_dump backup script (30-day retention)
│   ├── migrations/
│   │   └── schema.sql                  # Reference PostgreSQL DDL
│   ├── app/
│   │   ├── __init__.py                 # Flask app factory, ProxyFix, HTTPS/security headers
│   │   ├── extensions.py               # SQLAlchemy, Flask-Migrate, Bcrypt
│   │   ├── models.py                   # Central & mirrored SQLAlchemy models
│   │   ├── security.py                 # bcrypt, JWT/session, CSRF, rate limiter, API key auth, RBAC
│   │   ├── validators.py               # Input sanitization & datetime helpers
│   │   ├── audit.py                    # ActivityLog writer & SSE broadcaster
│   │   ├── services/
│   │   │   ├── sync_service.py         # Idempotent push processor, LWW, stock deltas, pull
│   │   │   └── export_service.py       # openpyxl & reportlab export builders
│   │   ├── routes/                     # web, auth, sync, data, admin, export blueprints
│   │   ├── templates/index.html        # Responsive Admin & Staff Web Dashboard
│   │   └── static/                     # dashboard.css & dashboard.js
│   └── tests/
│       └── test_sync_and_server.py     # Offline->online, idempotency, LWW, RBAC, export tests
│
├── tests/                              # Existing POS unit tests (billing, DAO, API, backups)
├── run.py                              # Root launcher
└── README.md
```

---

## Quick Start

### 1. Run the Central Flask Server (HQ)

```bash
cd central_server
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python run.py
```

Open **http://127.0.0.1:5000** and sign in with the seeded admin credentials from `central_server/config.py` / `.env` (default dev username: `admin`, password: `Admin@2026!`; change immediately in production).

### 2. Run the Branch Shop POS

* **Desktop POS UI (Tkinter + Offline Sync Pill):**
  ```bash
  python run.py --desktop
  ```
  *(or `python -m pos_billing --desktop`)*
* **Local Web POS Mode (FastAPI):**
  ```bash
  python run.py
  ```

---

## Connecting a Branch POS to Central Server

1. Sign in to the Central Dashboard as **Admin** (`http://127.0.0.1:5000`).
2. Open **Branches & API Keys** → create a branch (or use `BR-001`) → generate a **Device API Key** and copy the one-time `brz_...` key.
3. In the Shop Desktop POS (`python run.py --desktop`), click the top-bar sync badge (`○ Local Mode | Pending: 0`).
4. Check **Enable background cloud sync**, enter your Central Server URL, Branch Code, and Device API Key, then click **Save & Sync Now** *(stored in `config/sync_config.json`, which is git-ignored)*.

---

## Central REST API Reference

| Method & Path | Auth | Description |
|---|---|---|
| `GET /api/health` | Public | Server health check & UTC server timestamp |
| `POST /api/auth/login` | Public (Rate-limited) | Authenticates with bcrypt; sets session cookie, returns JWT + CSRF token |
| `POST /api/auth/logout` | Session / JWT + CSRF | Ends session & records logout in `activity_log` |
| `GET /api/auth/me` | Session / JWT | Returns authenticated user profile & CSRF token |
| `POST /api/sync/push` | `X-API-Key` + `X-Branch-Code` | Idempotent batch upload (`event_uuid` deduplicated, stock deltas applied atomically) |
| `GET /api/sync/pull?since=` | `X-API-Key` | Pulls master-data updates (`items`, `customers`, `suppliers`) since timestamp |
| `GET /api/dashboard/summary` | Session / JWT | Branch KPIs, totals per branch, top items, low stock, chart series, recent bills |
| `GET /api/bills` / `GET /api/bills/<uuid>` | Session / JWT | Searchable, sortable, paginated bills & line items |
| `GET /api/sales`, `/api/stock`, `/api/customers`, `/api/expenses` | Session / JWT | Branch-scoped reporting & inventory queries (`PUT /api/stock/<uuid>` for Admin/Manager updates) |
| `GET /api/stream` | Session / JWT | Server-Sent Events stream for near-live dashboard updates |
| `GET /api/export/excel`, `/api/export/pdf` | Session / JWT | Filtered `.xlsx` (`openpyxl`) and `.pdf` (`reportlab`) report downloads |
| `GET/POST /api/branches`, `/api/users`, `/api/devices`, `/api/devices/<id>/revoke`, `/api/activity-logs` | Admin only (`403` otherwise) | Multi-branch governance, revocable API keys, audit log viewer |

---

## Security

- **Password Hashing:** `bcrypt` via `Flask-Bcrypt` (`central_server/app/security.py`).
- **Dual Auth + CSRF:** HTTP-only `SameSite=Lax` session cookies validated with `X-CSRF-Token` on state-changing requests, plus HS256 JWT support for API clients.
- **Rate-Limited Login:** Sliding-window limiter blocks repeated failed logins (`429 Too Many Requests` with `Retry-After`).
- **Branch Isolation & RBAC:** Non-admin staff accounts are restricted to their assigned `branch_id` at the query and route level (`403 Forbidden` on cross-branch or admin requests).
- **Revocable Per-Device API Keys:** Keys are stored as SHA-256 hashes (`devices.api_key_hash`) and can be revoked immediately by Admin.
- **Audit Trail & SQL Safety:** Parameterized SQLAlchemy queries everywhere; `activity_log` records user/branch/timestamp and old/new JSON snapshots for creates, updates, deletes, stock deltas, and key revocations.

---

## Running Automated Tests

Run both the existing POS unit tests and the new offline-to-online sync + central server integration tests:

```bash
# 1. Existing POS tests (19 tests)
python -m unittest discover -s tests -p "test_*.py" -v

# 2. Central Server + Offline-to-Online Sync tests (3 E2E test suites)
python -m unittest discover -s central_server/tests -p "test_*.py" -v
```

---

## Production Deployment

1. **Configure Environment:** Copy `central_server/.env.example` to `central_server/.env` and set strong random `SECRET_KEY`, `JWT_SECRET_KEY`, `DATABASE_URL` (PostgreSQL), `INITIAL_ADMIN_PASSWORD`, `SESSION_COOKIE_SECURE=true`, and `FORCE_HTTPS=true`.
2. **Nginx & Let's Encrypt SSL (VPS):** Set your domain in `central_server/deploy/nginx.conf`, obtain certificates via Certbot (`certbot certonly --standalone -d pos.yourdomain.com`), and start the stack:
   ```bash
   cd central_server
   docker compose -f docker-compose.prod.yml up -d --build
   ```
3. **Render / Railway:** Provision a managed PostgreSQL database, deploy `central_server/Dockerfile` (or Gunicorn command `gunicorn -w 4 -k gthread --threads 4 -b 0.0.0.0:$PORT central_server.wsgi:app`), and set the `.env` variables in the dashboard.
4. **PostgreSQL Backups:** Schedule `central_server/deploy/backup_postgres.sh` via cron (`0 2 * * *`) for automated daily compressed `pg_dump` backups with 30-day retention.

---

## License

All rights reserved © **Bereeze Footwear Fancy**.
