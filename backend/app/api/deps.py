"""
FastAPI dependencies for authentication and database sessions.
"""

from __future__ import annotations

from typing import Optional

from fastapi import Cookie, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.auth import UserAccount
from app.services.auth_service import (
    AuthService,
    SessionExpiredError,
    UnauthorizedError,
)


def _extract_bearer_token(
    authorization: str | None,
    session_cookie: str | None = None,
) -> str | None:
    if isinstance(authorization, str) and authorization.strip():
        trimmed = authorization.strip()
        if trimmed.lower().startswith("bearer "):
            return trimmed[7:].strip()
        return trimmed
    if isinstance(session_cookie, str) and session_cookie.strip():
        return session_cookie.strip()
    return None


async def _resolve_current_user(
    authorization: str | None,
    db: AsyncSession,
    *,
    load_roles: bool,
    session_cookie: str | None = None,
) -> UserAccount:
    token = _extract_bearer_token(authorization, session_cookie)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header is required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    service = AuthService(db)
    try:
        user = await service.get_authenticated_user(token, load_roles=load_roles)
    except (UnauthorizedError, SessionExpiredError) as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


async def get_current_user(
    authorization: str | None = Header(None, description="Bearer <session_token>"),
    db: AsyncSession = Depends(get_db),
    session_cookie: str | None = Cookie(default=None, alias="vidyasetu_session"),
) -> UserAccount:
    """
    Standard dependency resolving the authenticated UserAccount from the Bearer
    header or HttpOnly session cookie. Raises 401 if missing, invalid, or expired.
    """
    return await _resolve_current_user(
        authorization, db, load_roles=True, session_cookie=session_cookie
    )


async def get_current_user_light(
    authorization: str | None = Header(None, description="Bearer <session_token>"),
    db: AsyncSession = Depends(get_db),
    session_cookie: str | None = Cookie(default=None, alias="vidyasetu_session"),
) -> UserAccount:
    """
    Lightweight dependency resolving UserAccount without eagerly loading roles.
    For identity endpoints (e.g., GET /auth/me) that do not inspect roles.
    """
    return await _resolve_current_user(
        authorization, db, load_roles=False, session_cookie=session_cookie
    )


async def get_current_user_optional(
    authorization: Optional[str] = Header(None, description="Optional Bearer <session_token>"),
    db: AsyncSession = Depends(get_db),
    session_cookie: str | None = Cookie(default=None, alias="vidyasetu_session"),
) -> Optional[UserAccount]:
    """
    Optional user dependency. Returns None if unauthenticated instead of raising 401.
    """
    token = _extract_bearer_token(authorization, session_cookie)
    if not token:
        return None

    service = AuthService(db)
    try:
        return await service.get_authenticated_user(token)
    except (UnauthorizedError, SessionExpiredError):
        return None
