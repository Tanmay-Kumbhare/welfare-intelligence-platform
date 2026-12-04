"""
Redis cache service & reference-data cache contract tests.

Covers: hit, miss, TTL handling, deletion (single key + prefix), clear_all/stats,
get_or_set cache-aside behavior, graceful fallback when Redis errors, key
builders / invalidation hooks, and payload identity between cached and DB-backed
API reads (using isolated Redis DB 15 and isolated test DB via conftest.py).
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient

from app.cache import (
    RedisCacheService,
    cache,
    citizen_facts_key,
    citizen_key,
    eligibility_result_key,
    form_active_key,
    forms_list_key,
    invalidate_citizen,
    invalidate_citizen_facts,
    invalidate_form,
    invalidate_schemes,
    scheme_detail_key,
    scheme_rules_key,
    schemes_all_key,
)
from app.schemas.scheme import SchemeDetailResponse


async def _reset_cache_service(target: RedisCacheService) -> None:
    try:
        await target.clear_all()
    finally:
        target._hits = 0
        target._misses = 0
        target._errors = 0
        await target.close()


def _run_cache_op(coro_fn, target: RedisCacheService = cache):
    async def _runner():
        try:
            return await coro_fn()
        finally:
            await target.close()

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(_runner())
    finally:
        loop.close()


@pytest.fixture(autouse=True)
def clean_redis_cache():
    _run_cache_op(lambda: _reset_cache_service(cache))
    yield
    _run_cache_op(lambda: _reset_cache_service(cache))


# ----------------------------------------------------------------------
# Unit / Contract tests: RedisCacheService
# ----------------------------------------------------------------------


class TestRedisCacheServiceContract:
    def test_miss_then_hit(self):
        c = RedisCacheService()

        async def _check():
            key = f"vidyasetu:test:miss_hit:{uuid.uuid4().hex}"
            assert await c.get(key) is None  # miss
            assert await c.set(key, {"a": 1}, ttl=60) is True
            assert await c.get(key) == {"a": 1}  # hit
            stats = await c.stats()
            assert stats["hits"] == 1 and stats["misses"] == 1

        _run_cache_op(_check, c)

    def test_non_positive_ttl_and_get_or_set(self):
        c = RedisCacheService()

        async def _check():
            key_zero = f"vidyasetu:test:ttl0:{uuid.uuid4().hex}"
            assert await c.set(key_zero, "v", ttl=0) is False
            assert await c.get(key_zero) is None

            key_aside = f"vidyasetu:test:aside:{uuid.uuid4().hex}"
            calls = 0

            async def _fetch():
                nonlocal calls
                calls += 1
                return {"loaded": True}

            first = await c.get_or_set(key_aside, _fetch, ttl=60)
            second = await c.get_or_set(key_aside, _fetch, ttl=60)
            assert first == {"loaded": True}
            assert second == {"loaded": True}
            assert calls == 1

        _run_cache_op(_check, c)

    def test_delete_single_key(self):
        c = RedisCacheService()

        async def _check():
            prefix = f"vidyasetu:test:del:{uuid.uuid4().hex}"
            ka, kb = f"{prefix}:a", f"{prefix}:b"
            await c.set(ka, 1, ttl=60)
            await c.set(kb, 2, ttl=60)
            assert await c.delete(ka) is True
            assert await c.get(ka) is None
            assert await c.get(kb) == 2

        _run_cache_op(_check, c)

    def test_delete_prefix_and_clear_all(self):
        c = RedisCacheService()

        async def _check():
            ns = uuid.uuid4().hex
            p_schemes = f"vidyasetu:test:{ns}:schemes:"
            p_forms = f"vidyasetu:test:{ns}:forms:"
            await c.set(f"{p_schemes}all", 1, ttl=60)
            await c.set(f"{p_schemes}detail", 2, ttl=60)
            await c.set(f"{p_forms}active", 3, ttl=60)

            removed = await c.delete_prefix(p_schemes)
            assert removed == 2
            assert await c.get(f"{p_schemes}all") is None
            assert await c.get(f"{p_schemes}detail") is None
            assert await c.get(f"{p_forms}active") == 3

            cleared = await c.clear_all()
            assert cleared >= 1
            assert (await c.stats())["entries"] == 0

        _run_cache_op(_check, c)

    def test_disabled_cache_never_stores(self, monkeypatch):
        c = RedisCacheService()

        async def _check():
            key = f"vidyasetu:test:disabled:{uuid.uuid4().hex}"
            monkeypatch.setattr(type(c), "enabled", property(lambda self: False))
            assert await c.set(key, "v", ttl=60) is False
            assert await c.get(key) is None

        _run_cache_op(_check, c)

    def test_graceful_fallback_on_redis_error(self, monkeypatch):
        """A broken Redis client must degrade cleanly, never raise."""
        c = RedisCacheService()

        class BrokenClient:
            async def get(self, key):
                raise ConnectionError("redis down")

            async def set(self, key, value, ex=None):
                raise ConnectionError("redis down")

            async def delete(self, *keys):
                raise ConnectionError("redis down")

            def scan_iter(self, match=None):
                raise ConnectionError("redis down")

        async def _broken_get_client():
            return BrokenClient()

        monkeypatch.setattr(c, "get_client", _broken_get_client)

        async def _check():
            assert await c.get("vidyasetu:test:k") is None
            assert await c.set("vidyasetu:test:k", {"v": 1}, ttl=60) is False
            assert await c.delete("vidyasetu:test:k") is False
            assert await c.delete_prefix("vidyasetu:test:") == 0
            assert c._errors == 4

        _run_cache_op(_check, c)


# ----------------------------------------------------------------------
# Key builders + shared invalidation helpers
# ----------------------------------------------------------------------


class TestKeysAndInvalidationHelpers:
    def test_key_builders(self):
        sid = uuid.uuid4()
        cid = uuid.uuid4()
        assert schemes_all_key() == "vidyasetu:schemes:list"
        assert scheme_detail_key(sid) == f"vidyasetu:schemes:{sid}"
        assert scheme_rules_key(sid) == f"vidyasetu:schemes:rules:{sid}"
        assert form_active_key("GENERAL") == "vidyasetu:forms:GENERAL"
        assert forms_list_key() == "vidyasetu:forms:list:all"
        assert citizen_key(cid) == f"vidyasetu:citizens:{cid}"
        assert citizen_facts_key(cid) == f"vidyasetu:citizen_facts:{cid}"
        assert eligibility_result_key(cid, 2) == f"vidyasetu:eligibility:{cid}:2"

    def test_invalidate_schemes_prefix(self):
        async def _check():
            await cache.set(schemes_all_key(), [{"x": 1}], ttl=60)
            await cache.set(scheme_detail_key("abc"), {"x": 1}, ttl=60)
            await cache.set(form_active_key("F"), {"x": 1}, ttl=60)

            assert await invalidate_schemes() == 2
            assert await cache.get(schemes_all_key()) is None
            assert await cache.get(scheme_detail_key("abc")) is None
            assert await cache.get(form_active_key("F")) == {"x": 1}

        _run_cache_op(_check)

    def test_invalidate_form_and_citizen(self):
        async def _check():
            cid = uuid.uuid4()
            await cache.set(form_active_key("F"), {"x": 1}, ttl=60)
            await cache.set(forms_list_key(), [{"x": 1}], ttl=60)
            await cache.set(schemes_all_key(), [{"x": 1}], ttl=60)

            assert await invalidate_form("F") == 2
            assert await cache.get(form_active_key("F")) is None
            assert await cache.get(forms_list_key()) is None
            assert await cache.get(schemes_all_key()) == [{"x": 1}]

            await cache.set(citizen_key(cid), {"c": 1}, ttl=60)
            await cache.set(citizen_facts_key(cid), {"age": "30"}, ttl=60)
            await cache.set(eligibility_result_key(cid), [{"ok": True}], ttl=60)
            assert await invalidate_citizen_facts(cid) == 1
            await cache.set(citizen_facts_key(cid), {"age": "30"}, ttl=60)
            assert await invalidate_citizen(cid) == 3
            assert await cache.get(citizen_key(cid)) is None
            assert await cache.get(citizen_facts_key(cid)) is None
            assert await cache.get(eligibility_result_key(cid)) is None

        _run_cache_op(_check)


# ----------------------------------------------------------------------
# Integration: services use Redis cache and fall back cleanly when disabled
# ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def client():
    from app.main import app

    with TestClient(app) as c:
        yield c


class TestServiceCacheIntegration:
    def test_scheme_list_hit_after_first_call(self, client):
        r1 = client.get("/api/v1/schemes/")
        assert r1.status_code == 200
        assert cache._misses >= 1

        r2 = client.get("/api/v1/schemes/")
        assert r2.status_code == 200
        assert r2.json() == r1.json()
        stats = _run_cache_op(cache.stats)
        assert stats["hits"] >= 1
        assert schemes_all_key() in stats["keys"]

    def test_scheme_detail_hit_and_identity(self, client):
        list_payload = client.get("/api/v1/schemes/").json()
        assert list_payload, "seeded schemes must exist for this test"
        scheme_id = list_payload[0]["scheme_id"]

        r1 = client.get(f"/api/v1/schemes/{scheme_id}")
        assert r1.status_code == 200
        detail_cached = r1.json()

        r2 = client.get(f"/api/v1/schemes/{scheme_id}")
        assert r2.json() == detail_cached
        stats = _run_cache_op(cache.stats)
        assert scheme_detail_key(scheme_id) in stats["keys"]

        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from sqlalchemy.pool import NullPool

        from app.config import get_settings
        from app.repositories.scheme_repository import SchemeRepository

        async def _fresh():
            engine = create_async_engine(
                get_settings().DATABASE_URL, poolclass=NullPool
            )
            try:
                session_factory = async_sessionmaker(engine, expire_on_commit=False)
                async with session_factory() as session:
                    scheme = await SchemeRepository(session).get_by_id(scheme_id)
                    return SchemeDetailResponse.model_validate(scheme).model_dump(
                        mode="json"
                    )
            finally:
                await engine.dispose()

        assert detail_cached == _run_cache_op(_fresh)

    def test_form_active_hit(self, client):
        r1 = client.get("/api/v1/forms/GENERAL_CITIZEN_PROFILE")
        assert r1.status_code == 200
        payload = r1.json()

        r2 = client.get("/api/v1/forms/GENERAL_CITIZEN_PROFILE")
        assert r2.json() == payload
        stats = _run_cache_op(cache.stats)
        assert form_active_key("GENERAL_CITIZEN_PROFILE") in stats["keys"]

    def test_invalidation_helper_clears_scheme_cache(self, client):
        first = client.get("/api/v1/schemes/").json()
        assert schemes_all_key() in _run_cache_op(cache.stats)["keys"]

        _run_cache_op(invalidate_schemes)
        assert _run_cache_op(lambda: cache.get(schemes_all_key())) is None

        second = client.get("/api/v1/schemes/").json()
        assert second == first

    def test_disabled_cache_falls_through_to_db(self, client, monkeypatch):
        monkeypatch.setattr(type(cache), "enabled", property(lambda self: False))
        r = client.get("/api/v1/schemes/")
        assert r.status_code == 200
        assert _run_cache_op(cache.stats)["entries"] == 0
        assert r.json(), "DB fallback must still serve data"
