# central_server/app/__init__.py
"""
Flask application factory for the Central Multi-Branch POS Server.
"""

from __future__ import annotations

import os
from typing import Optional

from flask import Flask, jsonify, redirect, request
from werkzeug.middleware.proxy_fix import ProxyFix

from ..config import CONFIG_MAP
from .extensions import bcrypt, db, migrate
from .models import Branch, Device, Role, User
from .routes import admin_bp, auth_bp, data_bp, export_bp, sync_bp, web_bp
from .security import generate_device_api_key, hash_password
from .validators import utcnow


def seed_initial_data(app: Flask) -> None:
    """Create default roles, initial branch, and initial admin user if DB is empty."""
    roles = {
        "ADMIN": "Full access across all branches, users, devices, and activity logs",
        "MANAGER": "Branch manager scoped to assigned branch",
        "STAFF": "Branch staff scoped to assigned branch",
        "CASHIER": "POS cashier scoped to assigned branch",
    }
    for rname, rdesc in roles.items():
        if not Role.query.filter_by(name=rname).first():
            db.session.add(Role(name=rname, description=rdesc))
    db.session.flush()

    default_code = app.config["INITIAL_BRANCH_CODE"]
    default_branch = Branch.query.filter_by(code=default_code).first()
    if not default_branch:
        default_branch = Branch(
            code=default_code,
            name=app.config["INITIAL_BRANCH_NAME"],
            is_active=True,
            created_by="seed",
            updated_at=utcnow(),
        )
        db.session.add(default_branch)
        db.session.flush()

    admin_role = Role.query.filter_by(name="ADMIN").first()
    admin_uname = app.config["INITIAL_ADMIN_USERNAME"]
    if admin_role and not User.query.filter_by(username=admin_uname).first():
        admin_user = User(
            username=admin_uname,
            password_hash=hash_password(app.config["INITIAL_ADMIN_PASSWORD"]),
            full_name="Central Administrator",
            email="admin@bereeze.com",
            role_id=admin_role.id,
            branch_id=None,
            is_active=True,
            created_by="seed",
            updated_at=utcnow(),
        )
        db.session.add(admin_user)

    db.session.commit()


def create_app(config_name: Optional[str] = None, auto_seed: bool = True) -> Flask:
    env_name = config_name or os.getenv("FLASK_ENV", "development")
    cfg_cls = CONFIG_MAP.get(env_name, CONFIG_MAP["development"])

    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config.from_object(cfg_cls)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

    db.init_app(app)
    bcrypt.init_app(app)
    migrate.init_app(app, db)

    # Register blueprints
    app.register_blueprint(web_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(sync_bp)
    app.register_blueprint(data_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(export_bp)

    @app.before_request
    def _enforce_https():
        # Allow local/PaaS container health probes on /api/health over plain HTTP
        if app.config.get("FORCE_HTTPS") and not request.is_secure and request.path != "/api/health":
            if request.path.startswith("/api/"):
                return jsonify({"error": "HTTPS is required."}), 400
            return redirect(request.url.replace("http://", "https://", 1), code=301)

    @app.after_request
    def _security_headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "SAMEORIGIN"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if app.config.get("FORCE_HTTPS"):
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return resp

    @app.errorhandler(404)
    def _not_found(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Endpoint not found."}), 404
        return "Not Found", 404

    @app.errorhandler(500)
    def _server_error(_err):
        return jsonify({"error": "Internal server error."}), 500

    with app.app_context():
        db.create_all()
        if auto_seed:
            seed_initial_data(app)

    return app
