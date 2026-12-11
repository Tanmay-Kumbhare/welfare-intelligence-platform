"""P2-C4B Regression Tests — Database Session Lifecycle & Early Connection Release.

Runs strictly against isolated local PG16 `vidyasetu_test` and Redis DB 15.
All external AI / Vision / NMT providers are mocked; no live external calls.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import io
import uuid
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient
from PIL import Image
import pymupdf
import pytest
import pytest_asyncio
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.auth.session import hash_session_token
from app.config import get_settings
from app.database import (
    checkpoint_managed_session,
    commit_and_release_session,
    engine as app_engine,
    get_db,
    get_db_pool_stats,
    is_managed_by_get_db,
    release_managed_session,
    reset_db_pool_metrics,
)
from app.main import app
from app.models import CitizenMaster, UserAccount, UserRole, UserSession
from app.services import rag_service, translation_service
from app.services.translation_service import TranslationProvider, TranslationService
from tests.test_recommendations_cache import (
    _cleanup_entities,
    _reset_cache,
    _seed_two_citizens_and_admin,
)

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


@pytest_asyncio.fixture(autouse=True)
async def _clean_cache_and_metrics():
    await _reset_cache()
    translation_service.reset_in_memory_translation_state()
    reset_db_pool_metrics()
    yield
    await _reset_cache()
    translation_service.reset_in_memory_translation_state()
    reset_db_pool_metrics()


def _make_digital_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (50, 72),
        "Scholarship Eligibility Certificate\nName: Citizen Test\nIncome: 150000\n" * 4,
        fontsize=11,
    )
    raw = doc.tobytes()
    doc.close()
    return raw


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (240, 120), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_no_db_connection_held_during_chat_rewrite_and_final_llm():
    """Verify DB checkouts == checkins (0 open connections) during both _rewrite_query and final LLM."""
    env = await _seed_two_citizens_and_admin()
    cit_a = env["cit_a_id"]
    observed: list[tuple[str, int, int]] = []

    async def _fake_llm(prompt: str, system_instruction: str, max_tokens: int = 700):
        stats = get_db_pool_stats()
        stage = "rewrite" if max_tokens <= 100 else "final_llm"
        observed.append((stage, stats["checkouts"], stats["checkins"]))
        assert stats["checkouts"] == stats["checkins"], (
            f"DB connection leaked open during {stage}: {stats}"
        )
        return ("rewritten query" if stage == "rewrite" else "Grounded answer."), "mock:llm"

    try:
        reset_db_pool_metrics()
        with (
            patch.object(rag_service, "embed_texts", return_value=[[0.01] * 384]),
            patch.object(rag_service, "call_llm_with_fallback", side_effect=_fake_llm),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.post(
                    "/api/v1/chat",
                    headers=env["headers_a"],
                    # Non-ASCII triggers _rewrite_query + final LLM
                    json={"message": "मुझे छात्रवृत्ति बताएं", "history": [], "citizen_id": str(cit_a)},
                )
        assert resp.status_code == 200
        assert resp.json()["answer"] == "Grounded answer."
        stages = [s[0] for s in observed]
        assert stages == ["rewrite", "final_llm"]
        final_stats = get_db_pool_stats()
        assert final_stats["checkouts"] == final_stats["checkins"]
        assert final_stats["read_commits_skipped"] == 1
        assert final_stats["write_commits"] == 0
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a, env["cit_b_id"]],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_no_db_connection_held_during_chat_upload_vision_ocr_and_llm(tmp_path, monkeypatch):
    """Verify auth connection is released BEFORE Vision/OCR extraction and before final LLM on /chat/upload."""
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    get_settings.cache_clear()
    env = await _seed_two_citizens_and_admin()
    cit_a = env["cit_a_id"]
    stages_checked: list[str] = []

    async def _fake_vision(image_bytes: bytes, mime_type: str) -> str:
        stats = get_db_pool_stats()
        assert stats["checkouts"] == stats["checkins"], f"DB connection held during Vision: {stats}"
        stages_checked.append("vision")
        return "Income Certificate INR 150000"

    async def _fake_llm(prompt: str, system_instruction: str, max_tokens: int = 700):
        stats = get_db_pool_stats()
        assert stats["checkouts"] == stats["checkins"], f"DB connection held during upload LLM: {stats}"
        stages_checked.append("llm")
        return "Eligible based on uploaded certificate.", "mock:llm"

    try:
        reset_db_pool_metrics()
        with (
            patch.object(rag_service, "_extract_with_rapidocr", return_value=("OCR text", 0.9)),
            patch.object(rag_service, "_extract_image_with_groq_vision", side_effect=_fake_vision),
            patch.object(rag_service, "embed_texts", return_value=[[0.02] * 384]),
            patch.object(rag_service, "call_llm_with_fallback", side_effect=_fake_llm),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.post(
                    "/api/v1/chat/upload",
                    headers=env["headers_a"],
                    files={"file": ("cert.png", _make_png_bytes(), "image/png")},
                    data={"message": "Check match", "history": "[]", "citizen_id": str(cit_a)},
                )
        assert resp.status_code == 200
        assert stages_checked == ["vision", "llm"]
        stats = get_db_pool_stats()
        assert stats["checkouts"] == stats["checkins"]
        assert stats["read_commits_skipped"] == 1
        assert stats["write_commits"] == 0
    finally:
        get_settings.cache_clear()
        await _cleanup_entities(
            citizen_ids=[cit_a, env["cit_b_id"]],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_no_db_connection_held_during_translation_nmt_or_cache(monkeypatch):
    """Verify /translate/resolve releases DB connection right after serializing schemes & forms."""
    monkeypatch.setenv("TRANSLATION_ENABLED", "1")
    monkeypatch.setenv("TRANSLATION_SQLITE_CACHE_PATH", "")
    get_settings.cache_clear()
    seen_stats: dict = {}

    class _CheckingNMTProvider(TranslationProvider):
        name = "mock_nmt"
        is_configured = True

        async def translate_batch(self, texts, target_lang: str, source_lang: str = "en"):
            stats = get_db_pool_stats()
            seen_stats.update(stats)
            assert stats["checkouts"] == stats["checkins"], (
                f"DB connection held during translate_batch: {stats}"
            )
            return [f"[{target_lang}] {t}" for t in texts]

    reset_db_pool_metrics()
    try:
        with patch(
            "app.services.translation_service.build_translation_provider",
            return_value=_CheckingNMTProvider(),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.post(
                    "/api/v1/translate/resolve",
                    json={
                        "target_lang": "hi",
                        "keys": ["nav.home", "app.tagline"],
                        "include_all_active_schemes": True,
                        "form_code": "GENERAL_CITIZEN_PROFILE",
                    },
                )
    finally:
        get_settings.cache_clear()

    assert resp.status_code == 200
    body = resp.json()
    assert body["translations"]["nav.home"].startswith("[hi] ")
    assert len(body["schemes"]) > 0
    assert body["form"] is not None
    assert seen_stats["checkouts"] >= 1
    assert seen_stats["checkouts"] == seen_stats["checkins"]
    final_stats = get_db_pool_stats()
    assert final_stats["read_commits_skipped"] == 1
    assert final_stats["write_commits"] == 0
    assert final_stats["checkouts"] == final_stats["checkins"]


@pytest.mark.asyncio
async def test_chat_preserves_implicit_auth_writes_legacy_upgrade_and_expired_deletion():
    """
    1. Legacy unhashed token upgrade + stale last_used_at (>=300s) MUST commit inside checkpoint
       before LLM waits and stay committed even if final LLM fails.
    2. Expired session token MUST delete the expired row and persist cleanly while releasing connection.
    """
    env = await _seed_two_citizens_and_admin()
    user_a_id = env["user_a_id"]
    legacy_raw_token = f"c4b_legacy_{uuid.uuid4().hex}"
    expected_digest = hash_session_token(legacy_raw_token)
    stale_last_used = datetime.now(timezone.utc) - timedelta(minutes=20)

    expired_raw_token = f"c4b_expired_{uuid.uuid4().hex}"
    expired_digest = hash_session_token(expired_raw_token)

    try:
        async with _TestSession() as session:
            session.add(
                UserSession(
                    user_id=user_a_id,
                    token_hash=legacy_raw_token,
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                    last_used_at=stale_last_used,
                )
            )
            session.add(
                UserSession(
                    user_id=user_a_id,
                    token_hash=expired_digest,
                    expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
                    last_used_at=stale_last_used,
                )
            )
            await session.commit()

        # 1. Legacy token upgrade + last_used refresh commits before final LLM (even if LLM fails -> 503!)
        reset_db_pool_metrics()
        async def _failing_llm(*args, **kwargs):
            stats = get_db_pool_stats()
            assert stats["checkouts"] == stats["checkins"]
            assert stats["write_commits"] == 1
            raise RuntimeError("simulated llm outage")

        with (
            patch.object(rag_service, "embed_texts", return_value=[[0.01] * 384]),
            patch.object(rag_service, "call_llm_with_fallback", side_effect=_failing_llm),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r_fail = await client.post(
                    "/api/v1/chat",
                    headers={"Authorization": f"Bearer {legacy_raw_token}"},
                    json={"message": "eligibility criteria", "history": []},
                )
        assert r_fail.status_code == 503
        stats1 = get_db_pool_stats()
        assert stats1["write_commits"] == 1
        assert stats1["read_commits_skipped"] == 0
        assert stats1["checkouts"] == stats1["checkins"]

        async with _TestSession() as session:
            upgraded = (
                await session.execute(
                    select(UserSession).where(UserSession.token_hash == expected_digest)
                )
            ).scalar_one_or_none()
            assert upgraded is not None
            lu = upgraded.last_used_at
            if lu.tzinfo is None:
                lu = lu.replace(tzinfo=timezone.utc)
            assert lu > stale_last_used + timedelta(minutes=15)

        # 2. Expired token deletes session row via checkpoint before fast-path reply
        reset_db_pool_metrics()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_exp = await client.post(
                "/api/v1/chat",
                headers={"Authorization": f"Bearer {expired_raw_token}"},
                json={"message": "hi", "history": []},
            )
        assert r_exp.status_code == 200
        assert r_exp.json()["provider"] == "fast-path"
        stats2 = get_db_pool_stats()
        assert stats2["write_commits"] == 1
        assert stats2["checkouts"] == stats2["checkins"]

        async with _TestSession() as session:
            gone = (
                await session.execute(
                    select(UserSession).where(UserSession.token_hash == expired_digest)
                )
            ).scalar_one_or_none()
            assert gone is None
    finally:
        await _cleanup_entities(
            citizen_ids=[env["cit_a_id"], env["cit_b_id"]],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_fast_path_unreadable_upload_and_cancellation_release_connections(tmp_path, monkeypatch):
    """Fast-path, unreadable upload (422), and task cancellation leave checkouts == checkins and zero active pool slots."""
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    get_settings.cache_clear()
    env = await _seed_two_citizens_and_admin()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Fast-path reply skips commits & balances checkouts
            reset_db_pool_metrics()
            r_hi = await client.post(
                "/api/v1/chat",
                headers=env["headers_a"],
                json={"message": "hello", "history": []},
            )
            assert r_hi.status_code == 200
            assert r_hi.json()["provider"] == "fast-path"
            s1 = get_db_pool_stats()
            assert s1["checkouts"] == s1["checkins"]
            assert s1["read_commits_skipped"] == 1
            assert s1["write_commits"] == 0

            # 2. Unreadable upload returns 422 without holding DB during extraction
            reset_db_pool_metrics()
            with patch.object(
                rag_service, "extract_text_from_upload", AsyncMock(return_value=("", "unused.png"))
            ):
                r_empty = await client.post(
                    "/api/v1/chat/upload",
                    headers=env["headers_a"],
                    files={"file": ("blank.png", _make_png_bytes(), "image/png")},
                    data={"message": "analyze", "history": "[]"},
                )
            assert r_empty.status_code == 422
            s2 = get_db_pool_stats()
            assert s2["checkouts"] == s2["checkins"]
            assert s2["rollbacks"] == 0

            # 3. Cancelled task mid-LLM cleanly returns connection with zero leaked checkouts
            reset_db_pool_metrics()
            in_llm = asyncio.Event()

            async def _hang_llm(*args, **kwargs):
                in_llm.set()
                await asyncio.sleep(10)
                return "never", "mock"

            with (
                patch.object(rag_service, "embed_texts", return_value=[[0.01] * 384]),
                patch.object(rag_service, "call_llm_with_fallback", side_effect=_hang_llm),
            ):
                task = asyncio.create_task(
                    client.post(
                        "/api/v1/chat",
                        headers=env["headers_a"],
                        json={"message": "scholarship info", "history": []},
                    )
                )
                await in_llm.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task

            s3 = get_db_pool_stats()
            assert s3["checkouts"] == s3["checkins"]
    finally:
        get_settings.cache_clear()
        await _cleanup_entities(
            citizen_ids=[env["cit_a_id"], env["cit_b_id"]],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_outer_transaction_fixture_and_idempotent_release_safeguards(db: AsyncSession):
    """
    1. Sessions not created by get_db() (pytest `db` fixture) are untouched by checkpoint/release.
    2. Releasing an injected fixture inside TranslationService preserves outer transaction isolation.
    3. Releasing a get_db() session multiple times is idempotent and does not double-count metrics.
    """
    assert is_managed_by_get_db(db) is False

    # Insert an uncommitted user into pytest's `db` fixture
    temp_uid = uuid.uuid4()
    db.add(UserAccount(user_id=temp_uid, email=f"outer_tx_{temp_uid.hex[:8]}@test.in"))
    await db.flush()

    assert (await checkpoint_managed_session(db)) is False
    assert (await release_managed_session(db)) is False

    # TranslationService with external fixture `db` must NOT close or commit `db`
    class _NoopProvider(TranslationProvider):
        name = "noop_ext"
        is_configured = True

        async def translate_batch(self, texts, target_lang: str, source_lang: str = "en"):
            return list(texts)

    svc = TranslationService(db=db, provider=_NoopProvider())
    res = await svc.resolve_translations(
        target_lang="hi",
        keys=["nav.home"],
        scheme_ids=[],
        include_all_active_schemes=False,
        form_code="GENERAL_CITIZEN_PROFILE",
        client_key="127.0.0.1",
    )
    assert res["form"] is not None
    assert db.in_transaction() is True
    # Uncommitted row in outer fixture is still visible in `db`, NOT committed to PG
    row = (
        await db.execute(select(UserAccount).where(UserAccount.user_id == temp_uid))
    ).scalar_one_or_none()
    assert row is not None
    async with _TestSession() as clean_sess:
        persisted = (
            await clean_sess.execute(select(UserAccount).where(UserAccount.user_id == temp_uid))
        ).scalar_one_or_none()
        assert persisted is None

    # Idempotency check on a get_db()-managed session
    reset_db_pool_metrics()
    gen = get_db()
    managed = await gen.__anext__()
    assert is_managed_by_get_db(managed) is True
    await managed.execute(select(CitizenMaster).limit(1))
    assert (await release_managed_session(managed)) is True
    assert (await release_managed_session(managed)) is True
    assert (await commit_and_release_session(managed)) is True
    with pytest.raises(StopAsyncIteration):
        await gen.__anext__()
    stats = get_db_pool_stats()
    assert stats["read_commits_skipped"] == 1
    assert stats["write_commits"] == 0
