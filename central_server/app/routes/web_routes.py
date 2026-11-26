# central_server/app/routes/web_routes.py
"""Web dashboard HTML entry route."""

from __future__ import annotations

from flask import Blueprint, render_template

web_bp = Blueprint("web", __name__)


@web_bp.get("/")
def dashboard_page():
    return render_template("index.html")
