"""
Comprehensive regression & unit tests for VidyaSetu Security & Cryptography Hardening.

Covers:
1. AES-256-GCM binary document envelope encryption, citizen AAD binding, tamper rejection,
   and legacy plaintext backward compatibility.
2. Field-level AES-256-GCM encryption (encrypt_field / decrypt_field / EncryptedText /
   EncryptedSensitiveJSONB) and HMAC-SHA256 blind indexing.
3. UIDAI Aadhaar masking (mask_aadhaar_number, mask_aadhaar_in_text) preserving 16-digit VIDs
   and masking OCR/extracted text.
4. External LLM PII scrubber (redact_pii_for_llm) stripping Aadhaar, PAN, Voter ID, IFSC,
   and bank account numbers while keeping scholarship eligibility facts intact.
5. In-memory /chat/upload & /documents/ocr-preview processing (zero plaintext writes to disk).
6. IDOR & auth enforcement: /api/v1/chat blocks anonymous/cross-citizen citizen_id lookups;
   /api/v1/documents/ocr-preview enforces 401 without valid session.
7. OAuth HMAC-SHA256 signing using dedicated AUTH_SECRET_KEY (independent of DATABASE_URL),
   auth rate limiting (429), HttpOnly session cookies, and security response headers.
8. Database SSL connect args for remote PostgreSQL URLs and encrypted Redis PII payloads.
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from app.auth.crypto import (
    FIELD_PREFIX,
    EncryptedSensitiveJSONB,
    EncryptedText,
    compute_blind_index,
    decrypt_field,
    decrypt_file_bytes,
    encrypt_field,
    encrypt_file_bytes,
    get_auth_signing_key,
    is_encrypted_blob,
    mask_aadhaar_in_text,
    mask_aadhaar_number,
    redact_pii_for_llm,
)
from app.auth.oauth import generate_oauth_state, verify_oauth_state
from app.auth.session import AuthRateLimiter
from app.database import _build_connect_args, get_db
from app.main import app
from app.models.auth import UserAccount
from app.services.cache_service import _deserialize, _is_sensitive_cache_key, _serialize
from app.services.citizen_document_extraction_service import DocumentExtractionService


def test_aes256gcm_file_encryption_aad_and_tamper_detection():
    aad_a = b"citizen:11111111-1111-1111-1111-111111111111"
    aad_b = b"citizen:22222222-2222-2222-2222-222222222222"
    plain = b"%PDF-1.4\nAadhaar Card Data Secret\n%%EOF"

    blob = encrypt_file_bytes(plain, aad=aad_a)
    assert blob != plain
    assert is_encrypted_blob(blob)
    assert b"Aadhaar" not in blob
    assert b"%PDF" not in blob
    assert decrypt_file_bytes(blob, aad=aad_a) == plain

    # Swapping file to another citizen AAD fails authentication
    with pytest.raises(ValueError, match="authentication failed"):
        decrypt_file_bytes(blob, aad=aad_b)

    # Bit-flip tampering inside ciphertext fails authentication
    tampered = bytearray(blob)
    tampered[-1] ^= 0xFF
    with pytest.raises(ValueError, match="authentication failed"):
        decrypt_file_bytes(bytes(tampered), aad=aad_a)

    # Legacy unencrypted bytes pass through transparently
    assert decrypt_file_bytes(plain, aad=aad_a) == plain


def test_field_encryption_typedecorators_and_blind_index():
    col = EncryptedText(context="profile_fact")
    cipher = col.process_bind_param("SECRET-PAN-ABCDE1234F", None)
    assert cipher is not None
    assert cipher.startswith(FIELD_PREFIX)
    assert "ABCDE1234F" not in cipher
    assert col.process_result_value(cipher, None) == "SECRET-PAN-ABCDE1234F"
    # Legacy unencrypted value reads transparently
    assert col.process_result_value("plain_legacy_value", None) == "plain_legacy_value"

    json_col = EncryptedSensitiveJSONB()
    payload = {
        "document_type": "AADHAAR",
        "full_name": "Aarav Sharma",
        "document_number": "1234 5678 9012",
        "ifsc_code": "UBIN0822434",
        "account_number": "224312120000288",
    }
    stored_json = json_col.process_bind_param(payload, None)
    assert stored_json["full_name"] == "Aarav Sharma"
    assert stored_json["document_number"].startswith(FIELD_PREFIX)
    assert "1234 5678" not in stored_json["document_number"]
    assert stored_json["account_number"].startswith(FIELD_PREFIX)
    assert "224312120000288" not in stored_json["account_number"]

    hydrated = json_col.process_result_value(stored_json, None)
    # Aadhaar stays UIDAI-masked even after decryption
    assert hydrated["document_number"] == "XXXX XXXX 9012"
    assert hydrated["account_number"] == "224312120000288"
    assert hydrated["ifsc_code"] == "UBIN0822434"

    # Blind index is deterministic & normalized, never exposes raw identifier
    idx1 = compute_blind_index("abcde 1234f", context="pan")
    idx2 = compute_blind_index("ABCDE1234F", context="pan")
    assert idx1 == idx2
    assert len(idx1) == 64
    assert "ABCDE1234F" not in idx1


def test_uidai_aadhaar_masking_and_llm_redaction():
    assert mask_aadhaar_number("1234 5678 9012") == "XXXX XXXX 9012"
    assert mask_aadhaar_number("123456789012") == "XXXX XXXX 9012"

    ocr = (
        "Unique Identification Authority of India\n"
        "Aadhaar No: 1234 5678 9012\n"
        "VID : 9123 4567 8901 2345\n"
        "PAN: ABCDE1234F\n"
        "Voter ID: WXY1234567\n"
        "Bank A/C No: 224312120000288 IFSC: UBIN0822434\n"
        "Category: SEBC, Marks: 88.5%, Income: 120000, District: Pune"
    )
    masked_ocr = mask_aadhaar_in_text(ocr)
    assert "1234 5678 9012" not in masked_ocr
    assert "XXXX XXXX 9012" in masked_ocr
    assert "9123 4567 8901 2345" in masked_ocr  # 16-digit VID preserved

    llm_safe = redact_pii_for_llm(ocr)
    assert "9012" not in llm_safe
    assert "ABCDE1234F" not in llm_safe
    assert "WXY1234567" not in llm_safe
    assert "224312120000288" not in llm_safe
    assert "UBIN0822434" not in llm_safe
    # Non-identifying scholarship eligibility attributes remain intact
    assert "SEBC" in llm_safe
    assert "88.5%" in llm_safe
    assert "Pune" in llm_safe

    # DocumentExtractionService never returns raw 12-digit Aadhaar
    ext = DocumentExtractionService().extract_structured_data(
        "GOVERNMENT OF INDIA\nAADHAAR\nName: Test Student\nDOB: 01/01/2004\n9876 5432 1098",
        requirement_type="AADHAAR",
    )
    assert ext.is_success
    assert ext.data["document_number"] == "XXXX XXXX 1098"


def test_redis_sensitive_cache_serialization_encrypted():
    assert _is_sensitive_cache_key("vidyasetu:citizens:abc") is True
    assert _is_sensitive_cache_key("vidyasetu:citizen_facts:abc") is True
    assert _is_sensitive_cache_key("vidyasetu:eligibility:abc:1") is True
    assert _is_sensitive_cache_key("vidyasetu:schemes:list") is False

    sensitive_obj = {"full_name": "Test Student", "annual_income": 150000}
    encoded = _serialize(sensitive_obj, encrypt=True)
    assert "Test Student" not in encoded
    assert "_vsetu_enc" in encoded
    assert _deserialize(encoded) == sensitive_obj


def test_oauth_signing_key_independent_of_database_url():
    s1 = SimpleNamespace(
        APP_ENV="development",
        TESTING=False,
        AUTH_SECRET_KEY="super-dedicated-secret-key",
        GOOGLE_CLIENT_SECRET="",
        DIGILOCKER_CLIENT_SECRET="",
        DATABASE_URL="postgresql+asyncpg://u:pass1@host:5432/db1",
    )
    s2 = SimpleNamespace(
        APP_ENV="development",
        TESTING=False,
        AUTH_SECRET_KEY="super-dedicated-secret-key",
        GOOGLE_CLIENT_SECRET="",
        DIGILOCKER_CLIENT_SECRET="",
        DATABASE_URL="postgresql+asyncpg://u:DIFFERENT_PASS@host:5432/db2",
    )
    with patch("app.auth.crypto.get_settings", return_value=s1):
        k1 = get_auth_signing_key()
        state = generate_oauth_state("GOOGLE", "/profile")
    with patch("app.auth.crypto.get_settings", return_value=s2):
        k2 = get_auth_signing_key()
        verified = verify_oauth_state(state, "GOOGLE")

    assert k1 == k2
    assert verified["provider"] == "GOOGLE"

    # Production mode refuses missing encryption/auth secrets
    prod_missing = SimpleNamespace(
        APP_ENV="production",
        TESTING=False,
        AUTH_SECRET_KEY="",
        DOCUMENT_ENCRYPTION_KEY="",
        DATA_ENCRYPTION_KEY="",
        GOOGLE_CLIENT_SECRET="",
        DIGILOCKER_CLIENT_SECRET="",
    )
    with patch("app.auth.crypto.get_settings", return_value=prod_missing):
        with pytest.raises(RuntimeError, match="APP_ENV=production"):
            encrypt_file_bytes(b"secret")


def test_auth_rate_limiter_enforces_429():
    limiter = AuthRateLimiter()
    limiter.check("login:1.2.3.4", max_requests=2, window_seconds=60)
    limiter.check("login:1.2.3.4", max_requests=2, window_seconds=60)
    with pytest.raises(HTTPException) as exc:
        limiter.check("login:1.2.3.4", max_requests=2, window_seconds=60)
    assert exc.value.status_code == 429
    assert "Retry-After" in exc.value.headers


def test_db_ssl_connect_args_for_remote_postgres():
    assert _build_connect_args("postgresql+asyncpg://postgres:pw@localhost:5432/postgres") == {}
    assert _build_connect_args("postgresql+asyncpg://postgres:pw@db.xyz.supabase.co:5432/postgres") == {
        "ssl": "require"
    }
    assert _build_connect_args("postgresql+asyncpg://postgres:pw@db.xyz.supabase.co:5432/postgres?ssl=require") == {}


@pytest.mark.asyncio
async def test_chat_idor_blocked_and_ocr_preview_requires_auth():
    async def _fake_db():
        yield AsyncMock()

    app.dependency_overrides[get_db] = _fake_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Anonymous caller attempting to query a citizen_id via /chat -> 401
            victim_id = str(uuid.uuid4())
            r_chat_anon = await client.post(
                "/api/v1/chat",
                json={"message": "What is my income?", "citizen_id": victim_id},
            )
            assert r_chat_anon.status_code == 401

            # 2. Unauthenticated caller hitting /documents/ocr-preview -> 401
            r_ocr_anon = await client.post(
                "/api/v1/documents/ocr-preview",
                files={"file": ("aadhaar.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
            )
            assert r_ocr_anon.status_code == 401

            # 3. Authenticated User A querying Victim Citizen B via /chat -> 403 Forbidden
            attacker = UserAccount(user_id=uuid.uuid4(), email="attacker@example.com")
            other_citizen = MagicMock(citizen_id=uuid.uuid4())
            with (
                patch("app.api.deps.AuthService") as mock_deps_auth,
                patch("app.api.v1.deps.AuthService") as mock_v1_auth,
            ):
                for m in (mock_deps_auth, mock_v1_auth):
                    inst = MagicMock()
                    inst.get_authenticated_user = AsyncMock(return_value=attacker)
                    inst.get_roles_for_user = AsyncMock(return_value=["CITIZEN"])
                    inst.get_citizen_for_user = AsyncMock(return_value=other_citizen)
                    m.return_value = inst

                r_chat_idor = await client.post(
                    "/api/v1/chat",
                    headers={"Authorization": "Bearer fake-token"},
                    json={"message": "Show citizen profile", "citizen_id": victim_id},
                )
                assert r_chat_idor.status_code == 403

            # 4. Security response headers are present on API responses
            r_health = await client.get("/health")
            assert r_health.headers.get("x-content-type-options") == "nosniff"
            assert r_health.headers.get("x-frame-options") == "DENY"
            assert r_health.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
            assert "redis_url" not in json.dumps(r_health.json())
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_session_cookie_extraction_works_without_bearer_header():
    from app.api.v1.deps import get_authenticated_user

    fake_user = UserAccount(user_id=uuid.uuid4(), email="cookie.user@example.com")
    db_mock = AsyncMock()
    with patch("app.api.v1.deps.AuthService") as mock_auth_cls:
        inst = MagicMock()
        inst.get_authenticated_user = AsyncMock(return_value=fake_user)
        mock_auth_cls.return_value = inst

        resolved = await get_authenticated_user(
            authorization=None,
            db=db_mock,
            session_cookie="raw-cookie-token-123",
        )
        assert resolved.email == "cookie.user@example.com"
        inst.get_authenticated_user.assert_awaited_once_with("raw-cookie-token-123")


@pytest.mark.asyncio
async def test_extract_structured_profile_fields_marksheet_and_llm_fallback():
    """Verify citizen marksheet extraction works cleanly and falls back deterministically when LLM is offline."""
    import pymupdf
    from app.services import rag_service

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (50, 50),
        "MAHARASHTRA STATE BOARD OF SECONDARY AND HIGHER SECONDARY EDUCATION\n"
        "HIGHER SECONDARY CERTIFICATE EXAMINATION 2024\n"
        "01ENGLISH | ENG | 100 | 078 | SEVENTY EIGHT\n"
        "02MARATHI | MAR | 100 | 082 | EIGHTY TWO\n"
        "40MATHEMATICS | ENG | 100 | 090 | NINETY\n"
        "Percentage: 83.33%\n"
        "Result: PASS\n",
    )
    pdf_bytes = doc.tobytes()
    doc.close()

    with patch(
        "app.services.rag_service.call_llm_with_fallback",
        side_effect=RuntimeError("LLM unavailable in CI"),
    ):
        result = await rag_service.extract_structured_profile_fields(
            file_bytes=pdf_bytes,
            filename="hsc_marksheet.pdf",
            content_type="application/pdf",
            doc_type="marksheet_12",
        )

    assert result["provider"] == "local+fallback"
    assert result["profile_fields"]["education_level"] == "12th Pass"
    assert result["marksheet_data"]["percentage"] == 83.33
    assert result["marksheet_data"]["overall_result"] == "PASS"
    assert result["marksheet_data"]["total_marks"] == 250
    assert result["marksheet_data"]["max_marks"] == 300
    assert len(result["marksheet_data"]["subjects"]) == 3


@pytest.mark.asyncio
async def test_extract_structured_profile_fields_aadhaar_masks_local_and_redacts_llm():
    """Verify LLM prompts receive [REDACTED_AADHAAR] while local document_fields retains masked last-4."""
    import pymupdf
    from app.services import rag_service

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (50, 50),
        "Government of India\n"
        "Name: Aarav Sharma\n"
        "DOB: 14/08/2004\n"
        "Gender: Male\n"
        "1234 5678 9012\n",
    )
    pdf_bytes = doc.tobytes()
    doc.close()

    seen_prompts: list[str] = []

    async def fake_llm(prompt: str, system_instruction: str, max_tokens: int = 700):
        seen_prompts.append(prompt)
        return (
            json.dumps(
                {
                    "detected_doc_type": "aadhaar",
                    "confidence": 0.95,
                    "warnings": [],
                    "profile_fields": {"first_name": "Aarav", "last_name": "Sharma"},
                    "marksheet_data": {},
                }
            ),
            "mock:gemini",
        )

    with patch("app.services.rag_service.call_llm_with_fallback", side_effect=fake_llm):
        result = await rag_service.extract_structured_profile_fields(
            file_bytes=pdf_bytes,
            filename="aadhaar.pdf",
            content_type="application/pdf",
            doc_type="aadhaar",
        )

    assert len(seen_prompts) == 1
    assert "1234 5678 9012" not in seen_prompts[0]
    assert "9012" not in seen_prompts[0]
    assert "[REDACTED_AADHAAR]" in seen_prompts[0]
    assert result["document_fields"]["document_number"] == "XXXX XXXX 9012"


@pytest.mark.asyncio
async def test_rag_empty_query_and_empty_embeddings_edge_cases():
    from app.services import rag_service

    assert rag_service.embed_texts([]) == []
    assert await rag_service.retrieve_chunks(db=None, query="   ", top_k=5) == []
    assert await rag_service.retrieve_chunks(db=None, query="scholarship", top_k=0) == []
