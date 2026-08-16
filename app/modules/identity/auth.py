"""Fixed local identity helpers.

The product no longer exposes login, registration, JWT, or anonymous identity.
Every request runs as the same built-in user so session/file ownership remains
stable without requiring credentials.
"""

from __future__ import annotations

from fastapi import Request

FIXED_USER_ID = "10000"
FIXED_USERNAME = "李富贵"


def generate_token(user_id: str, username: str = "") -> str:
    """Compatibility shim for old imports; credentials are ignored."""
    return "fixed-user-token"


def verify_token(token: str) -> dict | None:
    """Compatibility shim for old imports; every token maps to the fixed user."""
    return {"sub": FIXED_USER_ID, "username": FIXED_USERNAME}


def get_current_user_id(request: Request) -> str:
    """Return the fixed user ID for all requests."""
    return FIXED_USER_ID


def get_current_username(request: Request | None = None) -> str:
    """Return the fixed display name for all requests."""
    return FIXED_USERNAME


def hash_password(password: str) -> str:
    """Compatibility shim retained for stale imports."""
    return ""


def verify_password(password: str, hashed: str) -> bool:
    """Compatibility shim retained for stale imports."""
    return False
