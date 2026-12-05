"""
Unit and integration tests for authentication system:
- Password hashing & verification
- Session token generation and SHA-256 storage
- OAuth state signing, expiry, and CSRF protection
- PKCE verifier & challenge derivation (S256)
- Google and DigiLocker endpoint routing and configuration checks
- OAuth callback error handling
"""

import time
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.auth.password import hash_password, verify_password
from app.auth.session import issue_raw_token, hash_session_token
from app.auth.oauth import (
    generate_code_verifier,
    generate_code_challenge,
    generate_oauth_state,
    verify_oauth_state,
    OAuthVerificationError,
    OAuthConfigurationError,
)

client = TestClient(app)


def test_password_hashing():
    raw = "SecureSecretPassword123!"
    hashed = hash_password(raw)
    assert hashed != raw
    assert verify_password(raw, hashed) is True
    assert verify_password("WrongPassword!", hashed) is False


def test_session_token_hashing():
    raw_token = issue_raw_token()
    assert len(raw_token) >= 48
    digest1 = hash_session_token(raw_token)
    digest2 = hash_session_token(raw_token)
    assert digest1 == digest2
    assert digest1 != raw_token
    # Different tokens produce different digests
    other_token = issue_raw_token()
    assert hash_session_token(other_token) != digest1


def test_pkce_generation():
    verifier = generate_code_verifier()
    assert len(verifier) >= 43
    challenge = generate_code_challenge(verifier)
    assert len(challenge) > 0
    # Deterministic challenge for same verifier
    assert generate_code_challenge(verifier) == challenge


def test_oauth_state_generation_and_verification():
    state = generate_oauth_state("GOOGLE", "/profile")
    assert "." in state

    data = verify_oauth_state(state, "GOOGLE")
    assert data["provider"] == "GOOGLE"
    assert data["path"] == "/profile"
    assert "nonce" in data

    # State for wrong provider must fail
    with pytest.raises(OAuthVerificationError):
        verify_oauth_state(state, "DIGILOCKER")

    # Tampered state must fail
    tampered = state[:-4] + "abcd"
    with pytest.raises(OAuthVerificationError):
        verify_oauth_state(tampered, "GOOGLE")


def test_oauth_state_tampering_rejected():
    with pytest.raises(OAuthVerificationError):
        verify_oauth_state("invalid_state_without_signature", "GOOGLE")


def test_google_auth_url_requires_configuration():
    # If GOOGLE_CLIENT_ID is not set, endpoint returns 503 configuration error
    response = client.get("/api/v1/auth/google/url")
    if response.status_code == 200:
        data = response.json()
        assert "accounts.google.com" in data["url"]
        assert "state" in data
    else:
        assert response.status_code == 503
        assert "not configured" in response.json()["detail"].lower()


def test_digilocker_auth_url_requires_configuration():
    # If DIGILOCKER_CLIENT_ID is not set, endpoint returns 503 configuration error
    response = client.get("/api/v1/auth/digilocker/url")
    if response.status_code == 200:
        data = response.json()
        assert "public/oauth2/1/authorize" in data["url"]
        assert "state" in data
        assert "code_verifier" in data
    else:
        assert response.status_code == 503
        assert "not configured" in response.json()["detail"].lower()


def test_google_callback_invalid_state():
    response = client.post(
        "/api/v1/auth/google/callback",
        json={"code": "dummy_code", "state": "tampered_state"},
    )
    assert response.status_code in (400, 503)


def test_digilocker_callback_missing_verifier():
    response = client.post(
        "/api/v1/auth/digilocker/callback",
        json={"code": "dummy_code", "state": "valid_state_format.sig"},
    )
    # Missing code_verifier should return 400
    assert response.status_code == 400
    assert "code_verifier" in response.json()["detail"]


def test_protected_me_endpoint_requires_auth():
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.asyncio
async def test_google_oauth_new_and_returning_user_roles_no_missing_greenlet(db):
    """Regression: OAuth user creation and returning google_id lookup must not raise MissingGreenlet."""
    import uuid
    from app.services.auth_service import AuthService

    svc = AuthService(db)
    gid = f"test-gid-{uuid.uuid4().hex[:12]}"
    email = f"oauth_reg_{uuid.uuid4().hex[:10]}@example.com"

    # 1. Brand-new Google user (roles not eagerly loaded on newly flushed ORM row)
    user1, token1 = await svc.authenticate_google_user(
        google_id=gid,
        email=email,
        email_verified=True,
        full_name="OAuth Test Citizen",
    )
    assert token1
    roles1 = await svc.get_roles_for_user(user1)
    assert roles1 == ["CITIZEN"]

    # 2. Returning Google user via get_by_google_id
    db.expire_all()
    user2, token2 = await svc.authenticate_google_user(
        google_id=gid,
        email=email,
        email_verified=True,
        full_name="OAuth Test Citizen",
    )
    assert user2.user_id == user1.user_id
    assert token2 != token1
    roles2 = await svc.get_roles_for_user(user2)
    assert roles2 == ["CITIZEN"]


def test_google_callback_pkce_fallback_and_session_issuance(monkeypatch):
    """Callback succeeds using server-cached PKCE verifier even if client lost sessionStorage."""
    import uuid
    from unittest.mock import AsyncMock

    from app.api.v1 import auth as auth_routes
    from app.auth import oauth as oauth_mod

    monkeypatch.setattr(oauth_mod, "is_google_configured", lambda: True)
    monkeypatch.setattr(
        auth_routes,
        "get_google_auth_url",
        lambda state, challenge: f"https://accounts.google.com/o/oauth2/v2/auth?state={state}&code_challenge={challenge}",
    )

    url_res = client.get("/api/v1/auth/google/url")
    assert url_res.status_code == 200
    state = url_res.json()["state"]
    expected_verifier = url_res.json()["code_verifier"]

    captured = {}

    async def fake_exchange(code, verifier=None):
        captured["verifier"] = verifier
        return {"access_token": "fake-google-access-token"}

    gid = f"gid-{uuid.uuid4().hex[:10]}"
    email = f"cb_{uuid.uuid4().hex[:10]}@example.com"
    monkeypatch.setattr(auth_routes, "exchange_google_code", fake_exchange)
    monkeypatch.setattr(
        auth_routes,
        "get_google_user_info",
        AsyncMock(
            return_value={
                "sub": gid,
                "email": email,
                "email_verified": True,
                "name": "Callback Tester",
            }
        ),
    )

    # Omit code_verifier from request body (simulates cross-host 127.0.0.1 -> localhost redirect)
    try:
        cb_res = client.post(
            "/api/v1/auth/google/callback",
            json={"code": "auth-code-123", "state": state},
        )
        assert cb_res.status_code == 200, cb_res.text
        body = cb_res.json()
        assert body["email"] == email
        assert body["roles"] == ["CITIZEN"]
        assert body["token"]
        assert captured["verifier"] == expected_verifier
    finally:
        import asyncio
        from sqlalchemy import delete
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from sqlalchemy.pool import NullPool
        from app.config import get_settings
        from app.models.auth import UserAccount

        async def _cleanup():
            cleanup_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
            try:
                Session = async_sessionmaker(cleanup_engine, expire_on_commit=False)
                async with Session() as s:
                    await s.execute(delete(UserAccount).where(UserAccount.email == email))
                    await s.commit()
            finally:
                await cleanup_engine.dispose()

        asyncio.run(_cleanup())
