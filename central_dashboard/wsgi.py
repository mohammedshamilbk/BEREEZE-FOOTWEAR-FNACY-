"""
Central Dashboard — application entry point.
Run with:
    python wsgi.py                     (dev)
    gunicorn wsgi:app --worker-class eventlet -w 1 (prod)
"""
import os
from app import create_app, socketio, db

app = create_app(os.getenv("FLASK_ENV", "development"))

# ── Database initialisation ───────────────────────────────────────────────────
with app.app_context():
    db.create_all()

    # Seed default admin if no users exist
    from app.models import User
    from werkzeug.security import generate_password_hash

    if not User.query.first():
        admin = User(
            username="admin",
            email="admin@bereeze.com",
            full_name="Administrator",
            role="admin",
            password_hash=generate_password_hash("Admin@1234"),
        )
        db.session.add(admin)
        db.session.commit()
        print("✅ Default admin created  ⟶  username: admin  password: Admin@1234")
        print("   ⚠  Change the password immediately after first login!")

if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5050, debug=True)
