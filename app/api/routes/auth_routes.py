"""Authentication routes for registration, login, and anonymous session migration.

Design:
- Register: username + password -> create a user and return a JWT.
- Log in: username + password -> validate and return a JWT, then sync anonymous sessions.
- Sync: after login, the frontend calls /sync to migrate anonymous sessions to the account.
"""

import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.modules.identity.auth import (
    generate_token,
    get_current_user_id,
)
from app.modules.identity.service import (
    InvalidCredentialsError,
    UsernameAlreadyExistsError,
    identity_service,
)
from app.common.response import error, ok

logger = logging.getLogger("apis")
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=50)
    password: str = Field(..., min_length=4, max_length=100)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class SyncRequest(BaseModel):
    anonymousId: str = Field(..., min_length=1, description="匿名用户ID（X-Anonymous-Id 的值）")


@router.post("/register")
async def register(req: RegisterRequest):
    """Register a new user."""
    try:
        identity = await run_in_threadpool(
            identity_service.register,
            req.username,
            req.password,
        )
    except UsernameAlreadyExistsError:
        return error(400, "用户名已被注册")
    except Exception:
        logger.exception("注册失败")
        return error(503, "数据库不可用")

    token = generate_token(identity.user_id, identity.username)
    return ok({
        "token": token,
        "userId": identity.user_id,
        "username": identity.username,
    })


@router.post("/login")
async def login(req: LoginRequest):
    """Log in and return a JWT."""
    try:
        identity = await run_in_threadpool(
            identity_service.login,
            req.username,
            req.password,
        )
    except InvalidCredentialsError:
        return error(401, "用户名或密码错误")
    except Exception:
        logger.exception("登录失败")
        return error(503, "数据库不可用")

    token = generate_token(identity.user_id, identity.username)
    return ok({
        "token": token,
        "userId": identity.user_id,
        "username": identity.username,
        "message": "登录成功。请调用 /auth/sync 将匿名会话迁移到账号",
    })


@router.post("/sync")
async def sync_anonymous_sessions(req: SyncRequest, request: Request):
    """Migrate an anonymous user's sessions to the authenticated account.

    The frontend calls this endpoint after login:
    - Pass the anonymous ID.
    - The backend migrates all sessions under that ID to the current user.
    """
    user_id = get_current_user_id(request)
    if user_id.startswith("anon_"):
        return error(401, "请先登录再同步")

    try:
        count = await run_in_threadpool(
            identity_service.sync_anonymous_data,
            req.anonymousId,
            user_id,
        )
        logger.info(
            "[Auth] 同步匿名数据: anon_%s -> %s (%d)",
            req.anonymousId,
            user_id,
            count,
        )
        return ok({"synced": True, "userId": user_id, "count": count})
    except Exception:
        logger.exception("同步匿名数据失败")
        return error(503, "数据库不可用")


@router.get("/me")
async def get_current_user(request: Request):
    """Return information about the current user."""
    user_id = get_current_user_id(request)
    is_anonymous = user_id.startswith("anon_")
    return ok({
        "userId": user_id,
        "isAnonymous": is_anonymous,
    })
