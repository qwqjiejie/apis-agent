"""Authentication with anonymous identity and JWT issuance/validation.

Design principles:
- Login is optional; anonymous users are identified by the X-Anonymous-Id header.
- The frontend generates the anonymous UUID, stores it in localStorage, and shares it across tabs.
- Registration/login issues a JWT, after which the frontend uses Authorization: Bearer <token>.
- Login automatically migrates anonymous sessions to the account.

Usage:
    from app.modules.identity.auth import get_current_user_id

    # Get the current user ID in a route (anonymous UUID or authenticated user ID).
    user_id = get_current_user_id(request)
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Request

from app.config.settings import get_settings

logger = logging.getLogger("apis")

# Minimal JWT implementation without an additional third-party dependency
_JWT_SECRET = get_settings().jwt_secret or os.environ.get("JWT_SECRET", "")
if not _JWT_SECRET:
    _JWT_SECRET = uuid.uuid4().hex
    logger.warning("JWT_SECRET 未配置，登录令牌将在服务重启后失效")
_JWT_EXPIRE_HOURS = 72


def _base64url_encode(data: bytes) -> str:
    import base64
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _base64url_decode(s: str) -> bytes:
    import base64
    padding = 4 - len(s) % 4
    if padding != 4:
        s += "=" * padding
    return base64.urlsafe_b64decode(s)


def generate_token(user_id: str, username: str = "") -> str:
    """Issue a JWT."""
    import json
    header = _base64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = _base64url_encode(json.dumps({
        "sub": user_id,
        "username": username,
        "iat": int(datetime.now(timezone.utc).timestamp()),
        "exp": int((datetime.now(timezone.utc) + timedelta(hours=_JWT_EXPIRE_HOURS)).timestamp()),
    }).encode())
    signature = _base64url_encode(
        hmac.new(
            _JWT_SECRET.encode(),
            f"{header}.{payload}".encode(),
            hashlib.sha256,
        ).digest()
    )
    return f"{header}.{payload}.{signature}"


def verify_token(token: str) -> dict | None:
    """Validate a JWT and return its payload or None."""
    try:
        import json
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header, payload, signature = parts
        expected_sig = _base64url_encode(
            hmac.new(
                _JWT_SECRET.encode(),
                f"{header}.{payload}".encode(),
                hashlib.sha256,
            ).digest()
        )
        if not hmac.compare_digest(signature, expected_sig):
            return None
        data = json.loads(_base64url_decode(payload))
        exp = data.get("exp", 0)
        if exp < datetime.now(timezone.utc).timestamp():
            return None
        return data
    except Exception:
        return None


def get_current_user_id(request: Request) -> str:
    """Extract the current user ID from the request.

    Priority:
    1. Authorization: Bearer <token> -> parse the JWT for user_id.
    2. X-Anonymous-Id: <uuid> -> anonymous user ID.
    3. No identity -> generate and return a temporary anonymous ID.
    """
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        payload = verify_token(token)
        if payload:
            return payload["sub"]

    anonymous_id = request.headers.get("X-Anonymous-Id", "")
    if anonymous_id:
        return f"anon_{anonymous_id}"

    # Generate a temporary anonymous ID when no identity is provided.
    return f"anon_{uuid.uuid4().hex}"


def hash_password(password: str) -> str:
    """Hash a password with SHA-256; production environments should use Argon2id."""
    salt = _JWT_SECRET[:16]
    return hashlib.sha256(f"{salt}:{password}".encode()).hexdigest()


def verify_password(password: str, hashed: str) -> bool:
    return hash_password(password) == hashed
