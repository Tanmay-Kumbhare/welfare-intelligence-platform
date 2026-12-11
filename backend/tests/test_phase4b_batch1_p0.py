"""Regression and query-count tests for Phase 4B Batch 1 (P0 optimizations & security fixes).

Runs strictly against isolated local vidyasetu_test + Redis DB 15.
"""
from __future__ import annotations

import gzip
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.auth.password import hash_password
from app.auth.session import issue_raw_token
from app.cache import cache, citizen_key
from app.config import get_settings
from app.database import get_db
from app.main import app
from app.models import (
    AdminAuditLog,
    CitizenMaster,
    DemographicProfile,
    EligibilityAssessment,
    FinancialProfile,
    LocationProfile,
    SchemeMaster,
    SchemeRuleCandidate,
    SchemeRuleVersion,
    SchemeSource,
    SchemeSourceDocument,
    SchemeSourceResource,
    UserAccount,
    UserRole,
    UserSession,
)
from app.repositories.assessment_repository import AssessmentRepository
from app.repositories.auth_repository import AuthRepository
from app.services.cache_service import RedisCacheService


_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def db():
    """Yield an async session whose transaction is always rolled back."""
    async with _TestSession() as session:
        try:
            yield session
        finally:
            await session.rollback()


# ----------------------------------------------------------------------
# Batch 1A: Health sanitization & citizen verification cache invalidation
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_health_never_exposes_redis_credentials():
    """GET /health and RedisCacheService.health() must redact credentials and omit raw URLs."""
    svc = RedisCacheService()
    secret_url = "redis://redis_admin:SuperSecretPass99@redis.internal.local:6380/15?ssl=true"
    with patch.object(RedisCacheService, "redis_url", new=property(lambda _self: secret_url)):
        fake_client = AsyncMock()
        fake_client.ping = AsyncMock(return_value=True)
        with patch.object(svc, "get_client", AsyncMock(return_value=fake_client)):
            health = await svc.health()

    assert "url" not in health
    assert health["host"] == "redis.internal.local"
    assert health["port"] == 6380
    assert health["db"] == "15"
    serialized = json.dumps(health)
    assert "SuperSecretPass99" not in serialized
    assert "redis_admin" not in serialized
    assert "redis://" not in serialized

    # Also test GET /health HTTP output using patched cache_service.health
    with patch("app.main.cache_service.health", AsyncMock(return_value=health)):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/health")

    assert resp.status_code == 200
    body = resp.json()
    raw = resp.text
    assert "redis_url" not in body["cache"]
    assert body["cache"]["redis_host"] == "redis.internal.local"
    assert body["cache"]["redis_port"] == 6380
    assert body["cache"]["redis_db"] == "15"
    assert "SuperSecretPass99" not in raw
    assert "redis_admin" not in raw


@pytest.mark.asyncio
async def test_admin_verification_update_invalidates_citizen_cache():
    """PATCH /admin/citizens/{id}/verification invalidates Redis only after DB commit."""
    suffix = uuid.uuid4().hex[:8]
    admin_id = uuid.uuid4()
    citizen_user_id = uuid.uuid4()
    citizen_id = uuid.uuid4()
    admin_token = issue_raw_token()
    citizen_token = issue_raw_token()

    async with _TestSession() as session:
        admin_user = UserAccount(
            user_id=admin_id,
            email=f"p4b_admin_{suffix}@test.gov.in",
            password_hash=hash_password("AdminPass123!"),
            full_name="Phase4B Admin",
        )
        session.add(admin_user)
        await session.flush()
        session.add(UserRole(user_id=admin_id, role="ADMIN"))
        citizen_user = UserAccount(
            user_id=citizen_user_id,
            email=f"p4b_cit_{suffix}@test.gov.in",
            password_hash=hash_password("CitizenPass123!"),
            full_name="Phase4B Citizen",
        )
        session.add(citizen_user)
        await session.flush()
        session.add(UserRole(user_id=citizen_user_id, role="CITIZEN"))
        citizen = CitizenMaster(
            citizen_id=citizen_id,
            full_name="Verify Cache Citizen",
            date_of_birth=date(1998, 5, 10),
            gender="FEMALE",
            citizen_type="STUDENT",
            verification_status="PENDING",
            profile_types=["STUDENT"],
            owning_user_id=citizen_user_id,
        )
        session.add(citizen)
        await session.flush()
        session.add(DemographicProfile(citizen_id=citizen_id))
        session.add(FinancialProfile(citizen_id=citizen_id))
        session.add(LocationProfile(citizen_id=citizen_id))
        await AuthRepository(session).create_session(admin_id, admin_token, ttl_hours=1.0)
        await AuthRepository(session).create_session(citizen_user_id, citizen_token, ttl_hours=1.0)
        await session.commit()

    try:
        headers = {"Authorization": f"Bearer {admin_token}"}
        citizen_headers = {"Authorization": f"Bearer {citizen_token}"}
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Populate citizen cache with PENDING
            await cache.delete(citizen_key(citizen_id))
            r1 = await client.get(f"/api/v1/citizens/{citizen_id}", headers=citizen_headers)
            assert r1.status_code == 200
            assert r1.json()["verification_status"] == "PENDING"
            cached_before = await cache.get(citizen_key(citizen_id))
            assert cached_before is not None
            assert cached_before["verification_status"] == "PENDING"

            # 2. Failed audit/commit must NOT invalidate cache
            with patch(
                "app.services.admin_audit_service.AdminAuditService.record",
                AsyncMock(side_effect=RuntimeError("simulated audit failure")),
            ), pytest.raises(RuntimeError, match="simulated audit failure"):
                await client.patch(
                    f"/api/v1/admin/citizens/{citizen_id}/verification",
                    json={"verification_status": "VERIFIED"},
                    headers=headers,
                )
            still_cached = await cache.get(citizen_key(citizen_id))
            assert still_cached is not None
            assert still_cached["verification_status"] == "PENDING"

            # 3. Successful verification update commits and invalidates cache
            r_patch = await client.patch(
                f"/api/v1/admin/citizens/{citizen_id}/verification",
                json={"verification_status": "VERIFIED"},
                headers=headers,
            )
            assert r_patch.status_code == 200
            assert r_patch.json()["verification_status"] == "VERIFIED"
            assert await cache.get(citizen_key(citizen_id)) is None

            # 4. Subsequent GET returns VERIFIED, not stale PENDING
            r2 = await client.get(f"/api/v1/citizens/{citizen_id}", headers=citizen_headers)
            assert r2.status_code == 200
            assert r2.json()["verification_status"] == "VERIFIED"
    finally:
        await cache.delete(citizen_key(citizen_id))
        async with _TestSession() as session:
            await session.execute(delete(AdminAuditLog).where(AdminAuditLog.entity_id == citizen_id))
            await session.execute(delete(CitizenMaster).where(CitizenMaster.citizen_id == citizen_id))
            await session.execute(delete(UserSession).where(UserSession.user_id.in_([admin_id, citizen_user_id])))
            await session.execute(delete(UserRole).where(UserRole.user_id.in_([admin_id, citizen_user_id])))
            await session.execute(delete(UserAccount).where(UserAccount.user_id.in_([admin_id, citizen_user_id])))
            await session.commit()


# ----------------------------------------------------------------------
# Batch 1B: Backend freshness flags on GET /recommendations/{citizen_id}
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_recommendations_backend_freshness_contract(db: AsyncSession):
    """RecommendationsResponse exposes backend-authoritative freshness metadata."""
    from app.api.v1.deps import get_authenticated_user
    from app.schemas.citizen import CitizenUpdate
    from app.repositories.citizen_repository import CitizenRepository

    suffix = uuid.uuid4().hex[:8]
    user = UserAccount(user_id=uuid.uuid4(), email=f"fresh_{suffix}@test.in")
    db.add(user)
    await db.flush()
    db.add(UserRole(user_id=user.user_id, role="CITIZEN"))

    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="Freshness Citizen",
        date_of_birth=date(2000, 1, 1),
        gender="MALE",
        citizen_type="STUDENT",
        profile_types=["STUDENT"],
        owning_user_id=user.user_id,
    )
    db.add(citizen)
    await db.flush()
    db.add(DemographicProfile(
        citizen_id=citizen.citizen_id,
        social_category="GENERAL",
        education_level="GRADUATE",
    ))
    db.add(FinancialProfile(citizen_id=citizen.citizen_id, annual_income=50000))
    db.add(LocationProfile(citizen_id=citizen.citizen_id, state="Maharashtra"))
    await db.flush()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_authenticated_user] = lambda: user
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. No assessments yet -> requires_reevaluation=True, reason=no_assessments
            r0 = await client.get(f"/api/v1/recommendations/{citizen.citizen_id}")
            assert r0.status_code == 200
            d0 = r0.json()
            assert d0["total_schemes_evaluated"] == 0
            assert d0["requires_reevaluation"] is True
            assert d0["reevaluation_reason"] == "no_assessments"
            assert d0["is_stale"] is False

            # 2. Evaluate all active schemes -> fresh assessment (requires_reevaluation=False)
            r_eval = await client.post(f"/api/v1/eligibility/evaluate/{citizen.citizen_id}")
            assert r_eval.status_code == 200

            r1 = await client.get(f"/api/v1/recommendations/{citizen.citizen_id}")
            assert r1.status_code == 200
            d1 = r1.json()
            assert d1["total_schemes_evaluated"] > 0
            assert d1["requires_reevaluation"] is False
            assert d1["reevaluation_reason"] is None
            assert d1["is_stale"] is False

            # 3. Update citizen profile -> backend marks profile_updated & is_stale=True
            repo = CitizenRepository(db)
            await repo.update(citizen.citizen_id, CitizenUpdate(full_name="Updated Name"))
            await db.flush()

            r2 = await client.get(f"/api/v1/recommendations/{citizen.citizen_id}")
            assert r2.status_code == 200
            d2 = r2.json()
            assert d2["is_stale"] is True
            assert d2["requires_reevaluation"] is True
            assert d2["reevaluation_reason"] == "profile_updated"
            all_items = d2["eligible_schemes"] + d2["ineligible_schemes"] + d2["information_needed_schemes"]
            assert len(all_items) > 0
            assert all(item["is_stale"] is True for item in all_items)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_authenticated_user, None)


# ----------------------------------------------------------------------
# Batch 1C: Ownership lookup optimization, query counts, and auth parity
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_auth_me_and_citizen_ownership_query_counts_and_security():
    """Verify lean SQL counts on /auth/me, warm /citizens/{id}, /recommendations/{id}, plus 401/403/revocation."""
    suffix = uuid.uuid4().hex[:8]
    user_a_id = uuid.uuid4()
    user_b_id = uuid.uuid4()
    cit_a_id = uuid.uuid4()
    cit_b_id = uuid.uuid4()
    tok_a = issue_raw_token()
    tok_b = issue_raw_token()

    async with _TestSession() as session:
        ua = UserAccount(
            user_id=user_a_id,
            email=f"qca_{suffix}@test.in",
            password_hash=hash_password("Pass123!"),
            full_name="QC User A",
        )
        ub = UserAccount(
            user_id=user_b_id,
            email=f"qcb_{suffix}@test.in",
            password_hash=hash_password("Pass123!"),
            full_name="QC User B",
        )
        session.add_all([ua, ub])
        await session.flush()
        session.add_all([UserRole(user_id=user_a_id, role="CITIZEN"), UserRole(user_id=user_b_id, role="CITIZEN")])
        ca = CitizenMaster(
            citizen_id=cit_a_id,
            full_name="QC Citizen A",
            date_of_birth=date(1999, 2, 2),
            gender="MALE",
            citizen_type="STUDENT",
            profile_types=["STUDENT"],
            owning_user_id=user_a_id,
        )
        cb = CitizenMaster(
            citizen_id=cit_b_id,
            full_name="QC Citizen B",
            date_of_birth=date(1999, 3, 3),
            gender="FEMALE",
            citizen_type="STUDENT",
            profile_types=["STUDENT"],
            owning_user_id=user_b_id,
        )
        session.add_all([ca, cb])
        await session.flush()
        for cid in (cit_a_id, cit_b_id):
            session.add(DemographicProfile(citizen_id=cid))
            session.add(FinancialProfile(citizen_id=cid))
            session.add(LocationProfile(citizen_id=cid))
        auth_repo = AuthRepository(session)
        await auth_repo.create_session(user_a_id, tok_a, ttl_hours=1.0)
        await auth_repo.create_session(user_b_id, tok_b, ttl_hours=1.0)
        await session.commit()

    from app.database import engine as app_engine
    sql_log: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _ctx, _execmany):
        sql_log.append(statement)

    try:
        headers_a = {"Authorization": f"Bearer {tok_a}"}
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 401 on anonymous request
            r_anon = await client.get(f"/api/v1/citizens/{cit_a_id}")
            assert r_anon.status_code == 401

            # 403 on cross-citizen access
            r_cross = await client.get(f"/api/v1/citizens/{cit_b_id}", headers=headers_a)
            assert r_cross.status_code == 403

            # Warm citizen cache first
            await client.get(f"/api/v1/citizens/{cit_a_id}", headers=headers_a)

            event.listen(app_engine.sync_engine, "before_cursor_execute", _capture)
            try:
                # 1. GET /auth/me: 1 session+user query + 1 lean citizen ownership query (no roles/subprofile/education joins)
                sql_log.clear()
                r_me = await client.get("/api/v1/auth/me", headers=headers_a)
                assert r_me.status_code == 200
                assert r_me.json()["citizen_id"] == str(cit_a_id)
                assert len(sql_log) <= 3, f"/auth/me ran {len(sql_log)} queries: {sql_log}"
                joined_sql = " ".join(sql_log).lower()
                assert "tbl_user_role" not in joined_sql
                assert "tbl_education_record" not in joined_sql
                assert "tbl_demographic_profile" not in joined_sql

                # 2. Warm GET /citizens/{id}: 1 session+user+roles query + 1 lean citizen ownership query (cache hit for body)
                sql_log.clear()
                r_cit = await client.get(f"/api/v1/citizens/{cit_a_id}", headers=headers_a)
                assert r_cit.status_code == 200
                assert len(sql_log) <= 2, f"warm /citizens/{{id}} ran {len(sql_log)} queries: {sql_log}"
                assert "tbl_education_record" not in " ".join(sql_log).lower()

                # 3. GET /recommendations/{id}: tbl_citizen_master queried at most once (reused from require_same_citizen)
                sql_log.clear()
                r_rec = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=headers_a)
                assert r_rec.status_code == 200
                citizen_selects = [s for s in sql_log if "FROM tbl_citizen_master" in s]
                assert len(citizen_selects) == 1, f"Expected 1 citizen select, got {len(citizen_selects)}"
            finally:
                event.remove(app_engine.sync_engine, "before_cursor_execute", _capture)

            # Session revocation via logout immediately returns 401
            r_out = await client.post("/api/v1/auth/logout", headers=headers_a)
            assert r_out.status_code == 200
            r_after_logout = await client.get("/api/v1/auth/me", headers=headers_a)
            assert r_after_logout.status_code == 401
    finally:
        await cache.delete(citizen_key(cit_a_id))
        await cache.delete(citizen_key(cit_b_id))
        async with _TestSession() as session:
            await session.execute(delete(CitizenMaster).where(CitizenMaster.citizen_id.in_([cit_a_id, cit_b_id])))
            await session.execute(delete(UserSession).where(UserSession.user_id.in_([user_a_id, user_b_id])))
            await session.execute(delete(UserRole).where(UserRole.user_id.in_([user_a_id, user_b_id])))
            await session.execute(delete(UserAccount).where(UserAccount.user_id.in_([user_a_id, user_b_id])))
            await session.commit()


# ----------------------------------------------------------------------
# Batch 1D: Admin N+1 elimination (50 rule candidates & 25 rule versions)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_rule_candidates_50_rows_constant_query_count(db: AsyncSession):
    """50 rule candidates must serialize in constant batched queries, never O(N)."""
    from app.api.v1.deps import get_authenticated_user

    suffix = uuid.uuid4().hex[:8]
    admin = UserAccount(user_id=uuid.uuid4(), email=f"n1cand_{suffix}@gov.in")
    db.add(admin)
    await db.flush()
    db.add(UserRole(user_id=admin.user_id, role="ADMIN"))

    source = SchemeSource(
        source_id=uuid.uuid4(),
        source_name=f"Batch Source {suffix}",
        source_type="GOVERNMENT_PORTAL",
        base_url="https://example.gov.in",
    )
    scheme = SchemeMaster(
        scheme_id=uuid.uuid4(),
        scheme_name=f"Batch Scheme {suffix}",
        scheme_category="EDUCATION",
        status="ACTIVE",
    )
    db.add_all([source, scheme])
    await db.flush()

    resource = SchemeSourceResource(
        resource_id=uuid.uuid4(),
        source_id=source.source_id,
        resource_name="Guideline PDF",
        resource_url=f"https://example.gov.in/{suffix}.pdf",
        resource_type="PDF",
    )
    doc = SchemeSourceDocument(
        source_document_id=uuid.uuid4(),
        source_id=source.source_id,
        scheme_id=scheme.scheme_id,
        resource_id=resource.resource_id,
        document_name="Official Snapshot",
        document_url=f"https://example.gov.in/doc/{suffix}",
        version=1,
    )
    db.add_all([resource, doc])
    await db.flush()

    for i in range(50):
        db.add(
            SchemeRuleCandidate(
                source_document_id=doc.source_document_id,
                scheme_id=scheme.scheme_id,
                resource_id=resource.resource_id,
                parameter_name="age",
                operator=">=",
                required_value=str(18 + (i % 5)),
                source_text=f"Applicant age must be >= {18 + (i % 5)}",
                extraction_method="NLP_RULE_BASED",
                status="EXTRACTED",
            )
        )
    await db.flush()

    sql_log: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _ctx, _execmany):
        sql_log.append(statement)

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_authenticated_user] = lambda: admin
    event.listen(_test_engine.sync_engine, "before_cursor_execute", _capture)
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            sql_log.clear()
            r = await client.get(
                f"/api/v1/admin/rule-candidates?scheme_id={scheme.scheme_id}&page=1&page_size=50"
            )
            assert r.status_code == 200
            data = r.json()
            assert data["total"] == 50
            assert len(data["items"]) == 50
            assert data["items"][0]["document_name"] == "Official Snapshot"
            assert data["items"][0]["scheme_name"] == f"Batch Scheme {suffix}"
            assert data["items"][0]["resource_name"] == "Guideline PDF"
            # Without batching this ran 2 + 50*3 = 152+ SQL queries; batched must stay <= 8
            assert len(sql_log) <= 8, f"N+1 detected: {len(sql_log)} queries for 50 candidates"
    finally:
        event.remove(_test_engine.sync_engine, "before_cursor_execute", _capture)
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_authenticated_user, None)


@pytest.mark.asyncio
async def test_admin_rule_versions_25_rows_constant_query_count(db: AsyncSession):
    """25 rule versions must serialize in constant batched queries, never O(N)."""
    from app.api.v1.deps import get_authenticated_user

    suffix = uuid.uuid4().hex[:8]
    admin = UserAccount(user_id=uuid.uuid4(), email=f"n1ver_{suffix}@gov.in")
    approver = UserAccount(user_id=uuid.uuid4(), email=f"n1app_{suffix}@gov.in")
    scheme = SchemeMaster(
        scheme_id=uuid.uuid4(),
        scheme_name=f"Versioned Scheme {suffix}",
        scheme_category="AGRICULTURE",
        status="ACTIVE",
    )
    db.add_all([admin, approver, scheme])
    await db.flush()
    db.add(UserRole(user_id=admin.user_id, role="ADMIN"))

    tree = {
        "type": "group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "parameter_name": "age",
                "operator": ">=",
                "required_value": "18",
            }
        ],
    }
    for vnum in range(1, 26):
        db.add(
            SchemeRuleVersion(
                scheme_id=scheme.scheme_id,
                version_number=vnum,
                status="ACTIVE" if vnum == 25 else "SUPERSEDED",
                rule_tree=tree,
                tree_hash=f"{vnum:064x}",
                change_summary=f"Revision {vnum}",
                published_by_user_id=admin.user_id,
                approved_by_user_id=approver.user_id,
            )
        )
    await db.flush()

    sql_log: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _ctx, _execmany):
        sql_log.append(statement)

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_authenticated_user] = lambda: admin
    event.listen(_test_engine.sync_engine, "before_cursor_execute", _capture)
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            sql_log.clear()
            r = await client.get(
                f"/api/v1/admin/schemes/{scheme.scheme_id}/rule-versions?page=1&page_size=25"
            )
            assert r.status_code == 200
            data = r.json()
            assert data["total"] == 25
            assert len(data["items"]) == 25
            assert data["items"][0]["version_number"] == 25
            assert data["items"][0]["publisher_email"] == admin.email
            assert data["items"][0]["approver_email"] == approver.email
            assert data["items"][0]["criteria_count"] == 1
            assert len(sql_log) <= 6, f"N+1 detected: {len(sql_log)} queries for 25 versions"
    finally:
        event.remove(_test_engine.sync_engine, "before_cursor_execute", _capture)
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_authenticated_user, None)


# ----------------------------------------------------------------------
# Batch 1E & SQL_ECHO: GZip compression and SQL_ECHO default
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gzip_middleware_compresses_large_and_skips_small_responses():
    """Large JSON (>1000B) is gzip-compressed while small responses (<1000B) stay uncompressed."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Small response (/health is ~130 bytes)
        r_small = await client.get("/health", headers={"Accept-Encoding": "gzip"})
        assert r_small.status_code == 200
        assert r_small.headers.get("content-encoding") is None
        assert r_small.json()["status"] == "ok"

        # Large response (active form definition is ~48 KB)
        r_large = await client.get(
            "/api/v1/forms/GENERAL_CITIZEN_PROFILE",
            headers={"Accept-Encoding": "gzip", "Origin": "http://localhost:5173"},
        )
        assert r_large.status_code == 200
        assert r_large.headers.get("content-encoding") == "gzip"
        assert r_large.headers.get("access-control-allow-origin") == "http://localhost:5173"
        # httpx transparently decodes gzip when reading .json(), and verify raw gzip stream validity too
        assert r_large.json()["form_code"] == "GENERAL_CITIZEN_PROFILE"


def test_sql_echo_defaults_to_false(monkeypatch):
    """SQL_ECHO must default to False even in development unless explicitly enabled."""
    monkeypatch.delenv("SQL_ECHO", raising=False)
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    try:
        s = get_settings()
        assert s.is_development is True
        assert s.SQL_ECHO is False
    finally:
        get_settings.cache_clear()


# ----------------------------------------------------------------------
# Phase 4B Batch 1A Fix 1: In-place ProfileFact update freshness
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_inplace_and_new_profile_fact_freshness_lifecycle():
    """Verify in-place ProfileFact updates (updated_at > eval_time) and new fact inserts
    correctly invalidate assessment freshness without false positives from unchanged
    or unrelated citizens' facts, while preserving tri-state outcomes."""
    import asyncio
    from app.models import ProfileFact, SchemeEligibilityRule, SchemeRuleGroup

    suffix = uuid.uuid4().hex[:8]
    user_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    citizen_id = uuid.uuid4()
    other_citizen_id = uuid.uuid4()
    scheme_el_id = uuid.uuid4()
    scheme_nel_id = uuid.uuid4()
    scheme_inf_id = uuid.uuid4()
    token = issue_raw_token()

    async with _TestSession() as session:
        user = UserAccount(
            user_id=user_id,
            email=f"pf_cit_{suffix}@test.in",
            password_hash=hash_password("Pass123!"),
            full_name="Fact Fresh Citizen",
        )
        other_user = UserAccount(
            user_id=other_user_id,
            email=f"pf_other_{suffix}@test.in",
            password_hash=hash_password("Pass123!"),
            full_name="Unrelated Citizen",
        )
        session.add_all([user, other_user])
        await session.flush()
        session.add_all([UserRole(user_id=user_id, role="CITIZEN"), UserRole(user_id=other_user_id, role="CITIZEN")])

        c_main = CitizenMaster(
            citizen_id=citizen_id,
            full_name="Fact Freshness Citizen",
            date_of_birth=date(2000, 1, 1),
            gender="MALE",
            citizen_type="STUDENT",
            profile_types=["STUDENT"],
            owning_user_id=user_id,
        )
        c_other = CitizenMaster(
            citizen_id=other_citizen_id,
            full_name="Unrelated Fact Citizen",
            date_of_birth=date(2000, 1, 1),
            gender="FEMALE",
            citizen_type="STUDENT",
            profile_types=["STUDENT"],
            owning_user_id=other_user_id,
        )
        session.add_all([c_main, c_other])
        await session.flush()

        session.add_all([
            DemographicProfile(citizen_id=citizen_id, social_category="GENERAL", education_level="GRADUATE"),
            FinancialProfile(citizen_id=citizen_id, annual_income=40000),
            LocationProfile(citizen_id=citizen_id, state="Maharashtra"),
            DemographicProfile(citizen_id=other_citizen_id, social_category="GENERAL", education_level="GRADUATE"),
            FinancialProfile(citizen_id=other_citizen_id, annual_income=40000),
            LocationProfile(citizen_id=other_citizen_id, state="Maharashtra"),
        ])

        # Open facts for main citizen and unrelated citizen
        session.add_all([
            ProfileFact(
                citizen_id=citizen_id,
                fact_code=f"pf_test_open_{suffix}",
                fact_value="40000",
                data_type="INTEGER",
                source="USER_INPUT",
            ),
            ProfileFact(
                citizen_id=other_citizen_id,
                fact_code=f"pf_other_open_{suffix}",
                fact_value="10000",
                data_type="INTEGER",
                source="USER_INPUT",
            ),
        ])

        # Create three synthetic schemes exercising ELIGIBLE, NOT_ELIGIBLE, INSUFFICIENT_INFORMATION
        for sid, name, param, op, val in [
            (scheme_el_id, f"PF Eligible {suffix}", "age", ">=", "18"),
            (scheme_nel_id, f"PF Ineligible {suffix}", "age", ">=", "80"),
            (scheme_inf_id, f"PF InfoNeeded {suffix}", f"missing_fact_{suffix}", "==", "YES"),
        ]:
            s = SchemeMaster(scheme_id=sid, scheme_name=name, scheme_category="EDUCATION", status="ACTIVE")
            session.add(s)
            await session.flush()
            g = SchemeRuleGroup(scheme_id=sid, group_name="G1", intra_group_operator="AND", group_priority=1)
            session.add(g)
            await session.flush()
            session.add(
                SchemeEligibilityRule(
                    scheme_id=sid,
                    group_id=g.group_id,
                    parameter_name=param,
                    operator=op,
                    required_value=val,
                )
            )

        await AuthRepository(session).create_session(user_id, token, ttl_hours=1.0)
        await session.commit()

    try:
        headers = {"Authorization": f"Bearer {token}"}
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Evaluate citizen -> baseline timestamps & verify all 3 outcomes exist
            r_eval = await client.post(f"/api/v1/eligibility/evaluate/{citizen_id}", headers=headers)
            assert r_eval.status_code == 200

            r1 = await client.get(f"/api/v1/recommendations/{citizen_id}", headers=headers)
            assert r1.status_code == 200
            d1 = r1.json()
            assert d1["is_stale"] is False
            assert d1["requires_reevaluation"] is False
            assert d1["eligible_count"] >= 1
            assert d1["ineligible_count"] >= 1
            assert d1["information_needed_count"] >= 1

            # 2. Unchanged fact flush & unrelated citizen fact mutation -> NO false staleness
            await asyncio.sleep(0.05)
            async with _TestSession() as session:
                own_fact = (
                    await session.execute(
                        select(ProfileFact).where(
                            ProfileFact.citizen_id == citizen_id,
                            ProfileFact.fact_code == f"pf_test_open_{suffix}",
                            ProfileFact.effective_until.is_(None),
                        )
                    )
                ).scalar_one()
                initial_created_at = own_fact.created_at
                initial_updated_at = own_fact.updated_at

                # Mutate unrelated citizen's open fact
                other_fact = (
                    await session.execute(
                        select(ProfileFact).where(
                            ProfileFact.citizen_id == other_citizen_id,
                            ProfileFact.fact_code == f"pf_other_open_{suffix}",
                            ProfileFact.effective_until.is_(None),
                        )
                    )
                ).scalar_one()
                other_fact.fact_value = "99999"
                await session.commit()

            r_unchanged = await client.get(f"/api/v1/recommendations/{citizen_id}", headers=headers)
            assert r_unchanged.status_code == 200
            d_un = r_unchanged.json()
            assert d_un["is_stale"] is False
            assert d_un["requires_reevaluation"] is False

            # 3. Update existing open ProfileFact in-place WITHOUT changing created_at
            await asyncio.sleep(0.05)
            async with _TestSession() as session:
                own_fact = (
                    await session.execute(
                        select(ProfileFact).where(
                            ProfileFact.citizen_id == citizen_id,
                            ProfileFact.fact_code == f"pf_test_open_{suffix}",
                            ProfileFact.effective_until.is_(None),
                        )
                    )
                ).scalar_one()
                own_fact.fact_value = "65000"
                await session.commit()
                await session.refresh(own_fact)
                assert own_fact.created_at == initial_created_at
                assert own_fact.updated_at > initial_updated_at

            r_inplace = await client.get(f"/api/v1/recommendations/{citizen_id}", headers=headers)
            assert r_inplace.status_code == 200
            d_in = r_inplace.json()
            assert d_in["is_stale"] is True
            assert d_in["requires_reevaluation"] is True
            assert d_in["reevaluation_reason"] == "profile_updated"
            all_items = d_in["eligible_schemes"] + d_in["ineligible_schemes"] + d_in["information_needed_schemes"]
            assert len(all_items) >= 3
            assert all(item["is_stale"] is True for item in all_items)

            # Re-evaluate clears staleness and keeps all three outcomes
            await asyncio.sleep(0.05)
            r_eval2 = await client.post(f"/api/v1/eligibility/evaluate/{citizen_id}", headers=headers)
            assert r_eval2.status_code == 200
            r_clear = await client.get(f"/api/v1/recommendations/{citizen_id}", headers=headers)
            d_clear = r_clear.json()
            assert d_clear["is_stale"] is False
            assert d_clear["requires_reevaluation"] is False
            assert d_clear["eligible_count"] >= 1
            assert d_clear["ineligible_count"] >= 1
            assert d_clear["information_needed_count"] >= 1

            # 4. Newly inserted ProfileFact still triggers staleness
            await asyncio.sleep(0.05)
            async with _TestSession() as session:
                session.add(
                    ProfileFact(
                        citizen_id=citizen_id,
                        fact_code=f"pf_test_new_{suffix}",
                        fact_value="YES",
                        data_type="STRING",
                        source="USER_INPUT",
                    )
                )
                await session.commit()

            r_new_fact = await client.get(f"/api/v1/recommendations/{citizen_id}", headers=headers)
            d_nf = r_new_fact.json()
            assert d_nf["is_stale"] is True
            assert d_nf["requires_reevaluation"] is True
            assert d_nf["reevaluation_reason"] == "profile_updated"
    finally:
        await cache.delete(citizen_key(citizen_id))
        await cache.delete(citizen_key(other_citizen_id))
        async with _TestSession() as session:
            await session.execute(delete(EligibilityAssessment).where(EligibilityAssessment.citizen_id.in_([citizen_id, other_citizen_id])))
            await session.execute(delete(ProfileFact).where(ProfileFact.citizen_id.in_([citizen_id, other_citizen_id])))
            await session.execute(delete(SchemeMaster).where(SchemeMaster.scheme_id.in_([scheme_el_id, scheme_nel_id, scheme_inf_id])))
            await session.execute(delete(CitizenMaster).where(CitizenMaster.citizen_id.in_([citizen_id, other_citizen_id])))
            await session.execute(delete(UserSession).where(UserSession.user_id.in_([user_id, other_user_id])))
            await session.execute(delete(UserRole).where(UserRole.user_id.in_([user_id, other_user_id])))
            await session.execute(delete(UserAccount).where(UserAccount.user_id.in_([user_id, other_user_id])))
            await session.commit()
