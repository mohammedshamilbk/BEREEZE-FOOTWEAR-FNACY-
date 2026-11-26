"""
Central Dashboard - Flask Application Factory
"""
import logging
import os
from datetime import timedelta

from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_jwt_extended import JWTManager
from flask_socketio import SocketIO
from flask_migrate import Migrate
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

db = SQLAlchemy()
jwt = JWTManager()
socketio = SocketIO()
migrate = Migrate()
limiter = Limiter(key_func=get_remote_address)


def create_app(config_name: str = None) -> Flask:
    app = Flask(
        __name__,
        template_folder="../templates",
        static_folder="../static",
    )

    # ── Config ────────────────────────────────────────────────────────────────
    from app.config import config_map
    cfg_name = config_name or os.getenv("FLASK_ENV", "development")
    app.config.from_object(config_map[cfg_name])

    # ── Extensions ────────────────────────────────────────────────────────────
    db.init_app(app)
    jwt.init_app(app)
    socketio.init_app(app, cors_allowed_origins="*", async_mode="threading")
    migrate.init_app(app, db)
    CORS(app, supports_credentials=True)
    limiter.init_app(app)

    # ── Blueprints ────────────────────────────────────────────────────────────
    from app.api.auth import auth_bp
    from app.api.branches import branches_bp
    from app.api.bills import bills_bp
    from app.api.sales import sales_bp
    from app.api.stock import stock_bp
    from app.api.customers import customers_bp
    from app.api.dashboard import dashboard_bp
    from app.api.activity import activity_bp
    from app.api.sync import sync_bp
    from app.views import views_bp

    app.register_blueprint(auth_bp,      url_prefix="/api/auth")
    app.register_blueprint(branches_bp,  url_prefix="/api/branches")
    app.register_blueprint(bills_bp,     url_prefix="/api/bills")
    app.register_blueprint(sales_bp,     url_prefix="/api/sales")
    app.register_blueprint(stock_bp,     url_prefix="/api/stock")
    app.register_blueprint(customers_bp, url_prefix="/api/customers")
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    app.register_blueprint(activity_bp,  url_prefix="/api/activity")
    app.register_blueprint(sync_bp,      url_prefix="/api/sync")
    app.register_blueprint(views_bp,     url_prefix="")

    # ── Logging ───────────────────────────────────────────────────────────────
    logging.basicConfig(level=logging.INFO)

    return app
