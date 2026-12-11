"""Phase 4C P2-A — Redis Cache Reliability, Concurrency, Stampede, Epoch & Outage Tests.

Runs strictly against isolated local PostgreSQL `vidyasetu_test` and Redis DB 15.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
import redis.asyncio as aioredis
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel
from sqlalchemy import event

from app.cache import (
    ADMIN_STATS_CACHE_TTL_SECONDS,
    KEY_ADMIN_STATS_EPOCH,
    KEY_SCHEMES_EPOCH,
    RedisCacheService,
    admin_stats_key,
    cache,
    invalidate_admin_stats,
    invalidate_schemes,
    recommendations_key,
    schemes_all_key,
)
from app.config import get_settings
from app.database import engine as app_engine
from app.main import app
from app.services.admin_audit_service import AdminAuditService
from tests.test_recommendations_cache import _cleanup_entities, _seed_two_citizens_and_admin


def _reset_counters(target: RedisCacheService) -> None:
    target._hits = 0
    target._misses = 0
    target._sets = 0
    target._errors = 0
    target._pool_exhaustions = 0
    target._invalidations = 0
    target._stale_write_skips = 0
    target._lock_acquires = 0
    target._lock_contentions = 0
    target._lock_timeouts = 0
    target._circuit_open_bypasses = 0
    target._outage_until = 0.0


async def _reset_cache() -> None:
    try:
        await cache.clear_all()
        client = await cache.get_client()
        if client is not None:
            # Clean any leftover epoch/lock keys cleanly across test DB 15
            async for k in client.scan_iter(match="vidyasetu:*"):
                await client.delete(k)
    finally:
        _reset_counters(cache)
        await cache.close()


@pytest_asyncio.fixture(autouse=True)
async def _clean_redis_each_test():
    await _reset_cache()
    yield
    await _reset_cache()


class _SampleEnum(str, Enum):
    ELIGIBLE = "ELIGIBLE"


class _SampleModel(BaseModel):
    uid: uuid.UUID
    score: Decimal
    when: datetime
    outcome: _SampleEnum


@pytest.mark.asyncio
async def test_serialization_observability_and_safe_health_diagnostics():
    """Verify JSON round-trip for rich types, counters, and zero credential exposure in /health."""
    key = f"vidyasetu:test:serial:{uuid.uuid4().hex}"
    uid = uuid.uuid4()
    now = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)
    model = _SampleModel(uid=uid, score=Decimal("92.5"), when=now, outcome=_SampleEnum.ELIGIBLE)

    assert await cache.get(key) is None
    assert await cache.set(key, model, ttl=60) is True
    loaded = await cache.get(key)
    assert loaded == {
        "uid": str(uid),
        "score": "92.5",
        "when": "2026-12-05T08:00:00Z",
        "outcome": "ELIGIBLE",
    }

    raw_key = f"vidyasetu:test:raw:{uuid.uuid4().hex}"
    assert await cache.set(
        raw_key,
        {"uid": uid, "score": Decimal("92.5"), "when": now, "outcome": _SampleEnum.ELIGIBLE},
        ttl=60,
    ) is True
    assert await cache.get(raw_key) == {
        "uid": str(uid),
        "score": 92.5,
        "when": now.isoformat(),
        "outcome": "ELIGIBLE",
    }

    stats = await cache.stats()
    assert stats["hits"] == 2
    assert stats["misses"] == 1
    assert stats["sets"] == 2
    assert stats["errors"] == 0
    assert stats["circuit_open"] is False

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["cache"]["redis_status"] == "connected"
    assert body["cache"]["redis_db"] == "15"
    assert "hits" in body["cache"] and "sets" in body["cache"]
    assert "redis://" not in str(body)


@pytest.mark.asyncio
async def test_cold_client_init_concurrency_creates_single_pool():
    """Concurrent cold get_client() calls share one ConnectionPool via per-loop async lock."""
    svc = RedisCacheService()
    creations = 0
    orig = aioredis.ConnectionPool.from_url

    def spy_from_url(*args, **kwargs):
        nonlocal creations
        creations += 1
        return orig(*args, **kwargs)

    try:
        with patch.object(aioredis.ConnectionPool, "from_url", side_effect=spy_from_url):
            clients = await asyncio.gather(*[svc.get_client() for _ in range(12)])
        assert creations == 1
        assert all(c is clients[0] for c in clients if c is not None)
    finally:
        await svc.close()


@pytest.mark.asyncio
async def test_same_citizen_and_different_citizen_concurrent_recommendations():
    """Verify stampede coalescing for same citizen and strict isolation across different citizens."""
    seeded = await _seed_two_citizens_and_admin()
    cit_a = seeded["cit_a_id"]
    cit_b = seeded["cit_b_id"]
    headers_a = seeded["headers_a"]
    headers_b = seeded["headers_b"]

    sql_count = 0

    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        nonlocal sql_count
        sql_count += 1

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_eval_a = await client.post(f"/api/v1/eligibility/evaluate/{cit_a}", headers=headers_a)
            r_eval_b = await client.post(f"/api/v1/eligibility/evaluate/{cit_b}", headers=headers_b)
            assert r_eval_a.status_code == 200
            assert r_eval_b.status_code == 200

            await _reset_cache()
            sql_count = 0
            event.listen(app_engine.sync_engine, "before_cursor_execute", _count_sql)
            try:
                # 10 simultaneous cold requests for Citizen A
                res_a = await asyncio.gather(
                    *[client.get(f"/api/v1/recommendations/{cit_a}", headers=headers_a) for _ in range(10)]
                )
            finally:
                event.remove(app_engine.sync_engine, "before_cursor_execute", _count_sql)

            assert all(r.status_code == 200 for r in res_a)
            first_json = res_a[0].json()
            assert all(r.json() == first_json for r in res_a)
            assert all(r.json()["citizen_id"] == str(cit_a) for r in res_a)
            # Only 1 full recomputation; 9 concurrent callers coalesced onto Redis hit
            assert cache._lock_acquires == 1
            assert cache._lock_contentions == 9
            assert cache._hits >= 9
            # Without coalescing, 10 requests ran ~90 SQL queries; with coalescing + fingerprint checks <= 40
            assert sql_count <= 45

            # Concurrent cross-citizen requests preserve strict data & auth isolation
            cross_res = await asyncio.gather(
                client.get(f"/api/v1/recommendations/{cit_a}", headers=headers_a),
                client.get(f"/api/v1/recommendations/{cit_b}", headers=headers_b),
                client.get(f"/api/v1/recommendations/{cit_a}", headers=headers_b),
                client.get(f"/api/v1/recommendations/{cit_b}", headers=headers_a),
            )
            assert cross_res[0].status_code == 200 and cross_res[0].json()["citizen_id"] == str(cit_a)
            assert cross_res[1].status_code == 200 and cross_res[1].json()["citizen_id"] == str(cit_b)
            assert cross_res[2].status_code == 403
            assert cross_res[3].status_code == 403
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a, cit_b],
            user_ids=[seeded["user_a_id"], seeded["user_b_id"], seeded["admin_id"]],
        )


@pytest.mark.asyncio
async def test_admin_stats_concurrent_stampede_protection():
    """10 concurrent GET /admin/stats cold misses execute stats SQL batch only ONCE."""
    seeded = await _seed_two_citizens_and_admin()
    headers_admin = seeded["headers_admin"]
    sql_count = 0

    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        nonlocal sql_count
        sql_count += 1

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            event.listen(app_engine.sync_engine, "before_cursor_execute", _count_sql)
            try:
                resps = await asyncio.gather(
                    *[client.get("/api/v1/admin/stats", headers=headers_admin) for _ in range(10)]
                )
            finally:
                event.remove(app_engine.sync_engine, "before_cursor_execute", _count_sql)

        assert all(r.status_code == 200 for r in resps)
        baseline_payload = resps[0].json()
        assert all(r.json() == baseline_payload for r in resps)
        assert cache._lock_acquires == 1
        assert cache._lock_contentions == 9
        assert cache._hits == 9
        # 10 auth session queries + 3 stats queries from leader = 13 SQL statements total
        assert sql_count == 13
    finally:
        await _cleanup_entities(
            citizen_ids=[seeded["cit_a_id"], seeded["cit_b_id"]],
            user_ids=[seeded["user_a_id"], seeded["user_b_id"], seeded["admin_id"]],
        )


@pytest.mark.asyncio
async def test_cross_worker_distributed_lock_and_safe_release():
    """
    Two separate RedisCacheService instances (simulating two application workers)
    coordinate via Redis NX/PX lock and Lua CAS release without deleting another owner's lock.
    """
    w1 = RedisCacheService()
    w2 = RedisCacheService()
    key = f"vidyasetu:test:multiworker:{uuid.uuid4().hex}"
    compute_calls = 0

    try:
        started_w1 = asyncio.Event()
        proceed_w1 = asyncio.Event()

        async def _compute_w1():
            nonlocal compute_calls
            compute_calls += 1
            started_w1.set()
            await proceed_w1.wait()
            return {"worker": 1, "value": 42}

        async def _compute_w2():
            nonlocal compute_calls
            compute_calls += 1
            return {"worker": 2, "value": 99}

        t1 = asyncio.create_task(w1.singleflight_get_or_set(key, _compute_w1, ttl=30))
        await started_w1.wait()

        t2 = asyncio.create_task(
            w2.singleflight_get_or_set(key, _compute_w2, ttl=30, wait_timeout_ms=1000)
        )
        await asyncio.sleep(0.05)
        proceed_w1.set()

        r1, r2 = await asyncio.gather(t1, t2)
        assert r1 == {"worker": 1, "value": 42}
        assert r2 == {"worker": 1, "value": 42}
        assert compute_calls == 1
        assert w1._lock_acquires == 1
        assert w2._lock_contentions >= 1

        # Safe Lua release: wrong owner token cannot delete another worker's active lock
        lock_key = f"vidyasetu:test:cas:{uuid.uuid4().hex}"
        tok_a = await w1.acquire_lock(lock_key, lock_ttl_ms=5000)
        assert tok_a is not None
        assert await w2.release_lock(lock_key, "wrong-stale-token") is False
        assert await w1.release_lock(lock_key, tok_a) is True
    finally:
        await w1.delete(key)
        await w1.close()
        await w2.close()


@pytest.mark.asyncio
async def test_lock_timeout_degrades_gracefully_and_ttl_expiry_recomputes():
    """Stalled distributed lock times out cleanly without failing; TTL=1s expires and recomputes."""
    key = f"vidyasetu:test:timeout:{uuid.uuid4().hex}"
    client = await cache.get_client()
    assert client is not None
    # Hold distributed lock externally without populating cache
    await client.set(f"vidyasetu:lock:{key}", "stalled-worker", px=2000)

    calls = 0

    async def _compute():
        nonlocal calls
        calls += 1
        return {"fresh": calls}

    res = await cache.singleflight_get_or_set(key, _compute, ttl=1, wait_timeout_ms=80)
    assert res == {"fresh": 1}
    assert cache._lock_timeouts == 1

    # Clear lock and store short-TTL entry -> wait for TTL expiry -> verify recompute
    await client.delete(f"vidyasetu:lock:{key}")
    res2 = await cache.singleflight_get_or_set(key, _compute, ttl=1)
    assert res2 == {"fresh": 2}
    res_hit = await cache.singleflight_get_or_set(key, _compute, ttl=1)
    assert res_hit == {"fresh": 2}
    assert calls == 2

    await asyncio.sleep(1.15)
    res_after_ttl = await cache.singleflight_get_or_set(key, _compute, ttl=30)
    assert res_after_ttl == {"fresh": 3}
    assert calls == 3


@pytest.mark.asyncio
async def test_admin_stats_epoch_prevents_stale_writeback_on_concurrent_mutation():
    """
    If a read misses Redis before a mutation commits + bumps epoch, the slow reader's
    older snapshot is atomically rejected by `set_if_epoch` and never pollutes Redis.
    """
    stats_key = admin_stats_key()
    epoch_before = await cache.get_epoch(KEY_ADMIN_STATS_EPOCH)
    assert epoch_before == "0"

    # Concurrent mutation commits & invalidates admin stats (bumping epoch to "1")
    await invalidate_admin_stats()
    assert cache._invalidations >= 1

    stale_payload = {"cache_version": "v1", "payload": {"counts": {"users": 1}}}
    wrote = await cache.set_if_epoch(
        stats_key,
        stale_payload,
        ttl=ADMIN_STATS_CACHE_TTL_SECONDS,
        expected_epochs=[(KEY_ADMIN_STATS_EPOCH, epoch_before)],
    )
    assert wrote is False
    assert cache._stale_write_skips == 1
    assert await cache.get(stats_key) is None


@pytest.mark.asyncio
async def test_post_commit_scheme_invalidation_and_rollback_safety():
    """
    Failed scheme update transaction must NOT evict cached schemes; committed scheme
    update MUST evict schemes cache + advance KEY_SCHEMES_EPOCH after commit.
    """
    seeded = await _seed_two_citizens_and_admin()
    headers_admin = seeded["headers_admin"]
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_list = await client.get("/api/v1/schemes/")
            assert r_list.status_code == 200
            schemes = r_list.json()
            assert schemes
            target_id = schemes[0]["scheme_id"]
            assert await cache.get(schemes_all_key()) is not None

            # Force DB/audit failure inside PATCH /admin/schemes/{id} -> rollback -> cache untouched
            with patch.object(
                AdminAuditService,
                "record",
                new=AsyncMock(side_effect=RuntimeError("simulated audit failure")),
            ):
                with pytest.raises(RuntimeError, match="simulated audit failure"):
                    await client.patch(
                        f"/api/v1/admin/schemes/{target_id}",
                        headers=headers_admin,
                        json={"description": "Should rollback"},
                    )

            assert await cache.get(schemes_all_key()) is not None
            assert await cache.get_epoch(KEY_SCHEMES_EPOCH) == "0"

            # Valid update commits -> post-commit invalidation evicts scheme cache & bumps epoch
            orig_desc = schemes[0].get("description")
            r_ok = await client.patch(
                f"/api/v1/admin/schemes/{target_id}",
                headers=headers_admin,
                json={"description": "Committed P2-A description"},
            )
            assert r_ok.status_code == 200
            assert await cache.get(schemes_all_key()) is None
            assert int(await cache.get_epoch(KEY_SCHEMES_EPOCH)) >= 1

            # Restore original description cleanly
            await client.patch(
                f"/api/v1/admin/schemes/{target_id}",
                headers=headers_admin,
                json={"description": orig_desc or "Restored description"},
            )
    finally:
        await _cleanup_entities(
            citizen_ids=[seeded["cit_a_id"], seeded["cit_b_id"]],
            user_ids=[seeded["user_a_id"], seeded["user_b_id"], seeded["admin_id"]],
        )


@pytest.mark.asyncio
async def test_redis_outage_circuit_breaker_fallback_and_recovery():
    """
    Redis transport outages trip a bounded cooldown (fast bypass without stacked timeouts),
    endpoints fall back cleanly to PostgreSQL, and recovery restores caching automatically.
    """
    seeded = await _seed_two_citizens_and_admin()
    headers_admin = seeded["headers_admin"]
    svc = RedisCacheService(outage_cooldown_seconds=0.15)
    key = f"vidyasetu:test:recover:{uuid.uuid4().hex}"

    try:
        # 1. Unreachable port -> first error opens circuit -> subsequent ops fast-bypass (<50ms)
        with patch.object(RedisCacheService, "redis_url", new="redis://127.0.0.1:6399/15"):
            assert await svc.get(key) is None
            assert svc._errors == 1
            assert svc._is_circuit_open() is True

            t0 = time.perf_counter()
            for _ in range(5):
                assert await svc.get(key) is None
                assert await svc.set(key, {"ok": True}, ttl=30) is False
            elapsed_ms = (time.perf_counter() - t0) * 1000
            assert elapsed_ms < 50.0
            assert svc._errors == 1
            assert svc._circuit_open_bypasses >= 10

        # 2. Redis recovers after cooldown -> automatic recovery & caching resumes
        await asyncio.sleep(0.18)
        assert await svc.set(key, {"recovered": True}, ttl=30) is True
        assert await svc.get(key) == {"recovered": True}
        assert svc._is_circuit_open() is False

        # 3. End-to-end API route falls back to PostgreSQL cleanly during Redis outage
        with patch.object(RedisCacheService, "redis_url", new="redis://127.0.0.1:6399/15"):
            await cache.close()
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r_stats = await client.get("/api/v1/admin/stats", headers=headers_admin)
            assert r_stats.status_code == 200
            assert "counts" in r_stats.json()
    finally:
        await svc.delete(key)
        await svc.close()
        await cache.close()
        await _cleanup_entities(
            citizen_ids=[seeded["cit_a_id"], seeded["cit_b_id"]],
            user_ids=[seeded["user_a_id"], seeded["user_b_id"], seeded["admin_id"]],
        )


@pytest.mark.asyncio
async def test_redis_pool_configurable_sizing_and_exhaustion_does_not_trip_circuit_breaker(monkeypatch):
    """
    Pool defaults use BlockingConnectionPool(max_connections=64, timeout=0.25s).
    Local pool saturation (MaxConnectionsError or BlockingConnectionPool timeout)
    increments `pool_exhaustions` and falls back cleanly WITHOUT tripping `_outage_until`.
    """
    from redis.exceptions import ConnectionError as RedisConnectionError, MaxConnectionsError

    svc_default = RedisCacheService()
    try:
        client = await svc_default.get_client()
        assert client is not None
        assert isinstance(svc_default._pool, aioredis.BlockingConnectionPool)
        assert svc_default._pool.max_connections == get_settings().REDIS_POOL_MAX_CONNECTIONS
        assert svc_default._pool.max_connections >= 50
        health = await svc_default.health()
        assert health["pool_type"] == "BlockingConnectionPool"
        assert health["pool_max_connections"] == svc_default._pool.max_connections
        assert health["pool_exhaustions"] == 0
    finally:
        await svc_default.close()

    # Simulate direct MaxConnectionsError and BlockingConnectionPool timeout errors
    svc_sat = RedisCacheService(outage_cooldown_seconds=2.0)
    svc_sat._handle_redis_error("GET", MaxConnectionsError("Too many connections"), key="k1")
    svc_sat._handle_redis_error("GET", RedisConnectionError("No connection available."), key="k2")
    assert svc_sat._pool_exhaustions == 2
    assert svc_sat._errors == 2
    assert svc_sat._is_circuit_open() is False
    assert svc_sat._circuit_open_bypasses == 0

    # Real BlockingConnectionPool saturation (max_connections=1, timeout=0.05s) while busy
    monkeypatch.setenv("REDIS_POOL_MAX_CONNECTIONS", "1")
    monkeypatch.setenv("REDIS_POOL_BLOCKING", "true")
    monkeypatch.setenv("REDIS_POOL_TIMEOUT_SECONDS", "0.05")
    get_settings.cache_clear()
    svc_tiny = RedisCacheService(outage_cooldown_seconds=2.0)
    key = f"vidyasetu:test:pool_sat:{uuid.uuid4().hex}"
    held_conn = None
    try:
        tiny_client = await svc_tiny.get_client()
        assert tiny_client is not None
        assert tiny_client.connection_pool.max_connections == 1
        assert await svc_tiny.set(key, {"ok": True}, ttl=30) is True

        # Hold the single connection checked out so concurrent get() hits pool timeout
        held_conn = await tiny_client.connection_pool.get_connection()
        assert await svc_tiny.get(key) is None
        assert svc_tiny._pool_exhaustions == 1
        assert svc_tiny._is_circuit_open() is False
        assert svc_tiny._circuit_open_bypasses == 0

        # Release connection -> immediate recovery without waiting for outage cooldown
        await tiny_client.connection_pool.release(held_conn)
        held_conn = None
        assert await svc_tiny.get(key) == {"ok": True}
        assert svc_tiny._circuit_open_bypasses == 0
    finally:
        if held_conn is not None and svc_tiny._pool is not None:
            await svc_tiny._pool.release(held_conn)
        await svc_tiny.delete(key)
        await svc_tiny.close()
        monkeypatch.delenv("REDIS_POOL_MAX_CONNECTIONS", raising=False)
        monkeypatch.delenv("REDIS_POOL_BLOCKING", raising=False)
        monkeypatch.delenv("REDIS_POOL_TIMEOUT_SECONDS", raising=False)
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_high_concurrency_10_25_50_requests_stampede_and_recommendations_zero_pool_errors():
    """
    Validate 10, 25, and 50 concurrent requests on /admin/stats stampede and
    concurrent /recommendations/{id} misses complete cleanly with zero pool exhaustions,
    zero circuit-open bypasses, and strict citizen isolation.
    """
    seeded = await _seed_two_citizens_and_admin()
    cit_a = seeded["cit_a_id"]
    cit_b = seeded["cit_b_id"]
    headers_a = seeded["headers_a"]
    headers_b = seeded["headers_b"]
    headers_admin = seeded["headers_admin"]

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a}", headers=headers_a)).status_code == 200
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_b}", headers=headers_b)).status_code == 200

            for conc in (10, 25, 50):
                await _reset_cache()
                resps = await asyncio.gather(
                    *[client.get("/api/v1/admin/stats", headers=headers_admin) for _ in range(conc)]
                )
                assert all(r.status_code == 200 for r in resps)
                first = resps[0].json()
                assert all(r.json() == first for r in resps)
                assert cache._errors == 0
                assert cache._pool_exhaustions == 0
                assert cache._circuit_open_bypasses == 0
                assert cache._lock_acquires == 1
                assert cache._hits == conc - 1
                assert cache._lock_contentions >= 1

            # 50 concurrent recommendations cold misses split across Citizen A and Citizen B
            await _reset_cache()
            reqs = [
                client.get(
                    f"/api/v1/recommendations/{cit_a if i % 2 == 0 else cit_b}",
                    headers=headers_a if i % 2 == 0 else headers_b,
                )
                for i in range(50)
            ]
            rec_resps = await asyncio.gather(*reqs)
            assert all(r.status_code == 200 for r in rec_resps)
            for idx, r in enumerate(rec_resps):
                expected_cid = str(cit_a if idx % 2 == 0 else cit_b)
                assert r.json()["citizen_id"] == expected_cid
            assert cache._errors == 0
            assert cache._pool_exhaustions == 0
            assert cache._circuit_open_bypasses == 0
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a, cit_b],
            user_ids=[seeded["user_a_id"], seeded["user_b_id"], seeded["admin_id"]],
        )
