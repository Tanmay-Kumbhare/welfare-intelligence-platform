"""Phase 4C P2-C3 — Database Connection Lifecycle, Early Release, Implicit Auth Writes & Pool Metrics Tests.

Runs strictly against isolated local PostgreSQL `vidyasetu_test` and Redis DB 15.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select, update as sa_update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.auth.session import hash_session_token
from app.cache import cache, recommendations_key
from app.config import get_settings
from app.database import (
    engine as app_engine,
    get_db,
    get_db_pool_stats,
    reset_db_pool_metrics,
)
from app.main import app
from app.models import CitizenMaster, UserSession
from tests.test_recommendations_cache import _cleanup_entities, _reset_cache, _seed_two_citizens_and_admin

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


@pytest_asyncio.fixture(autouse=True)
async def _clean_redis_and_metrics():
    await _reset_cache()
    reset_db_pool_metrics()
    yield
    await _reset_cache()
    reset_db_pool_metrics()


@pytest.mark.asyncio
async def test_read_only_requests_skip_commit_while_write_requests_and_health_track_metrics():
    """
    1. Clean read-only GET requests skip PostgreSQL COMMIT and increment `read_commits_skipped`.
    2. Write requests (`PUT /citizens/{id}`, `POST /eligibility/evaluate/{id}`) execute COMMIT
       and increment `write_commits`.
    3. `/health` exposes safe, non-secret DB pool and lifecycle metrics.
    """
    env = await _seed_two_citizens_and_admin()
    cit_a = env["cit_a_id"]
    headers_a = env["headers_a"]
    headers_admin = env["headers_admin"]

    commit_count = 0

    def _on_commit(conn):
        nonlocal commit_count
        commit_count += 1

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # First run evaluate so recommendations exist, and warm caches
            r_eval = await client.post(f"/api/v1/eligibility/evaluate/{cit_a}", headers=headers_a)
            assert r_eval.status_code == 200
            assert (await client.get(f"/api/v1/recommendations/{cit_a}", headers=headers_a)).status_code == 200
            assert (await client.get("/api/v1/admin/stats", headers=headers_admin)).status_code == 200
            assert (await client.get(f"/api/v1/citizens/{cit_a}", headers=headers_a)).status_code == 200

            reset_db_pool_metrics()
            commit_count = 0
            event.listen(app_engine.sync_engine, "commit", _on_commit)
            try:
                for method, path, hdr in (
                    ("GET", "/api/v1/auth/me", headers_a),
                    ("GET", f"/api/v1/citizens/{cit_a}", headers_a),
                    ("GET", f"/api/v1/recommendations/{cit_a}", headers_a),
                    ("GET", "/api/v1/admin/stats", headers_admin),
                    ("GET", "/api/v1/admin/rule-candidates", headers_admin),
                    ("GET", f"/api/v1/documents/requirements/{cit_a}", headers_a),
                ):
                    resp = await client.request(method, path, headers=hdr)
                    assert resp.status_code == 200
            finally:
                event.remove(app_engine.sync_engine, "commit", _on_commit)

            assert commit_count == 0
            stats_after_reads = get_db_pool_stats()
            assert stats_after_reads["read_commits_skipped"] == 6
            assert stats_after_reads["write_commits"] == 0
            assert stats_after_reads["rollbacks"] == 0

            # Now perform genuine writes -> must commit and increment write_commits
            event.listen(app_engine.sync_engine, "commit", _on_commit)
            try:
                r_upd = await client.put(
                    f"/api/v1/citizens/{cit_a}",
                    json={"full_name": "P Two C Three Verified"},
                    headers=headers_a,
                )
                assert r_upd.status_code == 200
                r_eval2 = await client.post(f"/api/v1/eligibility/evaluate/{cit_a}", headers=headers_a)
                assert r_eval2.status_code == 200
            finally:
                event.remove(app_engine.sync_engine, "commit", _on_commit)

            assert commit_count == 2
            stats_after_writes = get_db_pool_stats()
            assert stats_after_writes["write_commits"] == 2

            # /health includes safe DB pool & lifecycle diagnostics without secrets
            r_health = await client.get("/health")
            assert r_health.status_code == 200
            body = r_health.json()
            assert "database" in body
            db_info = body["database"]
            for key in (
                "pool_type",
                "pool_size",
                "max_overflow",
                "checked_out",
                "checked_in",
                "overflow",
                "checkouts",
                "checkins",
                "checkout_wait_ms_total",
                "checkout_wait_max_ms",
                "read_commits_skipped",
                "write_commits",
                "rollbacks",
            ):
                assert key in db_info
            assert "postgresql" not in str(body).lower()
            assert "password" not in str(body).lower()
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a, env["cit_b_id"]],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_implicit_auth_writes_still_commit_token_upgrade_and_last_used():
    """
    Even on GET endpoints, implicit DB writes during authentication
    (legacy unhashed token upgrade and refresh_session_last_used >= 300s)
    mark session writes dirty and MUST be committed cleanly by `get_db()`.
    """
    env = await _seed_two_citizens_and_admin()
    user_a_id = env["user_a_id"]
    legacy_raw_token = f"legacy_raw_{user_a_id.hex}"
    expected_digest = hash_session_token(legacy_raw_token)
    stale_last_used = datetime.now(timezone.utc) - timedelta(minutes=15)

    try:
        # Insert a session row with raw unhashed token and old last_used_at
        async with _TestSession() as session:
            session.add(
                UserSession(
                    user_id=user_a_id,
                    token_hash=legacy_raw_token,
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                    last_used_at=stale_last_used,
                )
            )
            await session.commit()

        reset_db_pool_metrics()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_me = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {legacy_raw_token}"},
            )
            assert r_me.status_code == 200
            assert r_me.json()["user_id"] == str(user_a_id)

        stats = get_db_pool_stats()
        assert stats["write_commits"] == 1
        assert stats["read_commits_skipped"] == 0

        # Confirm both token_hash upgrade and refreshed last_used_at persisted in PostgreSQL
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
            assert lu > stale_last_used + timedelta(minutes=10)

            # Second request with upgraded recent session triggers NO write -> read_commits_skipped
            reset_db_pool_metrics()
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                r_me2 = await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {legacy_raw_token}"},
                )
                assert r_me2.status_code == 200
            stats2 = get_db_pool_stats()
            assert stats2["read_commits_skipped"] == 1
            assert stats2["write_commits"] == 0
    finally:
        await _cleanup_entities(
            citizen_ids=[env["cit_a_id"], env["cit_b_id"]],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_eligibility_single_citizen_query_admin_fallback_and_no_detached_errors():
    """
    1. Citizen calling POST /eligibility/evaluate/{id} loads CitizenMaster only ONCE
       (reusing require_same_citizen full_profile=True) and yields identical results.
    2. Admin calling POST /eligibility/evaluate/{id} cleanly loads CitizenMaster via fallback.
    3. Early connection commit+release does not raise DetachedInstanceError during serialization.
    """
    env = await _seed_two_citizens_and_admin()
    cit_a = env["cit_a_id"]
    sql_log: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        sql_log.append(statement)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            event.listen(app_engine.sync_engine, "before_cursor_execute", _capture)
            try:
                r_cit_eval = await client.post(
                    f"/api/v1/eligibility/evaluate/{cit_a}", headers=env["headers_a"]
                )
            finally:
                event.remove(app_engine.sync_engine, "before_cursor_execute", _capture)

            assert r_cit_eval.status_code == 200
            citizen_selects = [s for s in sql_log if "FROM tbl_citizen_master" in s]
            assert len(citizen_selects) == 1, f"Expected 1 citizen select, got {len(citizen_selects)}"

            # Admin calling evaluate uses fallback get_by_id and gets identical assessment outcomes
            r_adm_eval = await client.post(
                f"/api/v1/eligibility/evaluate/{cit_a}", headers=env["headers_admin"]
            )
            assert r_adm_eval.status_code == 200
            cit_map = {a["scheme_id"]: a["eligibility_status"] for a in r_cit_eval.json()}
            adm_map = {a["scheme_id"]: a["eligibility_status"] for a in r_adm_eval.json()}
            assert cit_map == adm_map and len(cit_map) > 0
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a, env["cit_b_id"]],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_exception_rollback_prevents_invalidation_and_closes_session():
    """
    Exception during write transaction rolls back, clears deferred cache invalidations,
    increments `rollbacks`, and closes the session cleanly.
    """
    env = await _seed_two_citizens_and_admin()
    cit_a = env["cit_a_id"]
    key_a = recommendations_key(cit_a)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a}", headers=env["headers_a"])).status_code == 200
            assert (await client.get(f"/api/v1/recommendations/{cit_a}", headers=env["headers_a"])).status_code == 200
            assert await cache.get(key_a) is not None

            reset_db_pool_metrics()
            with patch(
                "app.database.AsyncSession.commit",
                AsyncMock(side_effect=RuntimeError("forced db failure")),
            ), pytest.raises(RuntimeError, match="forced db failure"):
                await client.put(
                    f"/api/v1/citizens/{cit_a}",
                    json={"full_name": "Should Rollback"},
                    headers=env["headers_a"],
                )

            stats = get_db_pool_stats()
            assert stats["rollbacks"] == 1
            assert stats["write_commits"] == 0
            assert await cache.get(key_a) is not None

            # Confirm get_db context closes session on unhandled error directly
            gen = get_db()
            sess = await gen.__anext__()
            await sess.execute(select(CitizenMaster).limit(1))
            with pytest.raises(ValueError, match="boom"):
                await gen.athrow(ValueError("boom"))
            assert sess.in_transaction() is False
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a, env["cit_b_id"]],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_concurrent_mixed_reads_preserve_isolation_and_revocation():
    """Concurrent mixed reads preserve citizen isolation, revocation, and zero commits."""
    env = await _seed_two_citizens_and_admin()
    cit_a = env["cit_a_id"]
    cit_b = env["cit_b_id"]

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a}", headers=env["headers_a"])).status_code == 200
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_b}", headers=env["headers_b"])).status_code == 200
            assert (await client.get(f"/api/v1/recommendations/{cit_a}", headers=env["headers_a"])).status_code == 200
            assert (await client.get(f"/api/v1/recommendations/{cit_b}", headers=env["headers_b"])).status_code == 200

            reset_db_pool_metrics()
            resps = await asyncio.gather(
                *[
                    client.get(
                        f"/api/v1/recommendations/{cit_a if i % 2 == 0 else cit_b}",
                        headers=env["headers_a"] if i % 2 == 0 else env["headers_b"],
                    )
                    for i in range(20)
                ]
            )
            assert all(r.status_code == 200 for r in resps)
            for idx, r in enumerate(resps):
                assert r.json()["citizen_id"] == str(cit_a if idx % 2 == 0 else cit_b)

            stats = get_db_pool_stats()
            assert stats["read_commits_skipped"] == 20
            assert stats["write_commits"] == 0
            assert stats["rollbacks"] == 0

            # Revoke Citizen A session -> immediate 401
            assert (await client.post("/api/v1/auth/logout", headers=env["headers_a"])).status_code == 200
            assert (await client.get(f"/api/v1/recommendations/{cit_a}", headers=env["headers_a"])).status_code == 401
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a, cit_b],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )
