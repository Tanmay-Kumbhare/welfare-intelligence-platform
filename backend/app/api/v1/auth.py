"""
Auth API routes.

Public Email/Password:
  POST /auth/register
  POST /auth/login

Google OAuth 2.0 / OpenID Connect:
  GET  /auth/google/url
  POST /auth/google/callback

DigiLocker OAuth 2.0:
  GET  /auth/digilocker/url
  POST /auth/digilocker/callback

Protected / Session:
  GET  /auth/me
  POST /auth/logout
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Query, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.api.deps import _extract_bearer_token, get_current_user_light
from app.auth.oauth import (
    OAuthConfigurationError,
    OAuthVerificationError,
    exchange_digilocker_code,
    exchange_google_code,
    generate_code_challenge,
    generate_code_verifier,
    generate_oauth_state,
    get_digilocker_auth_url,
    get_digilocker_user_info,
    get_google_auth_url,
    get_google_user_info,
    pop_pkce_verifier,
    store_pkce_verifier,
    verify_oauth_state,
)
from app.auth.session import enforce_auth_rate_limit
from app.cache import defer_admin_stats_invalidation
from app.config import get_settings
from app.database import get_db, release_read_only_session
from app.models.auth import UserAccount
from app.models.admin_access_request import AdminAccessRequest
from app.schemas.citizen import CitizenCreate
from app.services.auth_service import (
    DEFAULT_SESSION_TTL_HOURS,
    AuthService,
    AuthServiceError,
    InvalidCredentialsError,
    UserAlreadyExistsError,
)

router = APIRouter()


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    citizen: CitizenCreate


class AdminAccessRequestBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=10, max_length=1000)


class AdminAccessRequestResponse(BaseModel):
    request_id: uuid.UUID
    email: EmailStr
    status: str
    requested_at: Any


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    token: str
    user_id: uuid.UUID
    email: str
    roles: list[str]


class MeResponse(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str | None = None
    citizen_id: uuid.UUID | None = None
    citizen_name: str | None = None
    roles: list[str]


class OAuthUrlResponse(BaseModel):
    url: str
    state: str
    code_verifier: Optional[str] = None


class OAuthCallbackRequest(BaseModel):
    code: str
    state: str
    code_verifier: Optional[str] = None


def _citizen_body_from_create(citizen_create: CitizenCreate) -> dict:
    return {
        "full_name": citizen_create.full_name,
        "date_of_birth": citizen_create.date_of_birth,
        "gender": citizen_create.gender,
        "mobile_number": citizen_create.mobile_number,
        "email_id": citizen_create.email_id,
        "citizen_type": citizen_create.citizen_type,
        "demographic": citizen_create.demographic.model_dump(),
        "financial": citizen_create.financial.model_dump(),
        "location": citizen_create.location.model_dump(),
    }


def _set_session_cookie(response: Response, token: str) -> None:
    """Issue HttpOnly session cookie (Secure in production, configurable SameSite)."""
    settings = get_settings()
    secure = (
        settings.AUTH_COOKIE_SECURE
        if settings.AUTH_COOKIE_SECURE is not None
        else (not settings.is_development and not settings.is_testing)
    )
    response.set_cookie(
        key=settings.AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=bool(secure),
        samesite=settings.AUTH_COOKIE_SAMESITE,
        max_age=int(DEFAULT_SESSION_TTL_HOURS * 3600),
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    settings = get_settings()
    secure = (
        settings.AUTH_COOKIE_SECURE
        if settings.AUTH_COOKIE_SECURE is not None
        else (not settings.is_development and not settings.is_testing)
    )
    response.delete_cookie(
        key=settings.AUTH_COOKIE_NAME,
        httponly=True,
        secure=bool(secure),
        samesite=settings.AUTH_COOKIE_SAMESITE,
        path="/",
    )


# ---------------------------------------------------------------------------
# Email & Password Flow
# ---------------------------------------------------------------------------

@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=TokenResponse,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def register(
    body: RegisterRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = AuthService(db)
    try:
        user, _ = await service.register(
            email=body.email,
            password=body.password,
            citizen_data=_citizen_body_from_create(body.citizen),
        )
    except UserAlreadyExistsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    user, token, roles = await service.login(body.email, body.password)
    defer_admin_stats_invalidation(db)
    _set_session_cookie(response, token)
    return TokenResponse(
        token=token,
        user_id=user.user_id,
        email=user.email,
        roles=roles,
    )


@router.post(
    "/admin-access-requests",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AdminAccessRequestResponse,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def request_admin_access(
    body: AdminAccessRequestBody,
    db: AsyncSession = Depends(get_db),
) -> Any:
    full_name = body.full_name.strip()
    reason = body.reason.strip()
    if not full_name or len(reason) < 10:
        raise HTTPException(status_code=422, detail="Full name and a reason of at least 10 characters are required.")
    service = AuthService(db)
    try:
        request = await service.request_admin_access(
            email=str(body.email).lower(),
            password=body.password,
            full_name=full_name,
            reason=reason,
        )
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="An account or administrator access request already exists for this email.") from None
    user = await db.get(UserAccount, request.user_id)
    return AdminAccessRequestResponse(
        request_id=request.request_id,
        email=user.email,
        status=request.status,
        requested_at=request.requested_at,
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def login(
    body: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = AuthService(db)
    try:
        user, token, roles = await service.login(body.email, body.password)
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    _set_session_cookie(response, token)
    return TokenResponse(
        token=token,
        user_id=user.user_id,
        email=user.email,
        roles=roles,
    )


# ---------------------------------------------------------------------------
# Google OAuth 2.0 / OpenID Connect Flow
# ---------------------------------------------------------------------------

@router.get("/google/url", response_model=OAuthUrlResponse)
async def google_auth_url(
    redirect_path: str = Query("/", description="Destination path after login"),
) -> Any:
    """Generate official Google OAuth 2.0 authorization URL with state & PKCE."""
    try:
        state = generate_oauth_state("GOOGLE", redirect_path)
        code_verifier = generate_code_verifier()
        code_challenge = generate_code_challenge(code_verifier)
        url = get_google_auth_url(state, code_challenge)
        store_pkce_verifier(state, code_verifier)
        return OAuthUrlResponse(url=url, state=state, code_verifier=code_verifier)
    except OAuthConfigurationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post(
    "/google/callback",
    response_model=TokenResponse,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def google_callback(
    body: OAuthCallbackRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Handle Google OAuth code exchange, verify ID token, and create application session."""
    try:
        verify_oauth_state(body.state, "GOOGLE")
        verifier = body.code_verifier or pop_pkce_verifier(body.state)
        token_data = await exchange_google_code(body.code, verifier)
        user_info = await get_google_user_info(token_data["access_token"])
    except (OAuthConfigurationError, OAuthVerificationError) as exc:
        status_code = getattr(exc, "status_code", 400)
        raise HTTPException(status_code=status_code, detail=str(exc.detail))

    google_id = user_info.get("sub")
    email = user_info.get("email")
    email_verified = user_info.get("email_verified", False)
    name = user_info.get("name")

    if not google_id or not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google profile did not contain required identity fields.",
        )

    service = AuthService(db)
    try:
        user, token = await service.authenticate_google_user(
            google_id=google_id,
            email=email,
            email_verified=bool(email_verified),
            full_name=name,
        )
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    roles = await service.get_roles_for_user(user)
    if not roles:
        await service.logout(token)
        raise HTTPException(status_code=403, detail="This account has no active access role. If you requested administrator access, wait for an administrator to review it.")
    defer_admin_stats_invalidation(db)
    _set_session_cookie(response, token)
    return TokenResponse(
        token=token,
        user_id=user.user_id,
        email=user.email,
        roles=roles,
    )


# ---------------------------------------------------------------------------
# DigiLocker / MeriPehchaan OAuth 2.0 Flow
# ---------------------------------------------------------------------------

@router.get("/digilocker/url", response_model=OAuthUrlResponse)
async def digilocker_auth_url(
    redirect_path: str = Query("/", description="Destination path after login"),
) -> Any:
    """Generate official DigiLocker OAuth authorization URL with state & PKCE."""
    try:
        state = generate_oauth_state("DIGILOCKER", redirect_path)
        code_verifier = generate_code_verifier()
        code_challenge = generate_code_challenge(code_verifier)
        url = get_digilocker_auth_url(state, code_challenge)
        store_pkce_verifier(state, code_verifier)
        return OAuthUrlResponse(url=url, state=state, code_verifier=code_verifier)
    except OAuthConfigurationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post(
    "/digilocker/callback",
    response_model=TokenResponse,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def digilocker_callback(
    body: OAuthCallbackRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Handle DigiLocker OAuth code exchange, verify user details, and create application session."""
    verifier = body.code_verifier or pop_pkce_verifier(body.state)
    if not verifier:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="code_verifier is required for DigiLocker PKCE callback.",
        )

    try:
        verify_oauth_state(body.state, "DIGILOCKER")
        token_data = await exchange_digilocker_code(body.code, verifier)
        user_info = await get_digilocker_user_info(token_data["access_token"])
    except (OAuthConfigurationError, OAuthVerificationError) as exc:
        status_code = getattr(exc, "status_code", 400)
        raise HTTPException(status_code=status_code, detail=str(exc.detail))

    # DigiLocker response: digilockerid / sub / name / email / dob / gender
    digilocker_id = (
        user_info.get("digilockerid")
        or user_info.get("sub")
        or user_info.get("digilocker_id")
    )
    if not digilocker_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="DigiLocker did not return a valid user identifier.",
        )

    name = user_info.get("name")
    email = user_info.get("email")
    dob = user_info.get("dob")
    gender = user_info.get("gender")

    service = AuthService(db)
    try:
        user, token = await service.authenticate_digilocker_user(
            digilocker_id=str(digilocker_id),
            name=name,
            email=email,
            dob=dob,
            gender=gender,
        )
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    roles = await service.get_roles_for_user(user)
    if not roles:
        await service.logout(token)
        raise HTTPException(status_code=403, detail="This account has no active access role. If you requested administrator access, wait for an administrator to review it.")
    defer_admin_stats_invalidation(db)
    _set_session_cookie(response, token)
    return TokenResponse(
        token=token,
        user_id=user.user_id,
        email=user.email,
        roles=roles,
    )


# ---------------------------------------------------------------------------
# Current User & Logout
# ---------------------------------------------------------------------------

@router.get("/me", response_model=MeResponse)
async def me(
    current_user: UserAccount = Depends(get_current_user_light),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Return identity and linked citizen profile of the authenticated user."""
    service = AuthService(db)
    roles = await service.get_roles_for_user(current_user)
    citizen = None if "ADMIN" in roles else await service.get_citizen_for_user(current_user)
    res = MeResponse(
        user_id=current_user.user_id,
        email=current_user.email,
        full_name=current_user.full_name,
        citizen_id=citizen.citizen_id if citizen is not None else None,
        citizen_name=citizen.full_name if citizen is not None else None,
        roles=roles,
    )
    await release_read_only_session(db)
    return res


@router.post("/logout", response_model=None)
async def logout(
    response: Response,
    authorization: str | None = Header(None, description="Bearer token to invalidate"),
    session_cookie: str | None = Cookie(default=None, alias="vidyasetu_session"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Invalidate current session token (header or HttpOnly cookie) and clear cookie."""
    token = _extract_bearer_token(authorization, session_cookie)
    if token:
        service = AuthService(db)
        await service.logout(token)
    _clear_session_cookie(response)
    return {"ok": True}
