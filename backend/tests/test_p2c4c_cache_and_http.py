"""P2-C4C Regression Tests — Batched Translation Cache, Selective Scheme Fetch & Shared HTTP Client.

Runs strictly against isolated PG16 `vidyasetu_test` and Redis DB 15.
All external AI / Translation HTTP calls are mocked; no live external API calls.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
import json
import sqlite3
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio
from redis.exceptions import ConnectionError as RedisConnectionError, MaxConnectionsError
from sqlalchemy import event

from app.config import Settings
from app.database import engine as app_engine
from app.models.scheme import SchemeMaster
from app.repositories.scheme_repository import SchemeRepository
from app.services import rag_service, translation_service
from app.services.cache_service import RedisCacheService, cache_service
from app.services.translation_service import (
    GoogleCloudTranslationProvider,
    TranslationProvider,
    TranslationService,
    _sqlite_cache_get,
    _sqlite_cache_get_many,
    _sqlite_cache_set,
    _sqlite_cache_set_many,
    reset_in_memory_translation_state,
)
from app.utils.http_client import close_shared_async_clients, get_shared_async_client


@pytest_asyncio.fixture(autouse=True)
async def _reset_p2c4c_state():
    reset_in_memory_translation_state()
    await cache_service.clear_all()
    await close_shared_async_clients()
    yield
    reset_in_memory_translation_state()
    await cache_service.clear_all()
    await close_shared_async_clients()


def _test_settings(**overrides) -> Settings:
    base = {
        "DATABASE_URL": "postgresql+asyncpg://postgres:your_password@127.0.0.1:5435/vidyasetu_test",
        "REDIS_URL": "redis://localhost:6379/15",
        "TRANSLATION_ENABLED": True,
        "TRANSLATION_PROVIDER": "google_cloud",
        "GOOGLE_TRANSLATE_API_KEY": "fake-test-key",
        "GOOGLE_API_KEY": "fake-gemini-key",
        "GROQ_API_KEY": "fake-groq-key",
        "TRANSLATION_SQLITE_CACHE_PATH": "",
        "TRANSLATION_MAX_BATCH_SIZE": 20,
        "TRANSLATION_MAX_KEYS_PER_REQUEST": 1000,
        "TRANSLATION_MAX_CHARS_PER_REQUEST": 50000,
        "TRANSLATION_DAILY_CHAR_LIMIT": 200000,
        "TRANSLATION_MONTHLY_CHAR_LIMIT": 500000,
        "TRANSLATION_RATE_LIMIT_REQUESTS": 200,
        "TRANSLATION_RATE_LIMIT_WINDOW_SECONDS": 60,
    }
    base.update(overrides)
    return Settings(**base)


@pytest.mark.asyncio
async def test_redis_mget_chunking_set_many_pipeline_and_metrics():
    """Verify Redis mget chunking, pipeline set_many writes, and accurate hits/misses/sets counters."""
    svc = RedisCacheService(outage_cooldown_seconds=2.0)
    try:
        items = {f"vidyasetu:test:p2c4c:{i}": f"val-{i}" for i in range(55)}
        keys = list(items.keys()) + ["vidyasetu:test:p2c4c:missing_1", "vidyasetu:test:p2c4c:missing_2"]

        written = await svc.set_many(items, ttl=60, chunk_size=20)
        assert written == 55
        h0 = await svc.health()
        assert h0["sets"] == 55

        res = await svc.mget(keys, chunk_size=20)
        assert len(res) == 57
        assert res[:55] == [f"val-{i}" for i in range(55)]
        assert res[55:] == [None, None]
        h1 = await svc.health()
        assert h1["hits"] == 55
        assert h1["misses"] == 2
    finally:
        await svc.clear_all()
        await svc.close()


@pytest.mark.asyncio
async def test_redis_unavailable_and_circuit_breaker_fallback():
    """Verify mget/set_many degrade gracefully on Redis errors and respect circuit breaker vs pool exhaustion."""
    svc = RedisCacheService(outage_cooldown_seconds=5.0)
    try:
        mock_client = MagicMock()
        mock_client.mget = AsyncMock(side_effect=MaxConnectionsError("pool full"))
        svc._client = mock_client
        svc._loop = asyncio.get_running_loop()
        svc._client_url = svc.redis_url

        # MaxConnectionsError must NOT trip circuit breaker
        assert await svc.mget(["k1", "k2"]) == [None, None]
        assert svc._is_circuit_open() is False
        assert svc._pool_exhaustions == 1

        # Pipeline error (sync pipe.set + async pipe.execute) with MaxConnectionsError
        mock_pipe = MagicMock()
        mock_pipe.set = MagicMock()
        mock_pipe.execute = AsyncMock(side_effect=MaxConnectionsError("pool full on pipe"))
        mock_pipe_cm = MagicMock()
        mock_pipe_cm.__aenter__ = AsyncMock(return_value=mock_pipe)
        mock_pipe_cm.__aexit__ = AsyncMock(return_value=False)
        mock_client.pipeline = MagicMock(return_value=mock_pipe_cm)
        assert await svc.set_many({"k1": "v1"}, ttl=60) == 0
        assert svc._is_circuit_open() is False
        assert svc._pool_exhaustions == 2

        # Transport RedisConnectionError DOES trip circuit breaker safely
        mock_client.mget = AsyncMock(side_effect=RedisConnectionError("connection refused"))
        assert await svc.mget(["k1", "k2"]) == [None, None]
        assert svc._is_circuit_open() is True

        # While circuit is open, get_client() short-circuits -> set_many & mget degrade without calling mock_client
        mock_client.mget.reset_mock()
        mock_client.pipeline.reset_mock()
        assert await svc.set_many({"k1": "v1"}, ttl=60) == 0
        assert await svc.mget(["k1", "k2"]) == [None, None]
        mock_client.mget.assert_not_awaited()
        mock_client.pipeline.assert_not_called()
    finally:
        await svc.close()


def test_sqlite_batched_reads_over_500_keys_and_windows_handle_closing(tmp_path):
    """Verify >500 keys chunked SQLite reads/writes and deterministic file handle closing on success & errors."""
    db_file = tmp_path / "batch_test.sqlite3"
    entries = [(f"k:{i}", f"src:{i}", f"dst:{i}") for i in range(1150)]
    _sqlite_cache_set_many(str(db_file), "hi", entries)
    assert db_file.is_file()

    keys = [f"k:{i}" for i in range(1150)] + ["k:missing"]
    hits = _sqlite_cache_get_many(str(db_file), keys)
    assert len(hits) == 1150
    assert hits["k:0"] == "dst:0"
    assert hits["k:1149"] == "dst:1149"
    assert "k:missing" not in hits

    # Single helpers still work & close cleanly
    _sqlite_cache_set(str(db_file), "k:single", "hi", "one", "ek")
    assert _sqlite_cache_get(str(db_file), "k:single") == "ek"

    # Exception path inside SQLite helper does not leak open handle
    corrupt_db = tmp_path / "corrupt.sqlite3"
    corrupt_db.write_text("not a sqlite file", encoding="utf-8")
    assert _sqlite_cache_get_many(str(corrupt_db), ["a", "b"]) == {}
    _sqlite_cache_set_many(str(corrupt_db), "hi", [("a", "s", "t")])

    # On Windows, an open sqlite3 handle would raise PermissionError here:
    db_file.unlink()
    corrupt_db.unlink()
    assert not db_file.exists()
    assert not corrupt_db.exists()


@pytest.mark.asyncio
async def test_cache_precedence_and_tier_output_equivalence(db, tmp_path):
    """Verify Memory > Redis > SQLite precedence, SQLite->Redis backfill, and exact output equivalence."""
    db_file = tmp_path / "equiv.sqlite3"
    calls = 0

    class _MockNMT(TranslationProvider):
        name = "equiv_nmt"
        is_configured = True

        async def translate_batch(self, texts, target_lang: str, source_lang: str = "en"):
            nonlocal calls
            calls += 1
            return [f"HI({t})" for t in texts]

    settings = _test_settings(TRANSLATION_SQLITE_CACHE_PATH=str(db_file))
    active_schemes = await SchemeRepository(db).get_all_active()
    target_id = active_schemes[0].scheme_id
    req_kwargs = dict(
        target_lang="hi",
        keys=["nav.home", "nav.schemes", "app.tagline"],
        scheme_ids=[target_id],
        include_all_active_schemes=False,
        form_code="GENERAL_CITIZEN_PROFILE",
        client_key="127.0.0.1",
    )

    # 1. Cold pass -> NMT called once per chunk, populates Memory + Redis + SQLite
    svc1 = TranslationService(db=db, settings=settings, provider=_MockNMT())
    cold_res = await svc1.resolve_translations(**req_kwargs)
    cold_calls = calls
    assert cold_calls >= 1
    assert cold_res["cache_misses"] > 0 and cold_res["cache_hits"] == 0

    # 2. Redis-warm pass (clear memory LRU, keep Redis + SQLite)
    translation_service._memory_translation_cache.clear()
    svc2 = TranslationService(db=db, settings=settings, provider=_MockNMT())
    redis_res = await svc2.resolve_translations(**req_kwargs)
    assert calls == cold_calls  # No NMT call
    assert redis_res["cache_misses"] == 0 and redis_res["cache_hits"] == cold_res["cache_misses"]

    # 3. SQLite-warm pass (clear memory + Redis, keep SQLite -> must backfill Redis)
    translation_service._memory_translation_cache.clear()
    await cache_service.clear_all()
    svc3 = TranslationService(db=db, settings=settings, provider=_MockNMT())
    sqlite_res = await svc3.resolve_translations(**req_kwargs)
    assert calls == cold_calls
    assert sqlite_res["cache_misses"] == 0 and sqlite_res["cache_hits"] == cold_res["cache_misses"]

    # Output payload equivalence across Cold, Redis-warm, and SQLite-warm
    for field in ("translations", "schemes", "form"):
        assert redis_res[field] == cold_res[field]
        assert sqlite_res[field] == cold_res[field]

    # 4. Precedence check: Memory value beats Redis; Redis value beats SQLite
    key_home = translation_service._cache_key("equiv_nmt", "hi", "Home")
    await cache_service.set(key_home, "REDIS_OVERRIDE", ttl=60)
    translation_service._memory_translation_cache.clear()
    redis_prec = await TranslationService(db=db, settings=settings, provider=_MockNMT()).resolve_translations(
        target_lang="hi", keys=["nav.home"], scheme_ids=[], include_all_active_schemes=False, form_code=None, client_key="127.0.0.1"
    )
    assert redis_prec["translations"]["nav.home"] == "REDIS_OVERRIDE"

    translation_service._memory_cache_set(key_home, "MEM_OVERRIDE")
    mem_prec = await TranslationService(db=db, settings=settings, provider=_MockNMT()).resolve_translations(
        target_lang="hi", keys=["nav.home"], scheme_ids=[], include_all_active_schemes=False, form_code=None, client_key="127.0.0.1"
    )
    assert mem_prec["translations"]["nav.home"] == "MEM_OVERRIDE"

    db_file.unlink()
    assert not db_file.exists()


@pytest.mark.asyncio
async def test_selective_scheme_fetch_preserves_order_filters_active_and_avoids_full_scan(db):
    """Verify get_active_by_ids filters inactive schemes, preserves caller ordering, and avoids get_all_active."""
    repo = SchemeRepository(db)
    all_active = list(await repo.get_all_active())
    assert len(all_active) >= 2
    s1, s2 = all_active[0], all_active[1]

    # Create an INACTIVE scheme and an expired scheme inside fixture transaction (never committed)
    inactive_id = uuid.uuid4()
    expired_id = uuid.uuid4()
    db.add(
        SchemeMaster(
            scheme_id=inactive_id,
            scheme_name=f"Inactive Scheme {inactive_id.hex[:6]}",
            status="INACTIVE",
        )
    )
    db.add(
        SchemeMaster(
            scheme_id=expired_id,
            scheme_name=f"Expired Scheme {expired_id.hex[:6]}",
            status="ACTIVE",
            end_date=date.today() - timedelta(days=5),
        )
    )
    await db.flush()

    missing_id = uuid.uuid4()
    sql_statements: list[str] = []

    def _on_sql(conn, cursor, statement, parameters, context, executemany):
        sql_statements.append(statement)

    # Request [s2, inactive, s1, missing, expired, s2 (dup)] -> expects exact order [s2, s1]
    event.listen(db.bind.sync_engine, "before_cursor_execute", _on_sql)
    try:
        fetched = await repo.get_active_by_ids(
            [s2.scheme_id, inactive_id, s1.scheme_id, missing_id, expired_id, s2.scheme_id]
        )
    finally:
        event.remove(db.bind.sync_engine, "before_cursor_execute", _on_sql)

    assert [s.scheme_id for s in fetched] == [s2.scheme_id, s1.scheme_id]
    assert await repo.get_active_by_ids([]) == []
    assert any("IN (" in stmt.upper() for stmt in sql_statements)

    # Ensure TranslationService calls get_active_by_ids (never get_all_active) when scheme_ids given
    class _PassProvider(TranslationProvider):
        name = "pass"
        is_configured = True

        async def translate_batch(self, texts, target_lang: str, source_lang: str = "en"):
            return list(texts)

    with patch.object(SchemeRepository, "get_all_active", AsyncMock(side_effect=AssertionError("full scan forbidden"))):
        res = await TranslationService(db=db, settings=_test_settings(), provider=_PassProvider()).resolve_translations(
            target_lang="hi",
            keys=["nav.home"],
            scheme_ids=[s2.scheme_id, s1.scheme_id],
            include_all_active_schemes=False,
            form_code=None,
            client_key="127.0.0.1",
        )
    assert list(res["schemes"].keys()) == [str(s2.scheme_id), str(s1.scheme_id)]


@pytest.mark.asyncio
async def test_shared_http_client_reuse_mock_transport_shutdown_and_multi_loop():
    """Verify HTTP pool reuses single client per loop, preserves MockTransport, and recreates after shutdown."""
    # 1. Shared client identity reused within same event loop
    c1 = get_shared_async_client()
    c2 = get_shared_async_client()
    assert c1 is c2
    assert not c1.is_closed

    # 2. Gemini, Groq, Vision, and Google Cloud (transport=None) all reuse c1 without recreating clients
    async def _fake_post(self, url, *args, **kwargs):
        url_s = str(url)
        req = httpx.Request("POST", url_s)
        if "generativelanguage.googleapis.com" in url_s:
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "gemini ok"}]}}]}, request=req)
        if "api.groq.com" in url_s:
            return httpx.Response(200, json={"choices": [{"message": {"content": "groq ok"}}]}, request=req)
        if "translation.googleapis.com" in url_s:
            q = kwargs["json"]["q"]
            return httpx.Response(200, json={"data": {"translations": [{"translatedText": f"T:{x}"} for x in q]}}, request=req)
        raise AssertionError(f"Unexpected URL {url_s}")

    with (
        patch("app.services.rag_service.get_settings", return_value=_test_settings()),
        patch.object(httpx.AsyncClient, "post", new=_fake_post),
    ):
        assert await rag_service._call_gemini("hi", "sys") == "gemini ok"
        assert await rag_service._call_groq("hi", "sys") == "groq ok"
        assert await rag_service._extract_image_with_gemini_vision(b"img", "image/png") == "gemini ok"
        assert await rag_service._extract_image_with_groq_vision(b"img", "image/png") == "groq ok"
        g_res = await GoogleCloudTranslationProvider(api_key="test-key").translate_batch(["Hello"], "hi")
        assert g_res == ["T:Hello"]

    # Same open client remained active
    assert get_shared_async_client() is c1 and not c1.is_closed

    # 3. Injected MockTransport bypasses shared client cleanly
    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"data": {"translations": [{"translatedText": "MOCK_TX"}]}})
    )
    provider_mock = GoogleCloudTranslationProvider(api_key="test-key", transport=transport)
    assert await provider_mock.translate_batch(["Hello"], "hi") == ["MOCK_TX"]

    # 4. Lifespan shutdown closes shared client; next access recreates a fresh open client
    closed_count = await close_shared_async_clients()
    assert closed_count == 1
    assert c1.is_closed is True
    c3 = get_shared_async_client()
    assert c3 is not c1 and not c3.is_closed

    # 5. Distinct event loops get distinct clients cleanly
    def _other_loop_client() -> tuple[bool, bool]:
        async def _inner():
            oc = get_shared_async_client()
            same_as_c3 = oc is c3
            closed = oc.is_closed
            await close_shared_async_clients()
            return same_as_c3, closed

        return asyncio.run(_inner())

    same, other_closed = await asyncio.to_thread(_other_loop_client)
    assert same is False and other_closed is False


@pytest.mark.asyncio
async def test_concurrent_translations_and_fallback_semantics(tmp_path):
    """Verify concurrent translation tasks across languages preserve isolation and fallback errors cleanly."""
    class _LangAwareProvider(TranslationProvider):
        name = "lang_aware"
        is_configured = True

        async def translate_batch(self, texts, target_lang: str, source_lang: str = "en"):
            if target_lang == "ta":
                raise RuntimeError("transient provider failure")
            await asyncio.sleep(0.01)
            return [f"{target_lang}:{t}" for t in texts]

    settings = _test_settings(TRANSLATION_SQLITE_CACHE_PATH=str(tmp_path / "conc.sqlite3"))
    service = TranslationService(db=None, settings=settings, provider=_LangAwareProvider())

    results = await asyncio.gather(
        service.resolve_translations(
            target_lang="hi", keys=["nav.home", "nav.schemes"], scheme_ids=[], include_all_active_schemes=False, form_code=None, client_key="c1"
        ),
        service.resolve_translations(
            target_lang="mr", keys=["nav.home", "nav.schemes"], scheme_ids=[], include_all_active_schemes=False, form_code=None, client_key="c2"
        ),
        service.resolve_translations(
            target_lang="ta", keys=["nav.home", "nav.schemes"], scheme_ids=[], include_all_active_schemes=False, form_code=None, client_key="c3"
        ),
    )

    hi, mr, ta = results
    assert hi["translations"]["nav.home"] == "hi:Home" and hi["fallback_used"] is False
    assert mr["translations"]["nav.home"] == "mr:Home" and mr["fallback_used"] is False
    assert ta["translations"]["nav.home"] == "Home" and ta["fallback_used"] is True
    assert ta["fallback_reason"] == "provider_error"
