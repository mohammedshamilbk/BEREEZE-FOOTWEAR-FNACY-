# central_server/app/validators.py
"""
Input validation and datetime/type sanitization helpers for API endpoints.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional, Tuple

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
CODE_RE = re.compile(r"^[A-Za-z0-9_\-\.]{2,64}$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_dt(value: Any, default: Optional[datetime] = None) -> Optional[datetime]:
    """Parse ISO-8601 or SQLite datetime strings into timezone-aware UTC datetime."""
    if value is None or value == "":
        return default
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    raw = str(value).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value).strip()[:26], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return default


def iso_dt(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def clean_str(val: Any, max_len: int = 255, default: str = "") -> str:
    if val is None:
        return default
    s = str(val).strip()
    return s[:max_len]


def to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def to_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def validate_required_fields(data: dict, required: list[str]) -> Optional[str]:
    if not isinstance(data, dict):
        return "Request body must be a JSON object."
    missing = [f for f in required if data.get(f) is None or str(data.get(f)).strip() == ""]
    if missing:
        return f"Missing required field(s): {', '.join(missing)}"
    return None


def validate_code(value: str, label: str = "code") -> Tuple[bool, str]:
    s = clean_str(value, 64)
    if not CODE_RE.match(s):
        return False, f"Invalid {label}: use 2-64 alphanumeric, '-', '_' or '.' characters."
    return True, s
