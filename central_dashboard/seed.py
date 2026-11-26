"""
Database schema migration (run once to seed reference data).
Usage: python seed.py
"""
import os
os.environ.setdefault("FLASK_ENV", "development")

from app import create_app, db
from app.models import Branch, User, Product
from werkzeug.security import generate_password_hash
import secrets

app = create_app()

with app.app_context():
    db.create_all()

    # ── Admin ──────────────────────────────────────────────────────────────
    if not User.query.filter_by(username="admin").first():
        admin = User(
            username="admin",
            email="admin@bereeze.com",
            full_name="Administrator",
            role="admin",
            password_hash=generate_password_hash("Admin@1234"),
        )
        db.session.add(admin)
        db.session.commit()
        print("✅ Admin user created  |  admin / Admin@1234")

    # ── Sample Branches ────────────────────────────────────────────────────
    sample_branches = [
        {"name": "Bereeze Main Store",   "code": "MAIN", "phone": "+91-9000000001"},
        {"name": "Bereeze Branch - MG Road", "code": "MGR",  "phone": "+91-9000000002"},
        {"name": "Bereeze Branch - HSR", "code": "HSR",  "phone": "+91-9000000003"},
    ]
    for bd in sample_branches:
        if not Branch.query.filter_by(code=bd["code"]).first():
            b = Branch(**bd, api_key=secrets.token_hex(32))
            db.session.add(b)
            print(f"✅ Branch created: {bd['name']}  |  API key: {b.api_key}")

    db.session.commit()

    # ── Sample Staff User ──────────────────────────────────────────────────
    main_branch = Branch.query.filter_by(code="MAIN").first()
    if main_branch and not User.query.filter_by(username="staff1").first():
        staff = User(
            username="staff1",
            full_name="Main Store Staff",
            role="staff",
            branch_id=main_branch.id,
            password_hash=generate_password_hash("Staff@1234"),
        )
        db.session.add(staff)
        db.session.commit()
        print("✅ Staff user created  |  staff1 / Staff@1234")

    # ── Sample Products ────────────────────────────────────────────────────
    sample_products = [
        {"name": "Classic Sandal - Black",     "sku": "CLS-BLK-001", "category": "Sandals",   "price": 1299, "cost": 600},
        {"name": "Sports Shoe - White",        "sku": "SPT-WHT-001", "category": "Sports",    "price": 2499, "cost": 1100},
        {"name": "Formal Oxford - Brown",      "sku": "FRM-BRN-001", "category": "Formals",   "price": 3499, "cost": 1600},
        {"name": "Ladies Heel - Red",          "sku": "LDY-RED-001", "category": "Ladies",    "price": 1899, "cost": 850},
        {"name": "Kid Sneaker - Blue",         "sku": "KID-BLU-001", "category": "Kids",      "price": 999,  "cost": 420},
    ]
    for pd in sample_products:
        if not Product.query.filter_by(sku=pd["sku"]).first():
            p = Product(**pd)
            db.session.add(p)
    db.session.commit()
    print(f"✅ {len(sample_products)} sample products seeded")

    print("\n🎉 Database seed complete!")
    print("   Start the server:  python wsgi.py")
    print("   Dashboard URL:     http://localhost:5050")
