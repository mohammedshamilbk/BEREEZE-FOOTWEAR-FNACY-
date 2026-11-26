# central_server/app/extensions.py
"""
Shared Flask extension instances.
Flask-Migrate is loaded when installed (required in production via requirements.txt)
with a safe fallback stub for zero-network unit test environments.
"""

from __future__ import annotations

from flask_bcrypt import Bcrypt
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()
bcrypt = Bcrypt()

try:
    from flask_migrate import Migrate
    migrate = Migrate()
except ImportError:
    class _MigrateStub:
        def init_app(self, app, db_instance):
            return None

    migrate = _MigrateStub()
