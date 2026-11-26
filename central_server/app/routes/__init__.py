# central_server/app/routes/__init__.py
"""Blueprint exports for the central Flask application."""

from .admin_routes import admin_bp
from .auth_routes import auth_bp
from .data_routes import data_bp
from .export_routes import export_bp
from .sync_routes import sync_bp
from .web_routes import web_bp

__all__ = [
    "web_bp",
    "auth_bp",
    "sync_bp",
    "data_bp",
    "admin_bp",
    "export_bp",
]
