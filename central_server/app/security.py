# central_server/app/security.py
"""
Security layer:
  - bcrypt password hashing & verification
  - HS256 JWT + HTTP-only session authentication
  - CSRF token issuance & validation for cookie-authenticated mutations
  - Sliding-window rate limiter on login
  - Per-device API key generation, SHA-256 hashing & revocation checks
  - Role-Based Access Control (RBAC) & branch-scoping guards
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from functools import wraps
from typing import Callable, Iterable, Optional, Tuple

from flask import current_app, g, jsonify, request, session

from .extensions import bcrypt, db
from .models import Branch, Device, User
from .validators import utcnow

try:
    import jwt as pyjwt  # type: ignore
except ImportError:
    pyjwt = None


# ─── Password Hashing (bcrypt) ─────────────────────────────────────────────

def hash_password(plain_password: str) -> str:
    return bcrypt.generate_password_hash(plain_password).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    if not plain_password or not password_hash:
        return False
    try:
        return bool(bcrypt.check_password_hash(password_hash, plain_password))
    except Exception:
        return False


# ─── Per-Device API Keys ───────────────────────────────────────────────────

def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_device_api_key() -> Tuple[str, str, str]:
    """Return (raw_api_key, prefix_for_display, sha256_hash)."""
    raw = f"brz_{secrets.token_urlsafe(32)}"
    return raw, raw[:12], hash_api_key(raw)


# ─── JWT Helpers (PyJWT or RFC 7519 stdlib fallback) ───────────────────────

def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("utf-8").rstrip("=")


def _b64url_decode(val: str) -> bytes:
    pad = "=" * (-len(val) % 4)
    return base64.urlsafe_b64decode(val + pad)


def create_jwt_token(user: User) -> str:
    secret = current_app.config["JWT_SECRET_KEY"]
    exp = int(time.time()) + int(current_app.config["JWT_EXPIRES_HOURS"]) * 3600
    payload = {
        "sub": str(user.id),
        "uuid": user.uuid,
        "username": user.username,
        "role": user.role_name,
        "branch_id": user.branch_id,
        "exp": exp,
        "iat": int(time.time()),
    }
    if pyjwt is not None:
        return pyjwt.encode(payload, secret, algorithm="HS256")
    header_b64 = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def decode_jwt_token(token: str) -> dict:
    secret = current_app.config["JWT_SECRET_KEY"]
    if pyjwt is not None:
        return pyjwt.decode(token, secret, algorithms=["HS256"])
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Malformed JWT")
    h_b64, p_b64, s_b64 = parts
    signing_input = f"{h_b64}.{p_b64}".encode("utf-8")
    expected_sig = _b64url_encode(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
    if not hmac.compare_digest(s_b64, expected_sig):
        raise ValueError("Invalid JWT signature")
    payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
    if payload.get("exp", 0) < time.time():
        raise ValueError("JWT expired")
    return payload


# ─── CSRF Protection for Cookie-Authenticated Requests ─────────────────────

def get_or_create_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def verify_csrf_token() -> bool:
    expected = session.get("_csrf_token")
    provided = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    if not expected or not provided:
        return False
    return hmac.compare_digest(str(expected), str(provided))


# ─── Sliding-Window Login Rate Limiter ─────────────────────────────────────

class LoginRateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}

    def _prune(self, key: str, now: float, window: int) -> list[float]:
        entries = [t for t in self._failures.get(key, []) if now - t < window]
        if entries:
            self._failures[key] = entries
        else:
            self._failures.pop(key, None)
        return entries

    def is_limited(self, ip: str, username: str, max_attempts: int, window: int) -> Tuple[bool, int]:
        key = f"{ip}:{username.lower()}"
        now = time.monotonic()
        with self._lock:
            entries = self._prune(key, now, window)
            if len(entries) >= max_attempts:
                retry_after = max(1, int(window - (now - entries[0])))
                return True, retry_after
            return False, 0

    def record_failure(self, ip: str, username: str, window: int) -> None:
        key = f"{ip}:{username.lower()}"
        now = time.monotonic()
        with self._lock:
            entries = self._prune(key, now, window)
            entries.append(now)
            self._failures[key] = entries

    def reset(self, ip: str, username: str) -> None:
        key = f"{ip}:{username.lower()}"
        with self._lock:
            self._failures.pop(key, None)


login_rate_limiter = LoginRateLimiter()


# ─── Auth & RBAC Decorators ────────────────────────────────────────────────

def _load_authenticated_user() -> Tuple[Optional[User], str]:
    """
    Authenticate via Authorization: Bearer <jwt> OR signed Flask session cookie.
    Returns (user, auth_mode) where auth_mode is 'jwt', 'session', or ''.
    """
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        try:
            payload = decode_jwt_token(token)
            user_id = int(payload["sub"])
            user = db.session.get(User, user_id)
            if user and user.is_active and not user.is_deleted:
                return user, "jwt"
        except Exception:
            return None, ""
        return None, ""

    sess_uid = session.get("user_id")
    if sess_uid:
        user = db.session.get(User, int(sess_uid))
        if user and user.is_active and not user.is_deleted:
            return user, "session"
    return None, ""


def require_auth(roles: Optional[Iterable[str]] = None) -> Callable:
    """Enforce authentication, CSRF (for session cookies), and optional RBAC roles."""
    allowed = {r.upper() for r in roles} if roles else None

    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user, auth_mode = _load_authenticated_user()
            if not user:
                return jsonify({"error": "Authentication required."}), 401

            # Enforce CSRF token on state-changing browser cookie sessions
            if auth_mode == "session" and request.method in ("POST", "PUT", "PATCH", "DELETE"):
                if not verify_csrf_token():
                    return jsonify({"error": "CSRF token missing or invalid."}), 403

            if allowed is not None and user.role_name.upper() not in allowed:
                return jsonify({"error": "Forbidden: insufficient role permissions."}), 403

            g.current_user = user
            g.auth_mode = auth_mode
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def require_device_auth(fn: Callable) -> Callable:
    """Authenticate branch POS terminal via X-API-Key (revocable per device)."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        raw_key = request.headers.get("X-API-Key", "").strip()
        if not raw_key:
            return jsonify({"error": "Missing X-API-Key header."}), 401

        key_hash = hash_api_key(raw_key)
        device = Device.query.filter_by(api_key_hash=key_hash, is_deleted=False).first()
        if not device or not device.is_active or device.revoked_at is not None:
            return jsonify({"error": "Invalid or revoked device API key."}), 401

        branch = db.session.get(Branch, device.branch_id)
        if not branch or not branch.is_active or branch.is_deleted:
            return jsonify({"error": "Branch is inactive or unavailable."}), 403

        hdr_branch = request.headers.get("X-Branch-Code", "").strip()
        if hdr_branch and hdr_branch != branch.code:
            return jsonify({"error": "X-Branch-Code does not match device assignment."}), 403

        device.last_seen_at = utcnow()
        db.session.commit()

        g.current_device = device
        g.current_branch = branch
        return fn(*args, **kwargs)

    return wrapper


def resolve_branch_scope(user: User, requested_branch_id: Optional[int]) -> Tuple[Optional[int], Optional[tuple]]:
    """
    Enforce branch isolation:
      - ADMIN sees all branches (None) or any requested branch_id.
      - Branch staff (MANAGER / STAFF / CASHIER) ONLY see their own branch_id;
        requesting another branch returns 403.
    """
    if user.role_name.upper() in ("ADMIN", "SUPER_ADMIN"):
        return requested_branch_id, None

    if user.branch_id is None:
        return None, (jsonify({"error": "Staff user has no branch assigned."}), 403)

    if requested_branch_id is not None and int(requested_branch_id) != int(user.branch_id):
        return None, (jsonify({"error": "Forbidden: cannot access another branch's data."}), 403)

    return int(user.branch_id), None
