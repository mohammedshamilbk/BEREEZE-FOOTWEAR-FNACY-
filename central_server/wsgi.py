# central_server/wsgi.py
"""Production Gunicorn WSGI entry point: gunicorn -w 4 -k gthread --threads 4 central_server.wsgi:app"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

SERVER_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = SERVER_ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(SERVER_ROOT / ".env")

from central_server.app import create_app

app = create_app(os.getenv("FLASK_ENV", "production"))
