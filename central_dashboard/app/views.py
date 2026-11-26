"""HTML page views (SPA shell)."""
from flask import Blueprint, render_template, redirect, url_for

views_bp = Blueprint("views", __name__)


@views_bp.get("/")
def index():
    return render_template("index.html")


@views_bp.get("/dashboard")
def dashboard():
    return render_template("index.html")


@views_bp.get("/login")
def login_page():
    return render_template("index.html")
