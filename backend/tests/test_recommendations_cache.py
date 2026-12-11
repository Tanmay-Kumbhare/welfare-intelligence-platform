"""Comprehensive correctness, security, freshness, and commit-safe invalidation
tests for GET /api/v1/recommendations/{citizen_id} Redis caching (Phase 4C P1B).

Runs strictly against isolated local vidyasetu_test PostgreSQL and Redis DB 15.
"""
from __future__ import annotations

import asyncio
import base64
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.auth.password import hash_password
from app.auth.session import issue_raw_token
from app.cache import (
    RECOMMENDATIONS_CACHE_TTL_SECONDS,
    RECOMMENDATIONS_CACHE_VERSION,
    cache,
    recommendations_key,
)
from app.config import get_settings
from app.database import engine as app_engine
from app.main import app
from app.models import (
    AdminAuditLog,
    CitizenDocument,
    CitizenMaster,
    DemographicProfile,
    EducationRecord,
    EligibilityAssessment,
    FinancialProfile,
    FormAnswer,
    FormDefinition,
    FormQuestion,
    FormSubmission,
    LocationProfile,
    ProfileFact,
    ProfileFactProvenance,
    SchemeDocumentMaster,
    SchemeEligibilityRule,
    SchemeMaster,
    SchemeRuleCandidate,
    SchemeRuleGroup,
    SchemeRuleVersion,
    SchemeSource,
    SchemeSourceDocument,
    SchemeSourceResource,
    UserAccount,
    UserRole,
    UserSession,
)
from app.repositories.auth_repository import AuthRepository
from app.utils.rule_hash import canonicalize_tree, hash_rule_tree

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
async def _clean_redis_each_test():
    await _reset_cache()
    yield
    await _reset_cache()


async def _seed_two_citizens_and_admin():
    """Seed Citizen A (complete profile), Citizen B (complete profile), and Admin."""
    suffix = uuid.uuid4().hex[:8]
    user_a_id = uuid.uuid4()
    user_b_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    cit_a_id = uuid.uuid4()
    cit_b_id = uuid.uuid4()
    tok_a = issue_raw_token()
    tok_b = issue_raw_token()
    tok_admin = issue_raw_token()

    async with _TestSession() as session:
        ua = UserAccount(
            user_id=user_a_id,
            email=f"rec_a_{suffix}@test.in",
            password_hash=hash_password("Pass123!"),
            full_name="Rec User A",
        )
        ub = UserAccount(
            user_id=user_b_id,
            email=f"rec_b_{suffix}@test.in",
            password_hash=hash_password("Pass123!"),
            full_name="Rec User B",
        )
        uadm = UserAccount(
            user_id=admin_id,
            email=f"rec_adm_{suffix}@gov.in",
            password_hash=hash_password("AdminPass123!"),
            full_name="Rec Admin",
        )
        session.add_all([ua, ub, uadm])
        await session.flush()
        session.add_all(
            [
                UserRole(user_id=user_a_id, role="CITIZEN"),
                UserRole(user_id=user_b_id, role="CITIZEN"),
                UserRole(user_id=admin_id, role="ADMIN"),
            ]
        )

        ca = CitizenMaster(
            citizen_id=cit_a_id,
            full_name="Rec Citizen A",
            date_of_birth=date(2000, 1, 15),
            gender="FEMALE",
            citizen_type="STUDENT",
            profile_types=["STUDENT"],
            owning_user_id=user_a_id,
        )
        cb = CitizenMaster(
            citizen_id=cit_b_id,
            full_name="Rec Citizen B",
            date_of_birth=date(1998, 6, 20),
            gender="MALE",
            citizen_type="FARMER",
            profile_types=["FARMER"],
            owning_user_id=user_b_id,
        )
        session.add_all([ca, cb])
        await session.flush()

        for cid, income, state_name in (
            (cit_a_id, 45000, "Maharashtra"),
            (cit_b_id, 90000, "Karnataka"),
        ):
            session.add(
                DemographicProfile(
                    citizen_id=cid,
                    social_category="GENERAL",
                    education_level="GRADUATE",
                )
            )
            session.add(FinancialProfile(citizen_id=cid, annual_income=income))
            session.add(LocationProfile(citizen_id=cid, state=state_name))

        auth_repo = AuthRepository(session)
        await auth_repo.create_session(user_a_id, tok_a, ttl_hours=1.0)
        await auth_repo.create_session(user_b_id, tok_b, ttl_hours=1.0)
        await auth_repo.create_session(admin_id, tok_admin, ttl_hours=1.0)
        await session.commit()

    return {
        "suffix": suffix,
        "user_a_id": user_a_id,
        "user_b_id": user_b_id,
        "admin_id": admin_id,
        "cit_a_id": cit_a_id,
        "cit_b_id": cit_b_id,
        "tok_a": tok_a,
        "tok_b": tok_b,
        "tok_admin": tok_admin,
        "headers_a": {"Authorization": f"Bearer {tok_a}"},
        "headers_b": {"Authorization": f"Bearer {tok_b}"},
        "headers_admin": {"Authorization": f"Bearer {tok_admin}"},
    }


async def _cleanup_entities(
    *,
    citizen_ids: list[uuid.UUID],
    user_ids: list[uuid.UUID],
    scheme_ids: list[uuid.UUID] | None = None,
    source_ids: list[uuid.UUID] | None = None,
    submission_ids: list[uuid.UUID] | None = None,
) -> None:
    scheme_ids = scheme_ids or []
    source_ids = source_ids or []
    submission_ids = submission_ids or []
    for cid in citizen_ids:
        await cache.delete(recommendations_key(cid))
    async with _TestSession() as session:
        if citizen_ids:
            fact_ids = (
                await session.execute(
                    select(ProfileFact.fact_id).where(ProfileFact.citizen_id.in_(citizen_ids))
                )
            ).scalars().all()
            if fact_ids:
                await session.execute(
                    delete(ProfileFactProvenance).where(ProfileFactProvenance.fact_id.in_(fact_ids))
                )
            await session.execute(
                delete(ProfileFact).where(ProfileFact.citizen_id.in_(citizen_ids))
            )
            await session.execute(
                delete(EducationRecord).where(EducationRecord.citizen_id.in_(citizen_ids))
            )
            await session.execute(
                delete(CitizenDocument).where(CitizenDocument.citizen_id.in_(citizen_ids))
            )
            await session.execute(
                delete(EligibilityAssessment).where(EligibilityAssessment.citizen_id.in_(citizen_ids))
            )
        if submission_ids:
            await session.execute(
                delete(FormAnswer).where(FormAnswer.submission_id.in_(submission_ids))
            )
            await session.execute(
                delete(FormSubmission).where(FormSubmission.submission_id.in_(submission_ids))
            )
        if scheme_ids:
            from sqlalchemy import update as sa_update

            await session.execute(
                sa_update(SchemeMaster)
                .where(SchemeMaster.scheme_id.in_(scheme_ids))
                .values(active_rule_version_id=None)
            )
            await session.execute(
                delete(EligibilityAssessment).where(EligibilityAssessment.scheme_id.in_(scheme_ids))
            )
            await session.execute(
                delete(SchemeRuleVersion).where(SchemeRuleVersion.scheme_id.in_(scheme_ids))
            )
            await session.execute(
                delete(SchemeRuleCandidate).where(SchemeRuleCandidate.scheme_id.in_(scheme_ids))
            )
            await session.execute(
                delete(SchemeMaster).where(SchemeMaster.scheme_id.in_(scheme_ids))
            )
        if source_ids:
            await session.execute(
                delete(SchemeSourceDocument).where(SchemeSourceDocument.source_id.in_(source_ids))
            )
            await session.execute(
                delete(SchemeSourceResource).where(SchemeSourceResource.source_id.in_(source_ids))
            )
            await session.execute(
                delete(SchemeSource).where(SchemeSource.source_id.in_(source_ids))
            )
        if citizen_ids:
            await session.execute(delete(CitizenMaster).where(CitizenMaster.citizen_id.in_(citizen_ids)))
        if user_ids:
            await session.execute(
                delete(AdminAuditLog).where(AdminAuditLog.actor_user_id.in_(user_ids))
            )
            await session.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            await session.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            await session.execute(delete(UserAccount).where(UserAccount.user_id.in_(user_ids)))
        await session.commit()


@pytest.mark.asyncio
async def test_cache_miss_then_hit_identity_ttl_and_tristate_outcomes():
    """Tests 1, 2, 3, 16, 17, 18: miss->hit, exact payload parity, TTL, expiry recompute,
    stale preservation, SQL reduction, and all 3 outcomes (ELIGIBLE, NOT_ELIGIBLE, INSUFFICIENT_INFORMATION)."""
    env = await _seed_two_citizens_and_admin()
    suffix = env["suffix"]
    cit_a_id = env["cit_a_id"]
    scheme_el_id = uuid.uuid4()
    scheme_nel_id = uuid.uuid4()
    scheme_inf_id = uuid.uuid4()

    async with _TestSession() as session:
        for sid, name, param, op, val in [
            (scheme_el_id, f"Cache Eligible {suffix}", "age", ">=", "18"),
            (scheme_nel_id, f"Cache Ineligible {suffix}", "age", ">=", "80"),
            (scheme_inf_id, f"Cache InfoNeeded {suffix}", f"missing_fact_{suffix}", "==", "YES"),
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
        await session.commit()

    sql_log: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _ctx, _execmany):
        sql_log.append(statement)

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Evaluate Citizen A
            r_eval = await client.post(
                f"/api/v1/eligibility/evaluate/{cit_a_id}",
                headers=env["headers_a"],
            )
            assert r_eval.status_code == 200

            key_a = recommendations_key(cit_a_id)
            assert RECOMMENDATIONS_CACHE_VERSION in key_a
            assert str(cit_a_id) in key_a
            assert await cache.get(key_a) is None

            cache._hits = 0
            cache._misses = 0

            # 1. First request = CACHE MISS
            event.listen(app_engine.sync_engine, "before_cursor_execute", _capture)
            try:
                sql_log.clear()
                r1 = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
                cold_queries = len(sql_log)
            finally:
                event.remove(app_engine.sync_engine, "before_cursor_execute", _capture)

            assert r1.status_code == 200
            d1 = r1.json()
            assert cache._misses == 1
            assert cache._hits == 0
            assert d1["eligible_count"] >= 1
            assert d1["ineligible_count"] >= 1
            assert d1["information_needed_count"] >= 1
            assert d1["is_stale"] is False

            # Verify TTL in Redis is conservative (30..60s -> 45s)
            client_redis = await cache.get_client()
            assert client_redis is not None
            ttl = await client_redis.ttl(key_a)
            assert 1 <= ttl <= RECOMMENDATIONS_CACHE_TTL_SECONDS

            # 2. Second request = CACHE HIT + exact payload match + reduced SQL queries
            event.listen(app_engine.sync_engine, "before_cursor_execute", _capture)
            try:
                sql_log.clear()
                r2 = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
                warm_queries = len(sql_log)
                warm_sql = " ".join(sql_log)
            finally:
                event.remove(app_engine.sync_engine, "before_cursor_execute", _capture)

            assert r2.status_code == 200
            d2 = r2.json()
            assert d2 == d1
            assert cache._hits >= 1
            assert warm_queries < cold_queries
            assert warm_queries <= 5  # auth(2) + ownership(1) + 1 fingerprint query
            assert "JOIN tbl_scheme_master" not in warm_sql

            # 16. Expired cache entries are recomputed
            await client_redis.expire(key_a, 1)
            await asyncio.sleep(1.15)
            misses_before_exp = cache._misses
            r_after_exp = await client.get(
                f"/api/v1/recommendations/{cit_a_id}",
                headers=env["headers_a"],
            )
            assert r_after_exp.status_code == 200
            assert cache._misses == misses_before_exp + 1
            assert r_after_exp.json() == d1

            # 17. Stale assessments remain stale across cache miss -> cache hit
            r_rule_patch = await client.patch(
                f"/api/v1/admin/schemes/{scheme_el_id}/group-combining-operator",
                json={"group_combining_operator": "OR"},
                headers=env["headers_admin"],
            )
            assert r_rule_patch.status_code == 200
            await client_redis.delete(key_a)  # ensure next is a fresh miss
            r_stale_miss = await client.get(
                f"/api/v1/recommendations/{cit_a_id}",
                headers=env["headers_a"],
            )
            assert r_stale_miss.status_code == 200
            ds1 = r_stale_miss.json()
            assert ds1["is_stale"] is True
            assert ds1["requires_reevaluation"] is True
            assert ds1["reevaluation_reason"] == "scheme_rules_updated"

            hits_before_stale = cache._hits
            r_stale_hit = await client.get(
                f"/api/v1/recommendations/{cit_a_id}",
                headers=env["headers_a"],
            )
            assert r_stale_hit.status_code == 200
            assert cache._hits > hits_before_stale
            assert r_stale_hit.json() == ds1
            assert r_stale_hit.json()["is_stale"] is True
    finally:
        await _cleanup_entities(
            citizen_ids=[env["cit_a_id"], env["cit_b_id"]],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
            scheme_ids=[scheme_el_id, scheme_nel_id, scheme_inf_id],
        )


@pytest.mark.asyncio
async def test_cross_citizen_isolation_and_auth_enforcement_with_warm_cache():
    """Test 4: Warm cache must never bypass 401/403 or leak Citizen B's data to Citizen A."""
    env = await _seed_two_citizens_and_admin()
    cit_a_id = env["cit_a_id"]
    cit_b_id = env["cit_b_id"]

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Warm cache for Citizen B
            rb = await client.get(f"/api/v1/recommendations/{cit_b_id}", headers=env["headers_b"])
            assert rb.status_code == 200
            assert rb.json()["citizen_id"] == str(cit_b_id)
            assert await cache.get(recommendations_key(cit_b_id)) is not None

            # Anonymous must receive 401 even when cached
            r_anon = await client.get(f"/api/v1/recommendations/{cit_b_id}")
            assert r_anon.status_code == 401

            # Citizen A must receive 403 for Citizen B even when Citizen B is cached
            r_cross = await client.get(
                f"/api/v1/recommendations/{cit_b_id}",
                headers=env["headers_a"],
            )
            assert r_cross.status_code == 403

            # Citizen A's own recommendations only contain Citizen A's ID
            ra = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert ra.status_code == 200
            assert ra.json()["citizen_id"] == str(cit_a_id)
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a_id, cit_b_id],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_citizen_mutations_invalidate_only_affected_citizen_and_reevaluate():
    """Tests 5, 6, 7, 8, 9, 13: profile update, education CRUD, normalization (insert + in-place
    ProfileFact update), direct DB ProfileFact insert/in-place update, eligibility reevaluation,
    and citizen document upload/delete."""
    env = await _seed_two_citizens_and_admin()
    suffix = env["suffix"]
    cit_a_id = env["cit_a_id"]
    cit_b_id = env["cit_b_id"]
    scheme_id = uuid.uuid4()
    submission_id = uuid.uuid4()

    async with _TestSession() as session:
        s = SchemeMaster(
            scheme_id=scheme_id,
            scheme_name=f"Citizen Mut Scheme {suffix}",
            scheme_category="EDUCATION",
            status="ACTIVE",
        )
        session.add(s)
        await session.flush()
        session.add(
            SchemeDocumentMaster(
                scheme_id=scheme_id,
                document_type="AADHAAR",
                mandatory_flag=True,
            )
        )
        g = SchemeRuleGroup(scheme_id=scheme_id, group_name="G1", intra_group_operator="AND", group_priority=1)
        session.add(g)
        await session.flush()
        session.add(
            SchemeEligibilityRule(
                scheme_id=scheme_id,
                group_id=g.group_id,
                parameter_name="age",
                operator=">=",
                required_value="18",
            )
        )

        # Locate active GENERAL_CITIZEN_PROFILE form + annual_income question for normalization test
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
        q_income = (
            await session.execute(
                select(FormQuestion)
                .where(FormQuestion.profile_field == "annual_income")
                .limit(1)
            )
        ).scalar_one()
        sub = FormSubmission(
            submission_id=submission_id,
            citizen_id=cit_a_id,
            form_id=form.form_id,
            form_version=form.version,
            status="COMPLETED",
            completion_percentage=100,
        )
        session.add(sub)
        await session.flush()
        session.add(
            FormAnswer(
                submission_id=submission_id,
                question_id=q_income.question_id,
                answer_number=42000,
                source="USER_INPUT",
            )
        )
        await session.commit()

    uploaded_doc_id: uuid.UUID | None = None
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Evaluate both citizens and warm both caches
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_b_id}", headers=env["headers_b"])).status_code == 200

            async def _warm_both():
                ra = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
                rb = await client.get(f"/api/v1/recommendations/{cit_b_id}", headers=env["headers_b"])
                assert ra.status_code == 200 and rb.status_code == 200
                assert await cache.get(recommendations_key(cit_a_id)) is not None
                assert await cache.get(recommendations_key(cit_b_id)) is not None
                return ra.json()

            # 5. Profile update invalidates only Citizen A
            await _warm_both()
            await asyncio.sleep(0.02)
            r_prof = await client.put(
                f"/api/v1/citizens/{cit_a_id}",
                json={"full_name": "Rec Citizen A Edited"},
                headers=env["headers_a"],
            )
            assert r_prof.status_code == 200
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is not None
            ra_after_prof = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert ra_after_prof.json()["is_stale"] is True
            assert ra_after_prof.json()["reevaluation_reason"] == "profile_updated"

            # 9. Eligibility reevaluation invalidates Citizen A only and clears staleness
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is not None
            d_reeval = await _warm_both()
            assert d_reeval["is_stale"] is False

            # 6. Education CRUD (create -> update -> delete) invalidates Citizen A only
            await asyncio.sleep(0.02)
            r_edu_add = await client.post(
                f"/api/v1/citizens/{cit_a_id}/education",
                json={"level": "GRADUATE", "is_current": True, "percentage": 82.5},
                headers=env["headers_a"],
            )
            assert r_edu_add.status_code == 201
            edu_id = r_edu_add.json()["record_id"]
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is not None
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            await _warm_both()

            await asyncio.sleep(0.02)
            r_edu_upd = await client.put(
                f"/api/v1/citizens/{cit_a_id}/education/{edu_id}",
                json={"percentage": 88.0},
                headers=env["headers_a"],
            )
            assert r_edu_upd.status_code == 200
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is not None
            await _warm_both()

            await asyncio.sleep(0.02)
            r_edu_del = await client.delete(
                f"/api/v1/citizens/{cit_a_id}/education/{edu_id}",
                headers=env["headers_a"],
            )
            assert r_edu_del.status_code == 200
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is not None

            # Re-evaluate and warm
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            await _warm_both()

            # 7 & 8 (HTTP path). Normalization inserts/updates ProfileFacts -> invalidates Citizen A only
            await asyncio.sleep(0.02)
            r_norm = await client.post(
                f"/api/v1/forms/submissions/{submission_id}/normalize",
                json={"citizen_id": str(cit_a_id)},
                headers=env["headers_a"],
            )
            assert r_norm.status_code == 200
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is not None

            # Re-evaluate and warm
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            await _warm_both()

            # 7 (Out-of-band DB ProfileFact insert) -> freshness fingerprint catches & recomputes
            await asyncio.sleep(0.02)
            fact_code = f"direct_ins_{suffix}"
            async with _TestSession() as session:
                session.add(
                    ProfileFact(
                        citizen_id=cit_a_id,
                        fact_code=fact_code,
                        fact_value="INITIAL",
                        data_type="STRING",
                        source="USER_INPUT",
                    )
                )
                await session.commit()
            r_after_ins = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert r_after_ins.status_code == 200
            assert r_after_ins.json()["is_stale"] is True
            assert r_after_ins.json()["reevaluation_reason"] == "profile_updated"

            # Re-evaluate & warm
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            await _warm_both()

            # 8 (Out-of-band in-place ProfileFact update with unchanged created_at) -> caught by fingerprint
            await asyncio.sleep(0.02)
            async with _TestSession() as session:
                pf = (
                    await session.execute(
                        select(ProfileFact).where(
                            ProfileFact.citizen_id == cit_a_id,
                            ProfileFact.fact_code == fact_code,
                            ProfileFact.effective_until.is_(None),
                        )
                    )
                ).scalar_one()
                pf.fact_value = "UPDATED_IN_PLACE"
                await session.commit()
            r_after_inplace = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert r_after_inplace.status_code == 200
            assert r_after_inplace.json()["is_stale"] is True
            assert r_after_inplace.json()["reevaluation_reason"] == "profile_updated"

            # Re-evaluate & warm before document mutations
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            d_before_doc = await _warm_both()
            target_before = next(
                x for x in d_before_doc["eligible_schemes"] if x["scheme"]["scheme_id"] == str(scheme_id)
            )
            assert target_before["document_status"] == "MISSING_DOCUMENTS"

            # 13. Document upload invalidates Citizen A only and updates document_status to COMPLETE
            pdf_b64 = base64.b64encode(b"%PDF-1.4\naadhaar card citizen A\n%%EOF").decode()
            r_up = await client.post(
                f"/api/v1/documents/upload/{cit_a_id}",
                json={
                    "requirement_type": "AADHAAR",
                    "filename": "aadhaar_a.pdf",
                    "content_type": "application/pdf",
                    "content_base64": pdf_b64,
                },
                headers=env["headers_a"],
            )
            assert r_up.status_code == 200
            uploaded_doc_id = uuid.UUID(r_up.json()["document_id"])
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is not None

            d_after_up = await _warm_both()
            target_after_up = next(
                x for x in d_after_up["eligible_schemes"] if x["scheme"]["scheme_id"] == str(scheme_id)
            )
            assert target_after_up["document_status"] == "COMPLETE"

            # Document delete invalidates Citizen A only and reverts document_status to MISSING_DOCUMENTS
            r_del = await client.delete(
                f"/api/v1/documents/{cit_a_id}/{uploaded_doc_id}",
                headers=env["headers_a"],
            )
            assert r_del.status_code == 200
            uploaded_doc_id = None
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is not None

            r_after_del = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            target_after_del = next(
                x for x in r_after_del.json()["eligible_schemes"] if x["scheme"]["scheme_id"] == str(scheme_id)
            )
            assert target_after_del["document_status"] == "MISSING_DOCUMENTS"
    finally:
        if uploaded_doc_id is not None:
            from app.services.document_service import DocumentService
            async with _TestSession() as session:
                await DocumentService(session).delete_document(cit_a_id, uploaded_doc_id)
        await _cleanup_entities(
            citizen_ids=[cit_a_id, cit_b_id],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
            scheme_ids=[scheme_id],
            submission_ids=[submission_id],
        )


@pytest.mark.asyncio
async def test_admin_scheme_rule_document_publish_and_rollback_invalidations():
    """Tests 10, 11, 12: scheme create/archive/restore, rule/document CRUD,
    rule-version publish, and rule-version rollback all invalidate/refresh recommendations."""
    env = await _seed_two_citizens_and_admin()
    suffix = env["suffix"]
    cit_a_id = env["cit_a_id"]
    cit_b_id = env["cit_b_id"]
    scheme_id = uuid.uuid4()
    created_scheme_id: uuid.UUID | None = None
    source_id = uuid.uuid4()
    resource_id = uuid.uuid4()
    src_doc_id = uuid.uuid4()

    v1_tree = canonicalize_tree(
        {
            "type": "group",
            "operator": "AND",
            "children": [
                {
                    "type": "condition",
                    "parameter_name": "age",
                    "operator": ">=",
                    "required_value": "18",
                    "rule_description": "Age >= 18",
                }
            ],
        }
    )
    from app.schemas.rule_candidate import CandidateCondition, CandidateGroup

    v2_cand_tree = CandidateGroup(
        node_id=f"root-{suffix}",
        operator="AND",
        children=[
            CandidateCondition(
                node_id=f"cond-{suffix}",
                parameter_name="age",
                operator=">=",
                required_value="25",
                rule_description="Age >= 25",
            )
        ],
    ).model_dump()

    async with _TestSession() as session:
        s = SchemeMaster(
            scheme_id=scheme_id,
            scheme_name=f"Admin Inv Scheme {suffix}",
            scheme_category="EDUCATION",
            status="ACTIVE",
        )
        session.add(s)
        await session.flush()
        v1 = SchemeRuleVersion(
            scheme_id=scheme_id,
            version_number=1,
            status="ACTIVE",
            rule_tree=v1_tree,
            tree_hash=hash_rule_tree(v1_tree),
            change_summary="Initial v1",
            published_by_user_id=env["admin_id"],
            approved_by_user_id=env["admin_id"],
        )
        session.add(v1)
        await session.flush()
        s.active_rule_version_id = v1.version_id

        src = SchemeSource(
            source_id=source_id,
            source_name=f"Publish Source {suffix}",
            source_type="GOVERNMENT_PORTAL",
            base_url="https://example.gov.in",
        )
        res = SchemeSourceResource(
            resource_id=resource_id,
            source_id=source_id,
            resource_name="Rules PDF",
            resource_url=f"https://example.gov.in/{suffix}.pdf",
            resource_type="PDF",
        )
        sdoc = SchemeSourceDocument(
            source_document_id=src_doc_id,
            source_id=source_id,
            scheme_id=scheme_id,
            resource_id=resource_id,
            document_name="Rules Doc",
            document_url=f"https://example.gov.in/{suffix}",
            version=1,
        )
        cand = SchemeRuleCandidate(
            source_document_id=src_doc_id,
            scheme_id=scheme_id,
            resource_id=resource_id,
            parameter_name="age",
            operator=">=",
            required_value="25",
            raw_extraction_payload=v2_cand_tree,
            source_text="Age >= 25",
            extraction_method="NLP_RULE_BASED",
            status="APPROVED",
            reviewed_by_user_id=env["admin_id"],
        )
        session.add_all([src, res, sdoc, cand])
        await session.commit()
        v1_id = v1.version_id
        cand_id = cand.candidate_id

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_b_id}", headers=env["headers_b"])).status_code == 200

            async def _warm():
                assert (await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])).status_code == 200
                assert (await client.get(f"/api/v1/recommendations/{cit_b_id}", headers=env["headers_b"])).status_code == 200
                assert await cache.get(recommendations_key(cit_a_id)) is not None
                assert await cache.get(recommendations_key(cit_b_id)) is not None

            # 10a. Archive scheme -> invalidates all citizen recommendation caches
            await _warm()
            r_arch = await client.post(
                f"/api/v1/admin/schemes/{scheme_id}/archive",
                headers=env["headers_admin"],
            )
            assert r_arch.status_code == 200
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is None

            r_while_inactive = await client.get(
                f"/api/v1/recommendations/{cit_a_id}",
                headers=env["headers_a"],
            )
            returned_ids = [
                x["scheme"]["scheme_id"]
                for x in (
                    r_while_inactive.json()["eligible_schemes"]
                    + r_while_inactive.json()["ineligible_schemes"]
                    + r_while_inactive.json()["information_needed_schemes"]
                )
            ]
            assert str(scheme_id) not in returned_ids

            # 10b. Restore scheme -> invalidates all citizen caches
            await _warm()
            r_rest = await client.post(
                f"/api/v1/admin/schemes/{scheme_id}/restore",
                headers=env["headers_admin"],
            )
            assert r_rest.status_code == 200
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is None

            # 10c. Create new ACTIVE scheme -> invalidates and triggers new_schemes_available
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            await _warm()
            r_create = await client.post(
                "/api/v1/admin/schemes",
                json={"scheme_name": f"New Active {suffix}", "scheme_category": "EDUCATION", "status": "ACTIVE"},
                headers=env["headers_admin"],
            )
            assert r_create.status_code == 201
            created_scheme_id = uuid.UUID(r_create.json()["scheme_id"])
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is None
            r_new_avail = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert r_new_avail.json()["requires_reevaluation"] is True
            assert r_new_avail.json()["reevaluation_reason"] == "new_schemes_available"

            # Remove created scheme to reset baseline
            assert (await client.delete(f"/api/v1/admin/schemes/{created_scheme_id}", headers=env["headers_admin"])).status_code == 200
            created_scheme_id = None
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200

            # 11. Rule group + rule + scheme document mutations invalidate all citizen caches
            await _warm()
            r_grp = await client.post(
                f"/api/v1/admin/schemes/{scheme_id}/rule-groups",
                json={"group_name": "Extra Group", "intra_group_operator": "AND", "group_priority": 2},
                headers=env["headers_admin"],
            )
            assert r_grp.status_code == 201
            grp_id = r_grp.json()["group_id"]
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is None

            await _warm()
            r_rule = await client.post(
                f"/api/v1/admin/schemes/{scheme_id}/rules",
                json={
                    "group_id": grp_id,
                    "parameter_name": "annual_income",
                    "operator": "<=",
                    "required_value": "500000",
                },
                headers=env["headers_admin"],
            )
            assert r_rule.status_code == 201
            assert await cache.get(recommendations_key(cit_a_id)) is None

            await _warm()
            r_sdoc = await client.post(
                f"/api/v1/admin/schemes/{scheme_id}/documents",
                json={"document_type": "INCOME_CERTIFICATE", "mandatory_flag": True},
                headers=env["headers_admin"],
            )
            assert r_sdoc.status_code == 201
            assert await cache.get(recommendations_key(cit_a_id)) is None

            # Re-evaluate cleanly against v1 before rule-version publish
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            await _warm()

            # 12a. Publish v2 -> invalidates all citizen caches and marks assessments stale
            r_pub = await client.post(
                f"/api/v1/admin/rule-candidates/{cand_id}/publish",
                json={"change_summary": "Raise age to 25"},
                headers=env["headers_admin"],
            )
            assert r_pub.status_code == 200
            assert await cache.get(recommendations_key(cit_a_id)) is None
            assert await cache.get(recommendations_key(cit_b_id)) is None
            v2_id = uuid.UUID(r_pub.json()["version_id"])

            r_after_pub = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert r_after_pub.json()["is_stale"] is True
            assert r_after_pub.json()["reevaluation_reason"] == "scheme_rules_updated"

            # Re-evaluate against v2, warm cache, then simulate rollback to v1
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            await _warm()
            assert (await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])).json()["is_stale"] is False

            # 12b. Rollback SchemeMaster.active_rule_version_id back to v1
            async with _TestSession() as session:
                scheme_row = await session.get(SchemeMaster, scheme_id)
                v1_row = await session.get(SchemeRuleVersion, v1_id)
                v2_row = await session.get(SchemeRuleVersion, v2_id)
                v2_row.status = "SUPERSEDED"
                v1_row.status = "ACTIVE"
                scheme_row.active_rule_version_id = v1_id
                await session.commit()

            r_after_rb = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert r_after_rb.status_code == 200
            assert r_after_rb.json()["is_stale"] is True
            assert r_after_rb.json()["reevaluation_reason"] == "scheme_rules_updated"
    finally:
        ids = [scheme_id] + ([created_scheme_id] if created_scheme_id else [])
        await _cleanup_entities(
            citizen_ids=[cit_a_id, cit_b_id],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
            scheme_ids=ids,
            source_ids=[source_id],
        )


@pytest.mark.asyncio
async def test_failed_transaction_does_not_invalidate_and_redis_outage_falls_back():
    """Tests 14 & 15: failed commit/mutation leaves cache intact; Redis outage degrades safely to DB."""
    env = await _seed_two_citizens_and_admin()
    cit_a_id = env["cit_a_id"]

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            r_warm = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert r_warm.status_code == 200
            key_a = recommendations_key(cit_a_id)
            assert await cache.get(key_a) is not None

            # 14a. Simulated DB commit failure on PUT /citizens/{id} must NOT invalidate Redis cache
            with patch(
                "app.database.AsyncSession.commit",
                AsyncMock(side_effect=RuntimeError("simulated commit failure")),
            ), pytest.raises(RuntimeError, match="simulated commit failure"):
                await client.put(
                    f"/api/v1/citizens/{cit_a_id}",
                    json={"full_name": "Should Rollback"},
                    headers=env["headers_a"],
                )
            still_cached = await cache.get(key_a)
            assert still_cached is not None
            assert still_cached["citizen_id"] == str(cit_a_id)

            # 14b. Simulated DB commit failure on DocumentService.upload_document must NOT invalidate cache
            from app.services.document_service import DocumentService
            pdf_b64 = base64.b64encode(b"%PDF-1.4\naadhaar test\n%%EOF").decode()
            async with _TestSession() as session:
                svc = DocumentService(session)
                with patch.object(
                    session,
                    "commit",
                    AsyncMock(side_effect=RuntimeError("simulated upload commit error")),
                ), pytest.raises(RuntimeError, match="simulated upload commit error"):
                    await svc.upload_document(
                        citizen_id=cit_a_id,
                        requirement_type="AADHAAR",
                        filename="aadhaar_fail.pdf",
                        content_type="application/pdf",
                        content_base64=pdf_b64,
                    )
            assert await cache.get(key_a) is not None

            # 15. Redis outage falls back transparently to PostgreSQL with 200 OK
            class BrokenRedis:
                async def get(self, key):
                    raise ConnectionError("redis down")

                async def set(self, key, value, ex=None):
                    raise ConnectionError("redis down")

                async def delete(self, *keys):
                    raise ConnectionError("redis down")

                def scan_iter(self, match=None):
                    raise ConnectionError("redis down")

            with patch.object(cache, "get_client", AsyncMock(return_value=BrokenRedis())):
                r_fallback = await client.get(
                    f"/api/v1/recommendations/{cit_a_id}",
                    headers=env["headers_a"],
                )
            assert r_fallback.status_code == 200
            assert r_fallback.json() == r_warm.json()
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a_id, env["cit_b_id"]],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_repeated_profile_get_does_not_invalidate_recommendations_cache_while_mutations_and_freshness_do():
    """
    P2-C1 Phase 3 regression:
    1. Repeated GET /citizens/{id} must NOT invalidate recommendations cache or bump citizen epoch.
    2. Profile mutation (PUT /citizens/{id}) invalidates only the owning citizen's cache.
    3. Rolled-back mutation does NOT invalidate cached recommendations.
    4. Citizen isolation holds across profile GETs and mutations.
    5. In-place ProfileFact freshness updates continue to trigger recomputation.
    """
    from app.services.cache_service import recommendations_citizen_epoch_key

    env = await _seed_two_citizens_and_admin()
    cit_a_id = env["cit_a_id"]
    cit_b_id = env["cit_b_id"]
    key_a = recommendations_key(cit_a_id)
    key_b = recommendations_key(cit_b_id)
    epoch_a_key = recommendations_citizen_epoch_key(cit_a_id)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_b_id}", headers=env["headers_b"])).status_code == 200

            r_warm_a = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            r_warm_b = await client.get(f"/api/v1/recommendations/{cit_b_id}", headers=env["headers_b"])
            assert r_warm_a.status_code == 200
            assert r_warm_b.status_code == 200
            assert await cache.get(key_a) is not None
            assert await cache.get(key_b) is not None
            epoch_before = await cache.get_epoch(epoch_a_key)
            inv_before = cache._invalidations

            # 1. Repeated read-only GET /citizens/{id} must leave recommendations cache & epoch untouched
            for _ in range(5):
                r_prof = await client.get(f"/api/v1/citizens/{cit_a_id}", headers=env["headers_a"])
                assert r_prof.status_code == 200
                assert r_prof.json()["citizen_id"] == str(cit_a_id)

            assert cache._invalidations == inv_before
            assert await cache.get_epoch(epoch_a_key) == epoch_before
            assert await cache.get(key_a) is not None
            assert await cache.get(key_b) is not None

            # Subsequent /recommendations/{id} is a pure cache hit (zero extra recommendation compute SQL)
            hits_before = cache._hits
            misses_before = cache._misses
            r_hit_a = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert r_hit_a.status_code == 200
            assert r_hit_a.json() == r_warm_a.json()
            assert cache._hits == hits_before + 1
            assert cache._misses == misses_before

            # 2. Mutating PUT /citizens/{id} invalidates Citizen A only; Citizen B stays intact
            r_upd = await client.put(
                f"/api/v1/citizens/{cit_a_id}",
                json={"full_name": "Updated Citizen Alpha"},
                headers=env["headers_a"],
            )
            assert r_upd.status_code == 200
            assert await cache.get(key_a) is None
            assert int(await cache.get_epoch(epoch_a_key)) > int(epoch_before)
            assert await cache.get(key_b) is not None

            # Re-warm Citizen A and verify isolation
            r_rewarm_a = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert r_rewarm_a.status_code == 200
            assert r_rewarm_a.json()["citizen_id"] == str(cit_a_id)
            assert (await client.get(f"/api/v1/recommendations/{cit_b_id}", headers=env["headers_b"])).json()["citizen_id"] == str(cit_b_id)

            # 3. Rolled-back mutation does NOT invalidate cached recommendations
            epoch_warm = await cache.get_epoch(epoch_a_key)
            with patch(
                "app.database.AsyncSession.commit",
                AsyncMock(side_effect=RuntimeError("rollback put test")),
            ), pytest.raises(RuntimeError, match="rollback put test"):
                await client.put(
                    f"/api/v1/citizens/{cit_a_id}",
                    json={"full_name": "Must Rollback"},
                    headers=env["headers_a"],
                )
            assert await cache.get(key_a) is not None
            assert await cache.get_epoch(epoch_a_key) == epoch_warm

            # 4. In-place ProfileFact timestamp advance without cache delete still triggers stale recompute
            from sqlalchemy import update as sa_update

            async with _TestSession() as session:
                future_ts = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5)
                await session.execute(
                    sa_update(ProfileFact)
                    .where(
                        ProfileFact.citizen_id == cit_a_id,
                        ProfileFact.fact_code == "ANNUAL_INCOME",
                        ProfileFact.effective_until.is_(None),
                    )
                    .values(fact_value="35000", updated_at=future_ts)
                )
                await session.commit()

            r_fresh_a = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert r_fresh_a.status_code == 200
            fresh_body = r_fresh_a.json()
            assert fresh_body["citizen_id"] == str(cit_a_id)
            assert fresh_body["is_stale"] is True
            assert fresh_body["requires_reevaluation"] is True
            assert fresh_body["reevaluation_reason"] == "profile_updated"
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a_id, cit_b_id],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )


@pytest.mark.asyncio
async def test_precompressed_serialization_headers_equivalence_and_no_double_gzip():
    """
    P2-C2 regression:
    1. GZip and identity clients get identical JSON matching RecommendationsResponse schema
       and preserving all frontend-consumed fields (`documents`, `scheme_documents`,
       `evaluation_details`, `gap_analysis`, `alternative_schemes`, etc.).
    2. Content-Encoding, Content-Type, and Vary headers are set properly for gzip vs identity
       (including `gzip;q=0` and omitted Accept-Encoding).
    3. GZipMiddleware does NOT double-compress pre-compressed responses.
    4. Redis envelope retains metadata (`cache_version`, `citizen_id`, `freshness_fingerprint`)
       and handles legacy `"response"` / `"response_json"` fallback entries cleanly.
    5. Concurrent misses/hits preserve citizen isolation and freshness checks.
    """
    import gzip as stdlib_gzip
    import json as stdlib_json
    from app.schemas.assessment import RecommendationsResponse

    env = await _seed_two_citizens_and_admin()
    cit_a_id = env["cit_a_id"]
    cit_b_id = env["cit_b_id"]
    key_a = recommendations_key(cit_a_id)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_a_id}", headers=env["headers_a"])).status_code == 200
            assert (await client.post(f"/api/v1/eligibility/evaluate/{cit_b_id}", headers=env["headers_b"])).status_code == 200

            # 1. Cold miss with Accept-Encoding: gzip
            r_miss_gz = await client.get(
                f"/api/v1/recommendations/{cit_a_id}",
                headers={**env["headers_a"], "Accept-Encoding": "gzip, deflate"},
            )
            assert r_miss_gz.status_code == 200
            assert r_miss_gz.headers.get("content-encoding") == "gzip"
            assert "accept-encoding" in r_miss_gz.headers.get("vary", "").lower()
            assert r_miss_gz.headers.get("content-type", "").startswith("application/json")
            miss_data = r_miss_gz.json()
            RecommendationsResponse.model_validate(miss_data)

            # Verify Redis envelope metadata & compact gzip storage
            cached_env = await cache.get(key_a)
            assert isinstance(cached_env, dict)
            assert cached_env["cache_version"] == RECOMMENDATIONS_CACHE_VERSION
            assert cached_env["citizen_id"] == str(cit_a_id)
            assert isinstance(cached_env.get("freshness_fingerprint"), str)
            assert isinstance(cached_env.get("response_gzip_b64"), str)

            # 2. Warm hit with Accept-Encoding: gzip (spy on GZipMiddleware to prove NO double compression)
            with patch("starlette.middleware.gzip.gzip.GzipFile.write") as spy_gz_write:
                # Capture raw ASGI wire bytes by invoking app directly through ASGI transport without auto-decode
                captured_headers: dict[str, str] = {}
                captured_body = bytearray()

                async def _receive():
                    return {"type": "http.request", "body": b"", "more_body": False}

                async def _send(msg):
                    if msg["type"] == "http.response.start":
                        for hk, hv in msg["headers"]:
                            captured_headers[hk.decode("latin1").lower()] = hv.decode("latin1")
                    elif msg["type"] == "http.response.body":
                        captured_body.extend(msg.get("body", b""))

                scope = {
                    "type": "http",
                    "asgi": {"version": "3.0"},
                    "http_version": "1.1",
                    "method": "GET",
                    "scheme": "http",
                    "path": f"/api/v1/recommendations/{cit_a_id}",
                    "raw_path": f"/api/v1/recommendations/{cit_a_id}".encode("ascii"),
                    "query_string": b"",
                    "headers": [
                        (b"authorization", env["headers_a"]["Authorization"].encode("latin1")),
                        (b"accept-encoding", b"gzip"),
                    ],
                }
                await app(scope, _receive, _send)

                assert spy_gz_write.call_count == 0
                assert captured_headers.get("content-encoding") == "gzip"
                assert "accept-encoding" in captured_headers.get("vary", "").lower()
                # Decompressing ONCE must produce valid JSON (not nested gzip bytes!)
                decompressed_once = stdlib_gzip.decompress(bytes(captured_body))
                assert not decompressed_once.startswith(b"\x1f\x8b")
                assert stdlib_json.loads(decompressed_once.decode("utf-8")) == miss_data

            # 3. Identity client, non-gzip client (`br`), and omitted Accept-Encoding never get gzip bytes;
            #    endpoint helper `_accepts_gzip` also explicitly rejects `gzip;q=0`.
            from starlette.requests import Request as StarletteRequest
            from app.api.v1.recommendations import _accepts_gzip

            q0_req = StarletteRequest(
                {
                    "type": "http",
                    "headers": [(b"accept-encoding", b"gzip;q=0, identity")],
                }
            )
            assert _accepts_gzip(q0_req) is False

            for enc_hdr in (
                {"Accept-Encoding": "identity"},
                {"Accept-Encoding": "br"},
                {},
            ):
                req_hdrs = {**env["headers_a"], **enc_hdr}
                if not enc_hdr:
                    # Bypass httpx default Accept-Encoding using raw ASGI scope
                    raw_hdrs = {}
                    raw_body = bytearray()

                    async def _recv_id():
                        return {"type": "http.request", "body": b"", "more_body": False}

                    async def _send_id(msg):
                        if msg["type"] == "http.response.start":
                            for hk, hv in msg["headers"]:
                                raw_hdrs[hk.decode("latin1").lower()] = hv.decode("latin1")
                        elif msg["type"] == "http.response.body":
                            raw_body.extend(msg.get("body", b""))

                    await app(
                        {
                            "type": "http",
                            "asgi": {"version": "3.0"},
                            "http_version": "1.1",
                            "method": "GET",
                            "scheme": "http",
                            "path": f"/api/v1/recommendations/{cit_a_id}",
                            "raw_path": f"/api/v1/recommendations/{cit_a_id}".encode("ascii"),
                            "query_string": b"",
                            "headers": [
                                (b"authorization", env["headers_a"]["Authorization"].encode("latin1")),
                            ],
                        },
                        _recv_id,
                        _send_id,
                    )
                    assert "content-encoding" not in raw_hdrs
                    assert "accept-encoding" in raw_hdrs.get("vary", "").lower()
                    assert stdlib_json.loads(raw_body.decode("utf-8")) == miss_data
                else:
                    r_id = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=req_hdrs)
                    assert r_id.status_code == 200
                    assert "content-encoding" not in r_id.headers
                    assert "accept-encoding" in r_id.headers.get("vary", "").lower()
                    assert r_id.json() == miss_data

            # 4. Frontend-consumed fields & legacy `documents` field remain intact
            all_items = (
                miss_data["eligible_schemes"]
                + miss_data["ineligible_schemes"]
                + miss_data["information_needed_schemes"]
            )
            assert len(all_items) == miss_data["total_schemes_evaluated"] > 0
            sample_item = all_items[0]
            for required_key in (
                "scheme",
                "eligibility_result",
                "eligibility_status",
                "is_stale",
                "rule_match_score",
                "matched_rules",
                "failed_rules",
                "reason",
                "evaluation_details",
                "documents",
                "scheme_documents",
                "gap_analysis",
                "alternative_schemes",
                "missing_critical_facts",
                "recommendation_explanation",
            ):
                assert required_key in sample_item

            # 5. Legacy `"response"` dict cache entry compatibility fallback
            legacy_env = {
                "cache_version": RECOMMENDATIONS_CACHE_VERSION,
                "citizen_id": str(cit_a_id),
                "freshness_fingerprint": cached_env["freshness_fingerprint"],
                "response": miss_data,
            }
            await cache.set(key_a, legacy_env, ttl=RECOMMENDATIONS_CACHE_TTL_SECONDS)
            r_legacy = await client.get(f"/api/v1/recommendations/{cit_a_id}", headers=env["headers_a"])
            assert r_legacy.status_code == 200
            assert r_legacy.json() == miss_data

            # 6. Concurrent mixed gzip/identity requests preserve strict citizen isolation
            await _reset_cache()
            mixed_resps = await asyncio.gather(
                *[
                    client.get(
                        f"/api/v1/recommendations/{cit_a_id if i % 2 == 0 else cit_b_id}",
                        headers={
                            **(env["headers_a"] if i % 2 == 0 else env["headers_b"]),
                            "Accept-Encoding": "gzip" if i % 3 == 0 else "identity",
                        },
                    )
                    for i in range(12)
                ]
            )
            for idx, resp in enumerate(mixed_resps):
                assert resp.status_code == 200
                expected_cid = str(cit_a_id if idx % 2 == 0 else cit_b_id)
                assert resp.json()["citizen_id"] == expected_cid
    finally:
        await _cleanup_entities(
            citizen_ids=[cit_a_id, cit_b_id],
            user_ids=[env["user_a_id"], env["user_b_id"], env["admin_id"]],
        )
