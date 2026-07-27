"""Registration, login, and anonymous data migration use cases."""

import uuid
from dataclasses import dataclass
from threading import Lock

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.infrastructure.postgres.database import session_scope
from app.modules.identity.auth import hash_password, verify_password


class IdentityServiceError(Exception):
    """Base error for identity use cases."""


class UsernameAlreadyExistsError(IdentityServiceError):
    pass


class InvalidCredentialsError(IdentityServiceError):
    pass


@dataclass(frozen=True, slots=True)
class UserIdentity:
    user_id: str
    username: str


class IdentityService:
    """Synchronous application database use cases; async APIs should call them in a thread pool."""

    def __init__(self):
        self._schema_ready = False
        self._schema_lock = Lock()

    def ensure_schema(self) -> None:
        """Idempotently create auth tables for legacy databases that lack the user table."""
        if self._schema_ready:
            return
        with self._schema_lock:
            if self._schema_ready:
                return
            with session_scope() as db:
                db.execute(text(
                    """CREATE TABLE IF NOT EXISTS agentx_user (
                       id              BIGSERIAL PRIMARY KEY,
                       user_id         VARCHAR(64)  NOT NULL,
                       username        VARCHAR(50)  NOT NULL,
                       password_hash   VARCHAR(128) NOT NULL,
                       created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
                    )"""
                ))
                db.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS "
                    "uk_user_user_id ON agentx_user(user_id)"
                ))
                db.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS "
                    "uk_user_username ON agentx_user(username)"
                ))
            self._schema_ready = True

    def register(self, username: str, password: str) -> UserIdentity:
        self.ensure_schema()
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        try:
            with session_scope() as db:
                existing = db.execute(
                    text("SELECT 1 FROM agentx_user WHERE username = :username"),
                    {"username": username},
                ).first()
                if existing:
                    raise UsernameAlreadyExistsError(username)
                db.execute(
                    text(
                        """INSERT INTO agentx_user
                           (user_id, username, password_hash)
                           VALUES (:user_id, :username, :password_hash)"""
                    ),
                    {
                        "user_id": user_id,
                        "username": username,
                        "password_hash": hash_password(password),
                    },
                )
        except IntegrityError as exc:
            raise UsernameAlreadyExistsError(username) from exc
        return UserIdentity(user_id=user_id, username=username)

    def login(self, username: str, password: str) -> UserIdentity:
        self.ensure_schema()
        with session_scope() as db:
            row = db.execute(
                text(
                    """SELECT user_id, username, password_hash
                       FROM agentx_user WHERE username = :username"""
                ),
                {"username": username},
            ).first()
        if not row or not verify_password(password, row.password_hash):
            raise InvalidCredentialsError(username)
        return UserIdentity(user_id=row.user_id, username=row.username)

    def sync_anonymous_data(self, anonymous_id: str, user_id: str) -> int:
        source_user_id = f"anon_{anonymous_id}"
        total = 0
        with session_scope() as db:
            for table in ("agentx_session", "agentx_file"):
                result = db.execute(
                    text(
                        f"UPDATE {table} SET user_id = :user_id "
                        "WHERE user_id = :anonymous_id RETURNING 1"
                    ),
                    {"user_id": user_id, "anonymous_id": source_user_id},
                )
                total += len(result.all())
        return total


identity_service = IdentityService()
