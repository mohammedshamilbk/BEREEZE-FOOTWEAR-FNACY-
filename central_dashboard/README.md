# Bereeze Central Dashboard

> **Multi-branch, multi-system central management dashboard** built with Python Flask, WebSockets, and a modern single-page JavaScript frontend.

---

## Quick Start (Local Development)

```bash
cd central_dashboard

# 1. Create virtual environment
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate    # Linux/Mac

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy and edit environment file
copy .env.example .env
# Edit .env with your SECRET_KEY values

# 4. Seed the database with sample data
python seed.py

# 5. Run the development server
python wsgi.py
```

**Open:** http://localhost:5050  
**Login:** `admin` / `Admin@1234`

---

## Project Structure

```
central_dashboard/
├── app/
│   ├── __init__.py        # Flask factory
│   ├── config.py          # Dev / Prod / Test configs
│   ├── models.py          # All SQLAlchemy models
│   ├── utils.py           # Auth decorators, logging helpers
│   ├── views.py           # HTML page routes
│   └── api/
│       ├── auth.py        # Login, register, users
│       ├── branches.py    # Branch CRUD + API key management
│       ├── bills.py       # Invoice CRUD + real-time events
│       ├── sales.py       # Sales summary & today's snapshot
│       ├── stock.py       # Stock entries & level calculation
│       ├── customers.py   # Customer CRUD
│       ├── dashboard.py   # Overview + Excel/PDF export
│       ├── activity.py    # Audit log
│       └── sync.py        # Offline sync push endpoint
├── templates/
│   └── index.html         # Complete SPA dashboard UI
├── static/
│   └── js/
│       └── sync-client.js # Offline sync client (use in POS)
├── wsgi.py                # Entry point (dev + prod)
├── seed.py                # Database seeder
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── nginx.conf
└── .env.example
```
