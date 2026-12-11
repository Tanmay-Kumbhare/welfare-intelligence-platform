"""Comprehensive tests for Phase 4C P1C: GET /api/v1/admin/stats query consolidation,
short-lived Redis caching, commit-safe invalidation, and authorization enforcement.

Runs strictly against isolated local vidyasetu_test PostgreSQL and Redis DB 15.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic_core import to_jsonable_python
from sqlalchemy import delete, event, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.auth.password import hash_password
from app.auth.session import issue_raw_token
from app.cache import (
    ADMIN_STATS_CACHE_TTL_SECONDS,
    ADMIN_STATS_CACHE_VERSION,
    admin_stats_key,
    cache,
    invalidate_all_recommendations,
    invalidate_schemes,
)
from app.config import get_settings
from app.database import engine as app_engine
from app.main import app
from app.models import (
    AdminAuditLog,
    CitizenMaster,
    DemographicProfile,
    EligibilityAssessment,
    FinancialProfile,
    FormDefinition,
    FormSubmission,
    LocationProfile,
    ProfileFact,
    SchemeEligibilityRule,
    SchemeMaster,
    SchemeRuleGroup,
    UserAccount,
    UserRole,
    UserSession,
)
from app.repositories.auth_repository import AuthRepository

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


async def _reset_cache() -> None:
    try:
        await cache.clear_all()
    finally:
        cache._hits = 0
        cache._misses = 0
        cache._errors = 0
        await cache.close()


@pytest_asyncio.fixture(autouse=True)
async def _clean_cache_each_test():
    await _reset_cache()
    yield
    await _reset_cache()


async def _compute_legacy_admin_stats(db: AsyncSession) -> dict:
    """Reference copy of the pre-P1C 10-query admin_stats logic for exact equivalence checks."""
    async def count(model):
        return (await db.execute(select(func.count()).select_from(model))).scalar_one()

    users = await count(UserAccount)
    citizens = await count(CitizenMaster)
    schemes = await count(SchemeMaster)
    submissions = await count(FormSubmission)
    assessments = await count(EligibilityAssessment)

    by_status = dict(
        (await db.execute(select(SchemeMaster.status, func.count()).group_by(SchemeMaster.status))).all()
    )
    verified_schemes = (
        await db.execute(
            select(func.count()).select_from(SchemeMaster).where(SchemeMaster.last_verified_at.is_not(None))
        )
    ).scalar_one()
    active_without_rules = (
        await db.execute(
            select(func.count())
            .select_from(SchemeMaster)
            .where(
                SchemeMaster.status == "ACTIVE",
                ~select(1).exists().where(SchemeEligibilityRule.scheme_id == SchemeMaster.scheme_id),
            )
        )
    ).scalar_one()

    recent_users = await db.execute(
        select(UserAccount.email, UserAccount.created_at)
        .order_by(UserAccount.created_at.desc())
        .limit(5)
    )
    recent_registrations = [
        {"email": row.email, "created_at": row.created_at}
        for row in recent_users.all()
    ]

    recent_audits = await db.execute(
        select(
            AdminAuditLog.action,
            AdminAuditLog.entity_type,
            AdminAuditLog.outcome,
            AdminAuditLog.actor_email,
            AdminAuditLog.created_at,
        )
        .order_by(AdminAuditLog.created_at.desc())
        .limit(8)
    )
    recent_activity = [
        {
            "action": row.action,
            "entity_type": row.entity_type,
            "outcome": row.outcome,
            "actor_email": row.actor_email,
            "created_at": row.created_at,
        }
        for row in recent_audits.all()
    ]

    return {
        "counts": {
            "users": users,
            "citizens": citizens,
            "schemes": schemes,
            "submissions": submissions,
            "assessments": assessments,
        },
        "schemes": {
            "total": schemes,
            "active": by_status.get("ACTIVE", 0),
            "inactive": by_status.get("INACTIVE", 0) + by_status.get("EXPIRED", 0),
            "verified": verified_schemes,
            "unverified": max(schemes - verified_schemes, 0),
            "active_without_rules": active_without_rules,
        },
        "recent_registrations": recent_registrations,
        "recent_activity": recent_activity,
    }


async def _seed_admin_and_citizen():
    suffix = uuid.uuid4().hex[:8]
    admin_id = uuid.uuid4()
    cit_user_id = uuid.uuid4()
    cit_id = uuid.uuid4()
    tok_admin = issue_raw_token()
    tok_cit = issue_raw_token()

    async with _TestSession() as session:
        adm = UserAccount(
            user_id=admin_id,
            email=f"stats_adm_{suffix}@gov.in",
            password_hash=hash_password("AdminPass123!"),
            full_name="Stats Admin",
        )
        u_cit = UserAccount(
            user_id=cit_user_id,
            email=f"stats_cit_{suffix}@test.in",
            password_hash=hash_password("CitPass123!"),
            full_name="Stats Citizen",
        )
        session.add_all([adm, u_cit])
        await session.flush()
        session.add_all(
            [
                UserRole(user_id=admin_id, role="ADMIN"),
                UserRole(user_id=cit_user_id, role="CITIZEN"),
            ]
        )
        cit = CitizenMaster(
            citizen_id=cit_id,
            full_name="Stats Citizen",
            date_of_birth=date(2000, 3, 15),
            gender="FEMALE",
            citizen_type="STUDENT",
            profile_types=["STUDENT"],
            owning_user_id=cit_user_id,
        )
        session.add(cit)
        await session.flush()
        session.add_all(
            [
                DemographicProfile(
                    citizen_id=cit_id,
                    social_category="GENERAL",
                    education_level="GRADUATE",
                ),
                FinancialProfile(citizen_id=cit_id, annual_income=50000),
                LocationProfile(citizen_id=cit_id, state="Maharashtra"),
            ]
        )
        auth_repo = AuthRepository(session)
        await auth_repo.create_session(admin_id, tok_admin, ttl_hours=1.0)
        await auth_repo.create_session(cit_user_id, tok_cit, ttl_hours=1.0)
        await session.commit()

    return {
        "suffix": suffix,
        "admin_id": admin_id,
        "cit_user_id": cit_user_id,
        "cit_id": cit_id,
        "headers_admin": {"Authorization": f"Bearer {tok_admin}"},
        "headers_cit": {"Authorization": f"Bearer {tok_cit}"},
    }


@pytest.mark.asyncio
async def test_admin_stats_empty_database_via_temp_tables():
    """Empty-table behavior: all counts return 0 (no NULLs) and feeds are empty lists."""
    from app.api.v1.admin import admin_stats

    async with _TestSession() as session:
        # Shadow all 7 tables in pg_temp within this rolled-back transaction only
        for tbl in (
            "tbl_user_account",
            "tbl_citizen_master",
            "tbl_scheme_master",
            "tbl_scheme_eligibility_rule",
            "tbl_form_submission",
            "tbl_eligibility_assessment",
            "tbl_admin_audit_log",
        ):
            await session.execute(text(f"CREATE TEMP TABLE {tbl} (LIKE public.{tbl}) ON COMMIT DROP"))

        try:
            result = await admin_stats(db=session)
        finally:
            await session.rollback()

    assert result == {
        "counts": {
            "users": 0,
            "citizens": 0,
            "schemes": 0,
            "submissions": 0,
            "assessments": 0,
        },
        "schemes": {
            "total": 0,
            "active": 0,
            "inactive": 0,
            "verified": 0,
            "unverified": 0,
            "active_without_rules": 0,
        },
        "recent_registrations": [],
        "recent_activity": [],
    }


@pytest.mark.asyncio
async def test_admin_stats_populated_equivalence_statuses_roles_and_date_boundaries():
    """Populated equivalence vs legacy 10-query implementation across user roles,
    scheme statuses (ACTIVE/INACTIVE/EXPIRED), verified/unverified, active_without_rules,
    submission statuses (DRAFT/IN_PROGRESS/COMPLETED/ABANDONED), and UTC date boundaries."""
    env = await _seed_admin_and_citizen()
    suffix = env["suffix"]
    extra_user_ids: list[uuid.UUID] = []
    extra_cit_ids: list[uuid.UUID] = []
    scheme_ids: list[uuid.UUID] = []
    submission_ids: list[uuid.UUID] = []
    audit_ids: list[uuid.UUID] = []

    try:
        async with _TestSession() as session:
            # Diverse user roles (ADMIN, CITIZEN, no role) + exact UTC midnight/ordered created_at
            base_ts = datetime(2030, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
            for idx, role_name in enumerate([None, "CITIZEN", "ADMIN", None, "CITIZEN", "ADMIN"]):
                uid = uuid.uuid4()
                extra_user_ids.append(uid)
                session.add(
                    UserAccount(
                        user_id=uid,
                        email=f"pop_{suffix}_{idx}@test.in",
                        password_hash=hash_password("Pass123!"),
                        full_name=f"Pop User {idx}",
                        created_at=base_ts + timedelta(seconds=idx),
                    )
                )
                await session.flush()
                if role_name:
                    session.add(UserRole(user_id=uid, role=role_name))

            # Extra citizen
            c2_id = uuid.uuid4()
            extra_cit_ids.append(c2_id)
            session.add(
                CitizenMaster(
                    citizen_id=c2_id,
                    full_name="Extra Pop Citizen",
                    date_of_birth=date(1995, 1, 1),
                    gender="MALE",
                    citizen_type="FARMER",
                    owning_user_id=extra_user_ids[0],
                )
            )
            await session.flush()

            # Diverse scheme statuses + verification + rules + date boundaries
            today_utc = datetime.now(timezone.utc).date()
            scheme_specs = [
                # ACTIVE + rule + verified today
                ("ACTIVE", today_utc, today_utc, today_utc + timedelta(days=30), True),
                # ACTIVE + no rule + verified past
                ("ACTIVE", today_utc - timedelta(days=10), today_utc - timedelta(days=20), today_utc - timedelta(days=1), False),
                # ACTIVE + no rule + unverified + future start_date
                ("ACTIVE", None, today_utc + timedelta(days=5), None, False),
                # INACTIVE + unverified
                ("INACTIVE", None, None, None, False),
                # EXPIRED + verified
                ("EXPIRED", today_utc - timedelta(days=5), None, today_utc - timedelta(days=1), False),
            ]
            for idx, (st, ver_dt, s_dt, e_dt, with_rule) in enumerate(scheme_specs):
                sid = uuid.uuid4()
                scheme_ids.append(sid)
                session.add(
                    SchemeMaster(
                        scheme_id=sid,
                        scheme_name=f"PopStats {suffix} {idx}",
                        scheme_category="EDUCATION",
                        status=st,
                        last_verified_at=ver_dt,
                        start_date=s_dt,
                        end_date=e_dt,
                    )
                )
                await session.flush()
                if with_rule:
                    grp = SchemeRuleGroup(
                        scheme_id=sid,
                        group_name="G1",
                        intra_group_operator="AND",
                        group_priority=1,
                    )
                    session.add(grp)
                    await session.flush()
                    session.add(
                        SchemeEligibilityRule(
                            scheme_id=sid,
                            group_id=grp.group_id,
                            parameter_name="age",
                            operator=">=",
                            required_value="18",
                        )
                    )

            # Diverse submission statuses
            form = (
                await session.execute(
                    select(FormDefinition)
                    .where(
                        FormDefinition.form_code == "GENERAL_CITIZEN_PROFILE",
                        FormDefinition.status == "ACTIVE",
                    )
                    .limit(1)
                )
            ).scalar_one()
            for st in ("DRAFT", "IN_PROGRESS", "COMPLETED", "ABANDONED"):
                sub_id = uuid.uuid4()
                submission_ids.append(sub_id)
                session.add(
                    FormSubmission(
                        submission_id=sub_id,
                        citizen_id=env["cit_id"],
                        form_id=form.form_id,
                        form_version=form.version,
                        status=st,
                        completion_percentage=100 if st == "COMPLETED" else 20,
                    )
                )

            # Assessment
            session.add(
                EligibilityAssessment(
                    citizen_id=env["cit_id"],
                    scheme_id=scheme_ids[0],
                    eligibility_result=True,
                    eligibility_status="ELIGIBLE",
                    reason="Meets age >= 18",
                    evaluation_details={"overall_result": True},
                )
            )

            # 10 audit entries with distinct timestamps to test TOP 8 ordering
            for idx in range(10):
                aid = uuid.uuid4()
                audit_ids.append(aid)
                session.add(
                    AdminAuditLog(
                        audit_id=aid,
                        actor_user_id=env["admin_id"],
                        actor_email=f"stats_adm_{suffix}@gov.in",
                        action=f"POP_ACTION_{idx}",
                        entity_type="SCHEME",
                        entity_id=scheme_ids[0],
                        outcome="DENIED" if idx == 9 else "SUCCESS",
                        created_at=base_ts + timedelta(minutes=idx),
                    )
                )
            await session.commit()

        # Compare old 10-query implementation against new consolidated GET /admin/stats
        async with _TestSession() as session:
            legacy = await _compute_legacy_admin_stats(session)
        expected_json = to_jsonable_python(legacy)

        sql_log: list[str] = []

        def _capture(_conn, _cursor, statement, _params, _ctx, _execmany):
            sql_log.append(statement)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            event.listen(app_engine.sync_engine, "before_cursor_execute", _capture)
            try:
                sql_log.clear()
                resp = await client.get("/api/v1/admin/stats", headers=env["headers_admin"])
                cold_queries = len(sql_log)
            finally:
                event.remove(app_engine.sync_engine, "before_cursor_execute", _capture)

        assert resp.status_code == 200
        actual_json = resp.json()
        assert actual_json == expected_json
        assert actual_json["schemes"]["active"] + actual_json["schemes"]["inactive"] == actual_json["schemes"]["total"]
        assert actual_json["schemes"]["verified"] + actual_json["schemes"]["unverified"] == actual_json["schemes"]["total"]
        assert len(actual_json["recent_registrations"]) == 5
        assert len(actual_json["recent_activity"]) == 8
        assert actual_json["recent_activity"][0]["action"] == "POP_ACTION_9"
        # auth(2) + 3 consolidated handler SQL queries = <= 5 total
        assert cold_queries <= 5, f"Expected <=5 SQL queries on cold /admin/stats, got {cold_queries}: {sql_log}"
    finally:
        async with _TestSession() as session:
            if audit_ids:
                await session.execute(delete(AdminAuditLog).where(AdminAuditLog.audit_id.in_(audit_ids)))
            await session.execute(
                delete(AdminAuditLog).where(AdminAuditLog.actor_user_id == env["admin_id"])
            )
            if submission_ids:
                await session.execute(
                    delete(FormSubmission).where(FormSubmission.submission_id.in_(submission_ids))
                )
            if scheme_ids:
                await session.execute(
                    delete(EligibilityAssessment).where(EligibilityAssessment.scheme_id.in_(scheme_ids))
                )
                await session.execute(delete(SchemeMaster).where(SchemeMaster.scheme_id.in_(scheme_ids)))
            all_cids = [env["cit_id"], *extra_cit_ids]
            all_uids = [env["admin_id"], env["cit_user_id"], *extra_user_ids]
            await session.execute(delete(CitizenMaster).where(CitizenMaster.citizen_id.in_(all_cids)))
            await session.execute(delete(UserSession).where(UserSession.user_id.in_(all_uids)))
            await session.execute(delete(UserRole).where(UserRole.user_id.in_(all_uids)))
            await session.execute(delete(UserAccount).where(UserAccount.user_id.in_(all_uids)))
            await session.commit()


@pytest.mark.asyncio
async def test_admin_stats_cache_hit_miss_auth_outage_and_commit_safe_invalidations():
    """Tests cache hit/miss, TTL (20s), auth enforcement (401/403 before cache),
    post-commit invalidation across register/citizen/submission/evaluation/scheme/role mutations,
    failed transaction preservation, and Redis outage fallback."""
    env = await _seed_admin_and_citizen()
    suffix = env["suffix"]
    created_scheme_ids: list[uuid.UUID] = []
    reg_emails = [f"newreg_{suffix}@test.in"]
    created_citizen_ids: list[uuid.UUID] = []
    created_submission_ids: list[uuid.UUID] = []

    sql_log: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _ctx, _execmany):
        sql_log.append(statement)

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            stats_key = admin_stats_key()
            assert ADMIN_STATS_CACHE_VERSION in stats_key
            assert await cache.get(stats_key) is None
            cache._hits = 0
            cache._misses = 0

            # 1. Cold miss
            event.listen(app_engine.sync_engine, "before_cursor_execute", _capture)
            try:
                sql_log.clear()
                r_cold = await client.get("/api/v1/admin/stats", headers=env["headers_admin"])
                cold_queries = len(sql_log)
            finally:
                event.remove(app_engine.sync_engine, "before_cursor_execute", _capture)

            assert r_cold.status_code == 200
            d_cold = r_cold.json()
            assert cache._misses == 1
            assert cache._hits == 0
            assert cold_queries <= 5

            redis_client = await cache.get_client()
            assert redis_client is not None
            ttl = await redis_client.ttl(stats_key)
            assert 1 <= ttl <= ADMIN_STATS_CACHE_TTL_SECONDS

            # 2. Unauthorized callers (401 / 403) MUST be rejected before touching cached stats
            hits_before_unauth = cache._hits
            r_anon = await client.get("/api/v1/admin/stats")
            assert r_anon.status_code == 401
            r_cit = await client.get("/api/v1/admin/stats", headers=env["headers_cit"])
            assert r_cit.status_code == 403
            assert cache._hits == hits_before_unauth

            # 3. Warm cache hit: 0 handler SQL queries, identical JSON
            event.listen(app_engine.sync_engine, "before_cursor_execute", _capture)
            try:
                sql_log.clear()
                r_warm = await client.get("/api/v1/admin/stats", headers=env["headers_admin"])
                warm_queries = len(sql_log)
                warm_sql = " ".join(sql_log).lower()
            finally:
                event.remove(app_engine.sync_engine, "before_cursor_execute", _capture)

            assert r_warm.status_code == 200
            assert r_warm.json() == d_cold
            assert cache._hits == hits_before_unauth + 1
            assert warm_queries <= 2  # auth + require_admin only
            assert "tbl_scheme_master" not in warm_sql
            assert "tbl_admin_audit_log" not in warm_sql

            # 4. Failed transaction must NOT invalidate cached stats
            with patch(
                "app.database.AsyncSession.commit",
                AsyncMock(side_effect=RuntimeError("simulated admin stats commit failure")),
            ), pytest.raises(RuntimeError, match="simulated admin stats commit failure"):
                await client.post(
                    "/api/v1/admin/schemes",
                    json={"scheme_name": f"Rollback Scheme {suffix}", "scheme_category": "EDUCATION"},
                    headers=env["headers_admin"],
                )
            assert await cache.get(stats_key) is not None

            # 5. Successful admin scheme creation commits -> invalidates stats cache + updates counts
            r_sc = await client.post(
                "/api/v1/admin/schemes",
                json={"scheme_name": f"Committed Scheme {suffix}", "scheme_category": "EDUCATION"},
                headers=env["headers_admin"],
            )
            assert r_sc.status_code == 201
            created_scheme_ids.append(uuid.UUID(r_sc.json()["scheme_id"]))
            assert await cache.get(stats_key) is None

            r_after_scheme = await client.get("/api/v1/admin/stats", headers=env["headers_admin"])
            assert r_after_scheme.status_code == 200
            assert r_after_scheme.json()["counts"]["schemes"] == d_cold["counts"]["schemes"] + 1
            assert r_after_scheme.json()["recent_activity"][0]["action"] == "SCHEME_CREATED"

            # 6. User registration invalidates stats cache -> updates counts.users, counts.citizens, recent_registrations
            assert await cache.get(stats_key) is not None
            r_reg = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": reg_emails[0],
                    "password": "StrongPassword123!",
                    "citizen": {
                        "full_name": "New Reg Citizen",
                        "date_of_birth": "1999-04-10",
                        "gender": "MALE",
                        "citizen_type": "STUDENT",
                        "demographic": {"social_category": "GENERAL", "education_level": "GRADUATE"},
                        "financial": {"annual_income": 40000},
                        "location": {"state": "Maharashtra"},
                    },
                },
            )
            assert r_reg.status_code == 201
            assert await cache.get(stats_key) is None
            reg_token = r_reg.json()["token"]
            r_me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {reg_token}"})
            new_cit_id = uuid.UUID(r_me.json()["citizen_id"])
            created_citizen_ids.append(new_cit_id)

            r_after_reg = await client.get("/api/v1/admin/stats", headers=env["headers_admin"])
            assert r_after_reg.json()["counts"]["users"] == r_after_scheme.json()["counts"]["users"] + 1
            assert r_after_reg.json()["counts"]["citizens"] == r_after_scheme.json()["counts"]["citizens"] + 1
            assert any(u["email"] == reg_emails[0] for u in r_after_reg.json()["recent_registrations"])

            # 7. Form submission creation invalidates stats cache -> updates counts.submissions
            assert await cache.get(stats_key) is not None
            r_sub = await client.post(
                "/api/v1/forms/GENERAL_CITIZEN_PROFILE/submissions",
                json={"citizen_id": str(new_cit_id)},
                headers={"Authorization": f"Bearer {reg_token}"},
            )
            assert r_sub.status_code == 201
            created_submission_ids.append(uuid.UUID(r_sub.json()["submission_id"]))
            assert await cache.get(stats_key) is None
            r_after_sub = await client.get("/api/v1/admin/stats", headers=env["headers_admin"])
            assert r_after_sub.json()["counts"]["submissions"] == r_after_reg.json()["counts"]["submissions"] + 1

            # 8. Eligibility evaluation invalidates stats cache -> updates counts.assessments
            assert await cache.get(stats_key) is not None
            r_eval = await client.post(
                f"/api/v1/eligibility/evaluate/{new_cit_id}",
                headers={"Authorization": f"Bearer {reg_token}"},
            )
            assert r_eval.status_code == 200
            assert await cache.get(stats_key) is None
            r_after_eval = await client.get("/api/v1/admin/stats", headers=env["headers_admin"])
            assert r_after_eval.json()["counts"]["assessments"] > r_after_sub.json()["counts"]["assessments"]

            # 9. Denied admin role self-demotion invalidates stats cache after its explicit commit
            assert await cache.get(stats_key) is not None
            r_deny = await client.patch(
                f"/api/v1/admin/users/{env['admin_id']}/roles",
                json={"roles": ["CITIZEN"]},
                headers=env["headers_admin"],
            )
            assert r_deny.status_code == 400
            assert await cache.get(stats_key) is None
            r_after_deny = await client.get("/api/v1/admin/stats", headers=env["headers_admin"])
            assert r_after_deny.json()["recent_activity"][0]["action"] == "ADMIN_ROLE_CHANGE_DENIED"

            # 10. Redis outage fallback still returns 200 OK with live DB data
            class BrokenRedis:
                async def get(self, key):
                    raise ConnectionError("redis down")

                async def set(self, key, value, ex=None):
                    raise ConnectionError("redis down")

            with patch.object(cache, "get_client", AsyncMock(return_value=BrokenRedis())):
                r_outage = await client.get("/api/v1/admin/stats", headers=env["headers_admin"])
            assert r_outage.status_code == 200
            assert r_outage.json() == r_after_deny.json()
    finally:
        await invalidate_schemes()
        await invalidate_all_recommendations()
        async with _TestSession() as session:
            reg_users = (
                await session.execute(select(UserAccount.user_id).where(UserAccount.email.in_(reg_emails)))
            ).scalars().all()
            all_uids = [env["admin_id"], env["cit_user_id"], *reg_users]
            all_cids = [env["cit_id"], *created_citizen_ids]
            await session.execute(delete(AdminAuditLog).where(AdminAuditLog.actor_user_id.in_(all_uids)))
            if created_submission_ids:
                await session.execute(
                    delete(FormSubmission).where(FormSubmission.submission_id.in_(created_submission_ids))
                )
            await session.execute(
                delete(EligibilityAssessment).where(EligibilityAssessment.citizen_id.in_(all_cids))
            )
            await session.execute(delete(ProfileFact).where(ProfileFact.citizen_id.in_(all_cids)))
            if created_scheme_ids:
                await session.execute(
                    delete(EligibilityAssessment).where(EligibilityAssessment.scheme_id.in_(created_scheme_ids))
                )
                await session.execute(
                    delete(SchemeMaster).where(SchemeMaster.scheme_id.in_(created_scheme_ids))
                )
            await session.execute(delete(CitizenMaster).where(CitizenMaster.citizen_id.in_(all_cids)))
            await session.execute(delete(UserSession).where(UserSession.user_id.in_(all_uids)))
            await session.execute(delete(UserRole).where(UserRole.user_id.in_(all_uids)))
            await session.execute(delete(UserAccount).where(UserAccount.user_id.in_(all_uids)))
            await session.commit()
