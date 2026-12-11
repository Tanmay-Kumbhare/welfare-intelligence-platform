"""
Phase 5B-2 — Admin Fact Verification, Conflict Resolution, and Canonical Sync Tests.

Covers all required workflows end-to-end against isolated PostgreSQL 16
(127.0.0.1:5435/vidyasetu_test) and Redis DB 15:
  1. Pending review queue & pagination & filtering (`citizen_id`, `status`,
     `has_conflict`, `fact_code`) without N+1 issues.
  2. Fact detail & citizen facts/conflicts retrieval (`GET /facts/{fact_id}`,
     `GET /citizens/{citizen_id}/facts?conflicts_only=...`).
  3. Admin verification (`POST /verify`), approved_value validation, and
     `ADMIN_VERIFIED` provenance creation.
  4. Admin rejection (`POST /reject`), mandatory reason enforcement (`422`),
     and fact_value / prior provenance preservation.
  5. Conflict resolution (`KEEP_EXISTING`, `ACCEPT_DOCUMENT`, `REJECT_CANDIDATE`)
     with strict target validation (`422` for unrelated IDs) and preserved
     historical provenance for both accepted and rejected values.
  6. Canonical singleton profile synchronization (`ANNUAL_INCOME`, `DISTRICT`,
     `SOCIAL_CATEGORY`) + identity field safety (`FULL_NAME` not overwriting
     `CitizenMaster.full_name`) and fact-only codes (`ROLL_NUMBER`).
  7. `AdminAuditService` records (`PROFILE_FACT_VERIFIED`,
     `PROFILE_FACT_REJECTED`, `PROFILE_FACT_CONFLICT_RESOLVED`,
     `CANONICAL_PROFILE_SYNCED_FROM_FACT`).
  8. Post-commit Redis cache invalidation (`citizen_facts_key`, `citizen_key`,
     recommendations epoch, admin stats epoch).
  9. Authorization (`401` anonymous, `403` non-admin citizen), ownership/target
     safety (`404` nonexistent or mismatched `expected_citizen_id`), and FSM
     state-transition guards (`409` on repeated or contradictory transitions).
 10. Eligibility integration: unverified/rejected facts ignored; verified facts
     unlock eligibility via both canonical fallback and `load_all_active_facts`.
 11. Transaction rollback atomicity when audit logging raises an error.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload
from sqlalchemy.pool import NullPool

from app.cache import (
    ADMIN_STATS_CACHE_VERSION,
    RECOMMENDATIONS_CACHE_VERSION,
    admin_stats_key,
    cache,
    citizen_facts_key,
    citizen_key,
    recommendations_citizen_epoch_key,
    recommendations_key,
)
from app.config import get_settings
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.citizen import (
    CitizenMaster,
    DemographicProfile,
    FinancialProfile,
    LocationProfile,
)
from app.models.document import CitizenDocument
from app.models.profile_fact import ProfileFact, ProfileFactProvenance
from app.models.scheme import SchemeEligibilityRule, SchemeMaster, SchemeRuleGroup
from app.repositories.auth_repository import AuthRepository
from app.repositories.profile_repository import ProfileRepository
from app.services.admin_audit_service import AdminAuditService
from app.services.eligibility_engine import EligibilityEngine

_test_engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture(scope="module")
def client():
    from app.main import app

    with TestClient(app) as c:
        yield c


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_user_and_citizen(
    roles: tuple[str, ...] = ("ADMIN",),
    *,
    with_citizen: bool = False,
    full_name: str = "Original Citizen Name",
    annual_income: Decimal | None = None,
    social_category: str | None = None,
    district: str | None = None,
) -> dict:
    email = f"fact.review.{uuid.uuid4().hex[:10]}@example.com"
    out: dict = {}

    async def _create():
        async with _TestSession() as s:
            user = UserAccount(email=email, provider="LOCAL", password_hash="x")
            s.add(user)
            await s.flush()
            for role in roles:
                s.add(UserRole(user_id=user.user_id, role=role))
            token = uuid.uuid4().hex + uuid.uuid4().hex
            await AuthRepository(s).create_session(user.user_id, token, ttl_hours=2)

            citizen_id = None
            if with_citizen:
                citizen = CitizenMaster(
                    full_name=full_name,
                    date_of_birth=date(1998, 5, 14),
                    gender="FEMALE",
                    email_id=email,
                    citizen_type="STUDENT",
                    owning_user_id=user.user_id,
                    profile_version=1,
                )
                s.add(citizen)
                await s.flush()
                s.add(
                    DemographicProfile(
                        citizen_id=citizen.citizen_id,
                        social_category=social_category,
                    )
                )
                s.add(
                    FinancialProfile(
                        citizen_id=citizen.citizen_id,
                        annual_income=annual_income,
                        is_bpl_card_holder=False,
                        is_income_tax_payer=False,
                    )
                )
                s.add(
                    LocationProfile(
                        citizen_id=citizen.citizen_id,
                        state="MAHARASHTRA",
                        district=district,
                    )
                )
                citizen_id = citizen.citizen_id

            await s.commit()
            out["user_id"] = user.user_id
            out["token"] = token
            out["email"] = email
            out["citizen_id"] = citizen_id

    _run(_create())
    return out


def _cleanup(
    *,
    user_ids: list[uuid.UUID] | None = None,
    citizen_ids: list[uuid.UUID] | None = None,
    scheme_ids: list[uuid.UUID] | None = None,
    fact_ids: list[uuid.UUID] | None = None,
) -> None:
    u_ids = [u for u in (user_ids or []) if u is not None]
    c_ids = [c for c in (citizen_ids or []) if c is not None]
    s_ids = [s for s in (scheme_ids or []) if s is not None]
    f_ids = [f for f in (fact_ids or []) if f is not None]

    async def _do():
        async with _TestSession() as s:
            if u_ids:
                await s.execute(delete(AdminAuditLog).where(AdminAuditLog.actor_user_id.in_(u_ids)))
                await s.execute(delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(u_ids)))
            if c_ids:
                await s.execute(delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(c_ids)))
            if f_ids:
                await s.execute(delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(f_ids)))
            if c_ids:
                # Delete documents, facts, and citizens cleanly
                fact_rows = await s.execute(
                    select(ProfileFact.fact_id).where(ProfileFact.citizen_id.in_(c_ids))
                )
                all_fids = [r[0] for r in fact_rows.all()]
                if all_fids:
                    await s.execute(delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(all_fids)))
                    await s.execute(delete(ProfileFactProvenance).where(ProfileFactProvenance.fact_id.in_(all_fids)))
                    await s.execute(delete(ProfileFact).where(ProfileFact.fact_id.in_(all_fids)))
                await s.execute(delete(CitizenDocument).where(CitizenDocument.citizen_id.in_(c_ids)))
                await s.execute(delete(CitizenMaster).where(CitizenMaster.citizen_id.in_(c_ids)))
            if s_ids:
                await s.execute(delete(SchemeMaster).where(SchemeMaster.scheme_id.in_(s_ids)))
            if u_ids:
                await s.execute(delete(UserSession).where(UserSession.user_id.in_(u_ids)))
                await s.execute(delete(UserRole).where(UserRole.user_id.in_(u_ids)))
                await s.execute(delete(UserAccount).where(UserAccount.user_id.in_(u_ids)))
            await s.commit()

    _run(_do())


def _add_document(citizen_id: uuid.UUID, filename: str, requirement_type: str = "INCOME_CERTIFICATE") -> uuid.UUID:
    async def _do():
        async with _TestSession() as s:
            doc = CitizenDocument(
                citizen_id=citizen_id,
                requirement_type=requirement_type,
                original_filename=filename,
                content_type="application/pdf",
                file_size=2048,
                validation_status="VALID",
                ocr_status="COMPLETED",
                extraction_status="COMPLETED",
            )
            s.add(doc)
            await s.commit()
            return doc.document_id

    return _run(_do())


def _add_fact(
    citizen_id: uuid.UUID,
    *,
    fact_code: str,
    fact_value: str | None,
    data_type: str = "STRING",
    source: str = "DOCUMENT",
    verification_status: str = "DOCUMENT_EXTRACTED",
    verified: bool = False,
    confidence: Decimal | None = Decimal("0.920"),
    provenances: list[dict] | None = None,
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    async def _do():
        async with _TestSession() as s:
            fact = ProfileFact(
                citizen_id=citizen_id,
                fact_code=fact_code,
                fact_value=fact_value,
                data_type=data_type,
                source=source,
                verification_status=verification_status,
                verified=verified,
                confidence=confidence,
            )
            s.add(fact)
            await s.flush()
            prov_ids: list[uuid.UUID] = []
            for p in provenances or []:
                prov = ProfileFactProvenance(
                    fact_id=fact.fact_id,
                    source_type=p.get("source_type", source),
                    source_reference=p.get("source_reference"),
                    source_text=p.get("source_text"),
                    document_id=p.get("document_id"),
                    verification_status=p.get("verification_status", verification_status),
                    verification_date=p.get("verification_date"),
                    previous_value=p.get("previous_value"),
                    new_value=p.get("new_value"),
                    action_performed=p.get("action_performed"),
                    acting_user_id=p.get("acting_user_id"),
                    reason=p.get("reason"),
                )
                s.add(prov)
                await s.flush()
                prov_ids.append(prov.provenance_id)
            await s.commit()
            return fact.fact_id, prov_ids

    return _run(_do())


def _fetch_fact(fact_id: uuid.UUID) -> ProfileFact | None:
    async def _do():
        async with _TestSession() as s:
            res = await s.execute(
                select(ProfileFact)
                .options(selectinload(ProfileFact.provenance_records))
                .where(ProfileFact.fact_id == fact_id)
            )
            return res.scalar_one_or_none()

    return _run(_do())


def _fetch_citizen_profiles(citizen_id: uuid.UUID) -> CitizenMaster:
    async def _do():
        async with _TestSession() as s:
            res = await s.execute(
                select(CitizenMaster)
                .options(
                    selectinload(CitizenMaster.demographic_profile),
                    selectinload(CitizenMaster.financial_profile),
                    selectinload(CitizenMaster.location_profile),
                )
                .where(CitizenMaster.citizen_id == citizen_id)
            )
            return res.scalar_one()

    return _run(_do())


def _audit_rows_for_entity(action: str, entity_id: uuid.UUID) -> list[AdminAuditLog]:
    async def _do():
        async with _TestSession() as s:
            res = await s.execute(
                select(AdminAuditLog)
                .where(
                    AdminAuditLog.action == action,
                    AdminAuditLog.entity_id == entity_id,
                )
                .order_by(AdminAuditLog.created_at)
            )
            return list(res.scalars().all())

    return _run(_do())


@pytest.fixture(scope="module")
def admin_actor():
    admin = _make_user_and_citizen(("ADMIN",), with_citizen=False)
    yield admin
    _cleanup(user_ids=[admin["user_id"]])


# ===========================================================================
# 1. Queue, pagination, filtering, and response shape
# ===========================================================================


def test_admin_review_queue_pagination_and_filters(client, admin_actor):
    cit_a = _make_user_and_citizen(("CITIZEN",), with_citizen=True)
    cit_b = _make_user_and_citizen(("CITIZEN",), with_citizen=True)
    try:
        doc_a = _add_document(cit_a["citizen_id"], "income_cert_a.pdf", "INCOME_CERTIFICATE")
        doc_b = _add_document(cit_b["citizen_id"], "caste_cert_b.pdf", "CASTE_CERTIFICATE")

        f_conflict, _ = _add_fact(
            cit_a["citizen_id"],
            fact_code="ANNUAL_INCOME",
            fact_value="120000",
            data_type="DECIMAL",
            source="USER_INPUT",
            verification_status="PENDING_REVIEW",
            verified=False,
            provenances=[
                {
                    "source_type": "DOCUMENT",
                    "source_reference": "income_cert_a.pdf",
                    "source_text": "Annual Income Rs. 240,000",
                    "document_id": doc_a,
                    "verification_status": "PENDING_REVIEW",
                    "previous_value": "120000",
                    "new_value": "240000",
                    "action_performed": "CONFLICT_DETECTED",
                }
            ],
        )
        f_doc_a, _ = _add_fact(
            cit_a["citizen_id"],
            fact_code="DISTRICT",
            fact_value="NAGPUR",
            data_type="STRING",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
            verified=False,
            provenances=[
                {
                    "source_type": "DOCUMENT",
                    "source_reference": "domicile.pdf",
                    "source_text": "District: Nagpur",
                    "document_id": doc_a,
                    "verification_status": "DOCUMENT_EXTRACTED",
                    "new_value": "NAGPUR",
                    "action_performed": "FACT_CREATED",
                }
            ],
        )
        f_doc_b, _ = _add_fact(
            cit_b["citizen_id"],
            fact_code="SOCIAL_CATEGORY",
            fact_value="OBC",
            data_type="STRING",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
            verified=False,
            provenances=[
                {
                    "source_type": "DOCUMENT",
                    "source_reference": "caste_cert_b.pdf",
                    "document_id": doc_b,
                    "verification_status": "DOCUMENT_EXTRACTED",
                    "new_value": "OBC",
                    "action_performed": "FACT_CREATED",
                }
            ],
        )
        f_verified, _ = _add_fact(
            cit_a["citizen_id"],
            fact_code="ROLL_NUMBER",
            fact_value="RN-9988",
            data_type="STRING",
            source="ADMIN_VERIFIED",
            verification_status="VERIFIED",
            verified=True,
        )

        # Page 1 scoped to citizen A -> 2 pending/extracted facts (VERIFIED excluded by default)
        r1 = client.get(
            "/api/v1/admin/facts/review-queue",
            headers=_headers(admin_actor["token"]),
            params={"citizen_id": str(cit_a["citizen_id"]), "page": 1, "page_size": 1},
        )
        assert r1.status_code == 200, r1.text
        body1 = r1.json()
        assert body1["total"] == 2
        assert body1["page"] == 1
        assert body1["page_size"] == 1
        assert body1["total_pages"] == 2
        assert len(body1["items"]) == 1

        # Page 2 returns the second item cleanly with zero overlap
        r2 = client.get(
            "/api/v1/admin/facts/review-queue",
            headers=_headers(admin_actor["token"]),
            params={"citizen_id": str(cit_a["citizen_id"]), "page": 2, "page_size": 1},
        )
        assert r2.status_code == 200
        body2 = r2.json()
        assert len(body2["items"]) == 1
        seen_ids = {body1["items"][0]["fact_id"], body2["items"][0]["fact_id"]}
        assert seen_ids == {str(f_conflict), str(f_doc_a)}

        # Filter has_conflict=true + fact_code=ANNUAL_INCOME
        rc = client.get(
            "/api/v1/admin/facts/review-queue",
            headers=_headers(admin_actor["token"]),
            params={
                "citizen_id": str(cit_a["citizen_id"]),
                "has_conflict": "true",
                "fact_code": "annual_income",
            },
        )
        assert rc.status_code == 200
        c_items = rc.json()["items"]
        assert len(c_items) == 1
        item = c_items[0]
        assert item["fact_id"] == str(f_conflict)
        assert item["has_conflict"] is True
        assert item["conflicting_value"] == "240000"
        assert item["source_document_id"] == str(doc_a)
        assert item["source_document_filename"] == "income_cert_a.pdf"
        assert item["evidence_reference"] == "income_cert_a.pdf"
        assert item["evidence_text"] == "Annual Income Rs. 240,000"
        assert len(item["competing_values"]) == 1
        assert item["competing_values"][0]["value"] == "240000"

        # Filter explicit status=VERIFIED finds ROLL_NUMBER
        rv = client.get(
            "/api/v1/admin/facts/review-queue",
            headers=_headers(admin_actor["token"]),
            params={"citizen_id": str(cit_a["citizen_id"]), "status": "VERIFIED"},
        )
        assert rv.status_code == 200
        assert [i["fact_id"] for i in rv.json()["items"]] == [str(f_verified)]

        # citizen_b filtered explicitly finds f_doc_b
        rb = client.get(
            "/api/v1/admin/facts/review-queue",
            headers=_headers(admin_actor["token"]),
            params={"citizen_id": str(cit_b["citizen_id"])},
        )
        assert rb.status_code == 200
        assert [i["fact_id"] for i in rb.json()["items"]] == [str(f_doc_b)]
    finally:
        _cleanup(
            user_ids=[cit_a["user_id"], cit_b["user_id"]],
            citizen_ids=[cit_a["citizen_id"], cit_b["citizen_id"]],
        )


# ===========================================================================
# 2. Detail & citizen facts/conflicts retrieval
# ===========================================================================


def test_admin_fact_detail_and_citizen_facts_list(client, admin_actor):
    cit = _make_user_and_citizen(("CITIZEN",), with_citizen=True)
    try:
        doc_id = _add_document(cit["citizen_id"], "marksheet_10.pdf", "10TH_MARKSHEET")
        f1, _ = _add_fact(
            cit["citizen_id"],
            fact_code="MARKS_PERCENTAGE",
            fact_value="85.0",
            data_type="DECIMAL",
            source="USER_INPUT",
            verification_status="PENDING_REVIEW",
            provenances=[
                {
                    "source_type": "DOCUMENT",
                    "source_reference": "marksheet_10.pdf",
                    "source_text": "88.5%",
                    "document_id": doc_id,
                    "verification_status": "PENDING_REVIEW",
                    "previous_value": "85.0",
                    "new_value": "88.5",
                    "action_performed": "CONFLICT_DETECTED",
                }
            ],
        )
        f2, _ = _add_fact(
            cit["citizen_id"],
            fact_code="PINCODE",
            fact_value="440001",
            data_type="STRING",
            source="USER_INPUT",
            verification_status="USER_PROVIDED",
        )

        # Detail endpoint
        rd = client.get(
            f"/api/v1/admin/facts/{f1}",
            headers=_headers(admin_actor["token"]),
        )
        assert rd.status_code == 200, rd.text
        detail = rd.json()
        assert detail["fact_id"] == str(f1)
        assert detail["source_document_filename"] == "marksheet_10.pdf"
        assert detail["has_conflict"] is True
        assert len(detail["provenance_records"]) == 1

        # All citizen facts
        ra = client.get(
            f"/api/v1/admin/citizens/{cit['citizen_id']}/facts",
            headers=_headers(admin_actor["token"]),
        )
        assert ra.status_code == 200
        assert {x["fact_id"] for x in ra.json()} == {str(f1), str(f2)}

        # conflicts_only=true returns only f1
        rc = client.get(
            f"/api/v1/admin/citizens/{cit['citizen_id']}/facts",
            headers=_headers(admin_actor["token"]),
            params={"conflicts_only": "true"},
        )
        assert rc.status_code == 200
        assert [x["fact_id"] for x in rc.json()] == [str(f1)]
    finally:
        _cleanup(user_ids=[cit["user_id"]], citizen_ids=[cit["citizen_id"]])


# ===========================================================================
# 3 & 6 & 7. Verification, canonical singleton sync, invalid approved_value, audit
# ===========================================================================


def test_admin_verify_fact_syncs_singleton_profiles_and_writes_audit(client, admin_actor):
    cit = _make_user_and_citizen(("CITIZEN",), with_citizen=True)
    try:
        doc_id = _add_document(cit["citizen_id"], "income_verified.pdf")
        f_inc, _ = _add_fact(
            cit["citizen_id"],
            fact_code="ANNUAL_INCOME",
            fact_value="200000",
            data_type="DECIMAL",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
            provenances=[{"document_id": doc_id, "source_reference": "income_verified.pdf", "new_value": "200000", "action_performed": "FACT_CREATED"}],
        )
        f_dist, _ = _add_fact(
            cit["citizen_id"],
            fact_code="DISTRICT",
            fact_value="Nagpur",
            data_type="STRING",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
        )
        f_cat, _ = _add_fact(
            cit["citizen_id"],
            fact_code="SOCIAL_CATEGORY",
            fact_value="obc",
            data_type="STRING",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
        )

        # Invalid approved_value is rejected with 422 without mutating DB
        r_bad = client.post(
            f"/api/v1/admin/facts/{f_cat}/verify",
            headers=_headers(admin_actor["token"]),
            json={"approved_value": "NOT_A_REAL_CASTE", "reason": "bad", "sync_to_profile": True},
        )
        assert r_bad.status_code == 422
        assert _fetch_fact(f_cat).verification_status == "DOCUMENT_EXTRACTED"

        r_bad_num = client.post(
            f"/api/v1/admin/facts/{f_inc}/verify",
            headers=_headers(admin_actor["token"]),
            json={"approved_value": "twenty thousand", "sync_to_profile": True},
        )
        assert r_bad_num.status_code == 422

        # Valid verification with override approved_value on ANNUAL_INCOME
        r_inc = client.post(
            f"/api/v1/admin/facts/{f_inc}/verify",
            headers=_headers(admin_actor["token"]),
            json={
                "approved_value": "180000",
                "reason": "Verified from official Tehsildar income certificate",
                "sync_to_profile": True,
                "expected_citizen_id": str(cit["citizen_id"]),
            },
        )
        assert r_inc.status_code == 200, r_inc.text
        body_inc = r_inc.json()
        assert body_inc["fact"]["verified"] is True
        assert body_inc["fact"]["verification_status"] == "VERIFIED"
        assert body_inc["fact"]["source"] == "ADMIN_VERIFIED"
        assert body_inc["fact"]["fact_value"] == "180000"
        assert body_inc["canonical_sync"]["synced"] is True
        assert body_inc["canonical_sync"]["domain"] == "financial"
        assert body_inc["canonical_sync"]["column"] == "annual_income"
        assert any(
            p["action_performed"] == "ADMIN_VERIFIED" and p["source_type"] == "ADMIN_VERIFIED"
            for p in body_inc["fact"]["provenance_records"]
        )

        # Verify DISTRICT and SOCIAL_CATEGORY
        r_dist = client.post(
            f"/api/v1/admin/facts/{f_dist}/verify",
            headers=_headers(admin_actor["token"]),
            json={"approved_value": "Pune", "reason": "Domicile match", "sync_to_profile": True},
        )
        assert r_dist.status_code == 200
        assert r_dist.json()["canonical_sync"]["synced"] is True

        r_cat = client.post(
            f"/api/v1/admin/facts/{f_cat}/verify",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Caste certificate checked", "sync_to_profile": True},
        )
        assert r_cat.status_code == 200
        assert r_cat.json()["fact"]["fact_value"] == "obc"
        assert r_cat.json()["canonical_sync"]["synced"] is True
        assert r_cat.json()["canonical_sync"]["new_value"] == "OBC"

        # Inspect DB canonical profiles & version bump
        cm = _fetch_citizen_profiles(cit["citizen_id"])
        assert cm.financial_profile.annual_income == Decimal("180000")
        assert cm.location_profile.district == "Pune"
        assert cm.demographic_profile.social_category == "OBC"
        assert cm.profile_version == 4  # 1 initial + 3 synced updates

        # Inspect AdminAuditLog records
        assert len(_audit_rows_for_entity("PROFILE_FACT_VERIFIED", f_inc)) == 1
        assert len(_audit_rows_for_entity("CANONICAL_PROFILE_SYNCED_FROM_FACT", cit["citizen_id"])) == 3
        assert len(_audit_rows_for_entity("PROFILE_FACT_VERIFIED", f_dist)) == 1
        assert len(_audit_rows_for_entity("PROFILE_FACT_VERIFIED", f_cat)) == 1
    finally:
        _cleanup(user_ids=[cit["user_id"]], citizen_ids=[cit["citizen_id"]])


# ===========================================================================
# 6b. Identity field & fact-only code safety
# ===========================================================================


def test_admin_verify_identity_and_fact_only_codes_do_not_overwrite_identity(client, admin_actor):
    original_name = "Sita Official Registered"
    cit = _make_user_and_citizen(("CITIZEN",), with_citizen=True, full_name=original_name)
    try:
        f_name, _ = _add_fact(
            cit["citizen_id"],
            fact_code="FULL_NAME",
            fact_value="Sita Marksheet Variant",
            data_type="STRING",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
        )
        f_roll, _ = _add_fact(
            cit["citizen_id"],
            fact_code="ROLL_NUMBER",
            fact_value="MH-2025-001",
            data_type="STRING",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
        )

        r_name = client.post(
            f"/api/v1/admin/facts/{f_name}/verify",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Accepted marksheet spelling variant as fact", "sync_to_profile": True},
        )
        assert r_name.status_code == 200, r_name.text
        assert r_name.json()["fact"]["verified"] is True
        assert r_name.json()["canonical_sync"]["synced"] is False
        assert "Identity or fact-only field" in (r_name.json()["canonical_sync"]["reason"] or "")

        r_roll = client.post(
            f"/api/v1/admin/facts/{f_roll}/verify",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Verified exam seat number", "sync_to_profile": True},
        )
        assert r_roll.status_code == 200
        assert r_roll.json()["canonical_sync"]["synced"] is False
        assert "Identity or fact-only field" in (r_roll.json()["canonical_sync"]["reason"] or "")

        # CitizenMaster.full_name and profile_version remain untouched
        cm = _fetch_citizen_profiles(cit["citizen_id"])
        assert cm.full_name == original_name
        assert cm.profile_version == 1
        assert _audit_rows_for_entity("CANONICAL_PROFILE_SYNCED_FROM_FACT", f_name) == []
    finally:
        _cleanup(user_ids=[cit["user_id"]], citizen_ids=[cit["citizen_id"]])


# ===========================================================================
# 4. Rejection & reason enforcement
# ===========================================================================


def test_admin_reject_fact_requires_reason_and_preserves_value_and_history(client, admin_actor):
    cit = _make_user_and_citizen(("CITIZEN",), with_citizen=True, annual_income=Decimal("100000"))
    try:
        doc_id = _add_document(cit["citizen_id"], "blurry_income.pdf")
        f_id, _ = _add_fact(
            cit["citizen_id"],
            fact_code="ANNUAL_INCOME",
            fact_value="50000",
            data_type="DECIMAL",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
            provenances=[
                {
                    "source_type": "DOCUMENT",
                    "source_reference": "blurry_income.pdf",
                    "document_id": doc_id,
                    "new_value": "50000",
                    "action_performed": "FACT_CREATED",
                }
            ],
        )

        # Missing/blank/short reason -> 422
        assert client.post(
            f"/api/v1/admin/facts/{f_id}/reject",
            headers=_headers(admin_actor["token"]),
            json={"reason": "  no  "},
        ).status_code == 422
        assert client.post(
            f"/api/v1/admin/facts/{f_id}/reject",
            headers=_headers(admin_actor["token"]),
            json={},
        ).status_code == 422

        # Valid rejection
        r_rej = client.post(
            f"/api/v1/admin/facts/{f_id}/reject",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Uploaded scan is illegible and missing Tehsildar stamp"},
        )
        assert r_rej.status_code == 200, r_rej.text
        data = r_rej.json()
        assert data["fact"]["verified"] is False
        assert data["fact"]["verification_status"] == "REJECTED"
        assert data["fact"]["fact_value"] == "50000"  # value preserved
        assert data["canonical_sync"] is None

        fact_db = _fetch_fact(f_id)
        actions = [p.action_performed for p in fact_db.provenance_records]
        assert "FACT_CREATED" in actions
        assert "ADMIN_REJECTED" in actions

        # Canonical financial profile untouched
        cm = _fetch_citizen_profiles(cit["citizen_id"])
        assert cm.financial_profile.annual_income == Decimal("100000")

        # Audit logged
        audits = _audit_rows_for_entity("PROFILE_FACT_REJECTED", f_id)
        assert len(audits) == 1
        assert audits[0].context["reason"] == "Uploaded scan is illegible and missing Tehsildar stamp"
    finally:
        _cleanup(user_ids=[cit["user_id"]], citizen_ids=[cit["citizen_id"]])


# ===========================================================================
# 5. Conflict resolution (KEEP_EXISTING, ACCEPT_DOCUMENT, REJECT_CANDIDATE)
# ===========================================================================


def test_admin_conflict_resolution_all_three_decisions(client, admin_actor):
    cit = _make_user_and_citizen(("CITIZEN",), with_citizen=True, annual_income=Decimal("100000"))
    try:
        doc1 = _add_document(cit["citizen_id"], "doc_keep.pdf")
        doc2 = _add_document(cit["citizen_id"], "doc_accept.pdf")
        doc3 = _add_document(cit["citizen_id"], "doc_reject_cand.pdf")
        unrelated_doc = _add_document(cit["citizen_id"], "unrelated.pdf")

        # Case A: KEEP_EXISTING
        f_keep, keep_provs = _add_fact(
            cit["citizen_id"],
            fact_code="DISTRICT",
            fact_value="NAGPUR",
            data_type="STRING",
            source="USER_INPUT",
            verification_status="PENDING_REVIEW",
            provenances=[
                {
                    "source_type": "DOCUMENT",
                    "source_reference": "doc_keep.pdf",
                    "document_id": doc1,
                    "previous_value": "NAGPUR",
                    "new_value": "WARDHA",
                    "action_performed": "CONFLICT_DETECTED",
                    "verification_status": "PENDING_REVIEW",
                }
            ],
        )

        # Unrelated document_id / provenance_id must fail cleanly with 422
        assert client.post(
            f"/api/v1/admin/facts/{f_keep}/resolve-conflict",
            headers=_headers(admin_actor["token"]),
            json={
                "decision": "KEEP_EXISTING",
                "reason": "Must validate target doc",
                "document_id": str(unrelated_doc),
            },
        ).status_code == 422

        assert client.post(
            f"/api/v1/admin/facts/{f_keep}/resolve-conflict",
            headers=_headers(admin_actor["token"]),
            json={
                "decision": "KEEP_EXISTING",
                "reason": "Must validate provenance_id",
                "provenance_id": str(uuid.uuid4()),
            },
        ).status_code == 422

        r_keep = client.post(
            f"/api/v1/admin/facts/{f_keep}/resolve-conflict",
            headers=_headers(admin_actor["token"]),
            json={
                "decision": "KEEP_EXISTING",
                "reason": "Current residence matches Aadhaar domicile",
                "document_id": str(doc1),
                "sync_to_profile": True,
            },
        )
        assert r_keep.status_code == 200, r_keep.text
        d_keep = r_keep.json()
        assert d_keep["fact"]["fact_value"] == "NAGPUR"
        assert d_keep["fact"]["verified"] is True
        assert d_keep["fact"]["verification_status"] == "VERIFIED"
        assert d_keep["fact"]["has_conflict"] is False
        assert d_keep["canonical_sync"]["synced"] is True
        # Historical CONFLICT_DETECTED still preserved alongside resolution record
        assert any(p["action_performed"] == "CONFLICT_DETECTED" and p["new_value"] == "WARDHA" for p in d_keep["fact"]["provenance_records"])
        assert any(p["action_performed"] == "CONFLICT_RESOLVED" for p in d_keep["fact"]["provenance_records"])

        # Case B: ACCEPT_DOCUMENT using provenance_id
        f_acc, acc_provs = _add_fact(
            cit["citizen_id"],
            fact_code="ANNUAL_INCOME",
            fact_value="100000",
            data_type="DECIMAL",
            source="USER_INPUT",
            verification_status="PENDING_REVIEW",
            provenances=[
                {
                    "source_type": "DOCUMENT",
                    "source_reference": "doc_accept.pdf",
                    "document_id": doc2,
                    "previous_value": "100000",
                    "new_value": "240000",
                    "action_performed": "CONFLICT_DETECTED",
                    "verification_status": "PENDING_REVIEW",
                }
            ],
        )
        r_acc = client.post(
            f"/api/v1/admin/facts/{f_acc}/resolve-conflict",
            headers=_headers(admin_actor["token"]),
            json={
                "decision": "ACCEPT_DOCUMENT",
                "reason": "Tehsildar certificate supersedes self-reported income",
                "provenance_id": str(acc_provs[0]),
                "sync_to_profile": True,
            },
        )
        assert r_acc.status_code == 200, r_acc.text
        d_acc = r_acc.json()
        assert d_acc["fact"]["fact_value"] == "240000"
        assert d_acc["fact"]["verified"] is True
        assert d_acc["fact"]["verification_status"] == "VERIFIED"
        assert d_acc["fact"]["has_conflict"] is False
        assert d_acc["canonical_sync"]["synced"] is True
        assert any(p["action_performed"] == "CONFLICT_RESOLVED" for p in d_acc["fact"]["provenance_records"])

        # Case C: REJECT_CANDIDATE
        f_rej, rej_provs = _add_fact(
            cit["citizen_id"],
            fact_code="SOCIAL_CATEGORY",
            fact_value="SC",
            data_type="STRING",
            source="USER_INPUT",
            verification_status="PENDING_REVIEW",
            provenances=[
                {
                    "source_type": "DOCUMENT",
                    "source_reference": "doc_reject_cand.pdf",
                    "document_id": doc3,
                    "previous_value": "SC",
                    "new_value": "GENERAL",
                    "action_performed": "CONFLICT_DETECTED",
                    "verification_status": "PENDING_REVIEW",
                }
            ],
        )
        r_rej_cand = client.post(
            f"/api/v1/admin/facts/{f_rej}/resolve-conflict",
            headers=_headers(admin_actor["token"]),
            json={
                "decision": "REJECT_CANDIDATE",
                "reason": "Uploaded PDF belongs to another applicant",
                "provenance_id": str(rej_provs[0]),
                "sync_to_profile": True,
            },
        )
        assert r_rej_cand.status_code == 200, r_rej_cand.text
        d_rej = r_rej_cand.json()
        assert d_rej["fact"]["fact_value"] == "SC"
        assert d_rej["fact"]["has_conflict"] is False
        assert d_rej["fact"]["verification_status"] == "REJECTED"
        assert d_rej["canonical_sync"] is None
        assert any(p["action_performed"] == "CONFLICT_RESOLVED" for p in d_rej["fact"]["provenance_records"])

        # Canonical profiles reflect KEEP_EXISTING + ACCEPT_DOCUMENT
        cm = _fetch_citizen_profiles(cit["citizen_id"])
        assert cm.location_profile.district == "Nagpur"
        assert cm.financial_profile.annual_income == Decimal("240000")

        # Audit entries exist
        assert len(_audit_rows_for_entity("PROFILE_FACT_CONFLICT_RESOLVED", f_keep)) == 1
        assert len(_audit_rows_for_entity("PROFILE_FACT_CONFLICT_RESOLVED", f_acc)) == 1
        assert len(_audit_rows_for_entity("PROFILE_FACT_CONFLICT_RESOLVED", f_rej)) == 1
    finally:
        _cleanup(user_ids=[cit["user_id"]], citizen_ids=[cit["citizen_id"]])


# ===========================================================================
# 9. Authorization, target safety, & strict FSM state transitions
# ===========================================================================


def test_admin_fact_endpoints_require_admin_auth(client):
    cit_user = _make_user_and_citizen(("CITIZEN",), with_citizen=True)
    try:
        f_id, _ = _add_fact(
            cit_user["citizen_id"],
            fact_code="PINCODE",
            fact_value="400001",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
        )
        targets = [
            ("GET", "/api/v1/admin/facts/review-queue", None),
            ("GET", f"/api/v1/admin/facts/{f_id}", None),
            ("GET", f"/api/v1/admin/citizens/{cit_user['citizen_id']}/facts", None),
            ("POST", f"/api/v1/admin/facts/{f_id}/verify", {"reason": "ok"}),
            ("POST", f"/api/v1/admin/facts/{f_id}/reject", {"reason": "Invalid scan"}),
            ("POST", f"/api/v1/admin/facts/{f_id}/resolve-conflict", {"decision": "KEEP_EXISTING", "reason": "Keep value"}),
        ]
        for method, path, payload in targets:
            r_anon = client.request(method, path, json=payload)
            assert r_anon.status_code == 401, f"Expected 401 for anonymous {method} {path}, got {r_anon.status_code}"

            r_cit = client.request(method, path, headers=_headers(cit_user["token"]), json=payload)
            assert r_cit.status_code == 403, f"Expected 403 for citizen {method} {path}, got {r_cit.status_code}"
    finally:
        _cleanup(user_ids=[cit_user["user_id"]], citizen_ids=[cit_user["citizen_id"]])


def test_admin_fact_state_transitions_and_not_found(client, admin_actor):
    cit_a = _make_user_and_citizen(("CITIZEN",), with_citizen=True)
    cit_b = _make_user_and_citizen(("CITIZEN",), with_citizen=True)
    try:
        missing_id = uuid.uuid4()
        assert client.get(f"/api/v1/admin/facts/{missing_id}", headers=_headers(admin_actor["token"])).status_code == 404
        assert client.post(
            f"/api/v1/admin/facts/{missing_id}/verify",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Verify missing"},
        ).status_code == 404

        f_a, _ = _add_fact(
            cit_a["citizen_id"],
            fact_code="DISTRICT",
            fact_value="THANE",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
        )
        # Cross-citizen expected_citizen_id mismatch -> 404 (never leaks fact)
        assert client.post(
            f"/api/v1/admin/facts/{f_a}/verify",
            headers=_headers(admin_actor["token"]),
            json={"expected_citizen_id": str(cit_b["citizen_id"]), "reason": "Wrong citizen"},
        ).status_code == 404

        # Resolving conflict on a fact with no conflicts -> 409
        assert client.post(
            f"/api/v1/admin/facts/{f_a}/resolve-conflict",
            headers=_headers(admin_actor["token"]),
            json={"decision": "KEEP_EXISTING", "reason": "No conflict here"},
        ).status_code == 409

        # Transition DOCUMENT_EXTRACTED -> VERIFIED succeeds
        assert client.post(
            f"/api/v1/admin/facts/{f_a}/verify",
            headers=_headers(admin_actor["token"]),
            json={"reason": "First verify"},
        ).status_code == 200

        # VERIFIED -> VERIFIED -> 409
        assert client.post(
            f"/api/v1/admin/facts/{f_a}/verify",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Second verify"},
        ).status_code == 409

        # VERIFIED -> REJECTED -> 409
        assert client.post(
            f"/api/v1/admin/facts/{f_a}/reject",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Cannot reject already verified fact"},
        ).status_code == 409

        # Separate fact: REJECTED -> VERIFIED -> 409 and REJECTED -> REJECTED -> 409
        f_r, _ = _add_fact(
            cit_a["citizen_id"],
            fact_code="PINCODE",
            fact_value="400601",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
        )
        assert client.post(
            f"/api/v1/admin/facts/{f_r}/reject",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Blurry document"},
        ).status_code == 200
        assert client.post(
            f"/api/v1/admin/facts/{f_r}/reject",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Double reject blocked"},
        ).status_code == 409
        assert client.post(
            f"/api/v1/admin/facts/{f_r}/verify",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Cannot verify already rejected fact"},
        ).status_code == 409
    finally:
        _cleanup(
            user_ids=[cit_a["user_id"], cit_b["user_id"]],
            citizen_ids=[cit_a["citizen_id"], cit_b["citizen_id"]],
        )


# ===========================================================================
# 8. Post-commit Redis cache invalidation
# ===========================================================================


def test_admin_fact_mutation_invalidates_redis_caches_after_commit(client, admin_actor):
    cit = _make_user_and_citizen(("CITIZEN",), with_citizen=True)
    try:
        f_id, _ = _add_fact(
            cit["citizen_id"],
            fact_code="ANNUAL_INCOME",
            fact_value="160000",
            data_type="DECIMAL",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
        )
        facts_k = citizen_facts_key(cit["citizen_id"])
        cit_k = citizen_key(cit["citizen_id"])
        rec_epoch_k = recommendations_citizen_epoch_key(cit["citizen_id"])

        async def _seed_cache():
            await cache.clear_all()
            await cache.set(facts_k, {"ANNUAL_INCOME": "stale"}, ttl=60)
            await cache.set(cit_k, {"full_name": "stale"}, ttl=60)
            await cache.set(rec_epoch_k, "epoch-before", ttl=60)
            return await cache.get(facts_k), await cache.get(cit_k), await cache.get(rec_epoch_k)

        pre_facts, pre_cit, pre_epoch = _run(_seed_cache())
        assert pre_facts == {"ANNUAL_INCOME": "stale"}
        assert pre_cit == {"full_name": "stale"}
        assert pre_epoch == "epoch-before"

        # Seed cached citizen facts, profile, recommendations, and admin stats
        async def _seed_rec_and_stats():
            rec_key = recommendations_key(cit["citizen_id"])
            stats_k = admin_stats_key()
            await cache.set(rec_key, {"stale": True}, ttl=60)
            await cache.set(stats_k, {"stale_stats": True}, ttl=60)
            return await cache.get(rec_key), await cache.get(stats_k)

        pre_rec, pre_stats = _run(_seed_rec_and_stats())
        assert pre_rec == {"stale": True}
        assert pre_stats == {"stale_stats": True}

        resp = client.post(
            f"/api/v1/admin/facts/{f_id}/verify",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Verify to trigger cache invalidation", "sync_to_profile": True},
        )
        assert resp.status_code == 200

        async def _check_after():
            after_facts = await cache.get(facts_k)
            after_cit = await cache.get(cit_k)
            after_epoch = await cache.get(rec_epoch_k)
            after_rec = await cache.get(recommendations_key(cit["citizen_id"]))
            after_stats = await cache.get(admin_stats_key())
            return after_facts, after_cit, after_epoch, after_rec, after_stats

        after_facts, after_cit, after_epoch, after_rec, after_stats = _run(_check_after())
        assert after_facts is None
        assert after_cit is None
        assert after_epoch != "epoch-before"
        assert after_rec is None
        assert after_stats is None
    finally:
        _run(cache.clear_all())
        _cleanup(user_ids=[cit["user_id"]], citizen_ids=[cit["citizen_id"]])


# ===========================================================================
# 10. Eligibility integration (unverified/rejected ignored; verified unlocks)
# ===========================================================================


def test_verified_fact_enables_eligibility_and_unverified_rejected_ignored(client, admin_actor):
    cit = _make_user_and_citizen(("CITIZEN",), with_citizen=True, annual_income=None)
    scheme_id = None
    try:
        # Seed a dedicated scheme requiring annual_income <= 200000
        async def _seed_scheme() -> uuid.UUID:
            async with _TestSession() as s:
                scheme = SchemeMaster(
                    scheme_name=f"Fact Gate Test Scheme {uuid.uuid4().hex[:6]}",
                    department_name="Social Welfare",
                    scheme_category="EDUCATION",
                    status="ACTIVE",
                    group_combining_operator="AND",
                    target_persona="STUDENT",
                )
                s.add(scheme)
                await s.flush()
                grp = SchemeRuleGroup(
                    scheme_id=scheme.scheme_id,
                    group_name="Income Check",
                    intra_group_operator="AND",
                    group_priority=1,
                )
                s.add(grp)
                await s.flush()
                s.add(
                    SchemeEligibilityRule(
                        scheme_id=scheme.scheme_id,
                        group_id=grp.group_id,
                        parameter_name="annual_income",
                        operator="<=",
                        required_value="200000",
                        rule_description="Annual income up to 2L",
                        rule_priority=1,
                    )
                )
                await s.commit()
                return scheme.scheme_id

        scheme_id = _run(_seed_scheme())

        f_id, _ = _add_fact(
            cit["citizen_id"],
            fact_code="ANNUAL_INCOME",
            fact_value="150000",
            data_type="DECIMAL",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
            verified=False,
        )

        async def _eval_both_paths() -> tuple[bool, bool]:
            await cache.clear_all()
            async with _TestSession() as s:
                res_s = await s.execute(
                    select(SchemeMaster)
                    .options(
                        selectinload(SchemeMaster.rule_groups).selectinload(SchemeRuleGroup.rules),
                        selectinload(SchemeMaster.eligibility_rules),
                    )
                    .where(SchemeMaster.scheme_id == scheme_id)
                )
                scheme = res_s.scalar_one()

                res_c = await s.execute(
                    select(CitizenMaster)
                    .options(
                        selectinload(CitizenMaster.demographic_profile),
                        selectinload(CitizenMaster.financial_profile),
                        selectinload(CitizenMaster.location_profile),
                        selectinload(CitizenMaster.profile_facts),
                    )
                    .where(CitizenMaster.citizen_id == cit["citizen_id"])
                )
                citizen = res_c.scalar_one()

                engine = EligibilityEngine()
                # Fast path (facts_dict via ProfileRepository.load_all_active_facts)
                facts_dict = await ProfileRepository(s).load_all_active_facts(cit["citizen_id"])
                fast_ok, _, _ = engine.evaluate_scheme(citizen, scheme, facts_dict=facts_dict)
                # Fallback ORM path (facts_dict=None using citizen.profile_facts directly)
                fallback_ok, _, _ = engine.evaluate_scheme(citizen, scheme, facts_dict=None)
                return fast_ok, fallback_ok

        # 1. Before verification: unverified DOCUMENT fact is ignored on BOTH paths -> False
        pre_fast, pre_fallback = _run(_eval_both_paths())
        assert pre_fast is False
        assert pre_fallback is False

        # 2. Verify WITHOUT canonical sync (sync_to_profile=False) to prove verified fact alone drives eligibility!
        rv = client.post(
            f"/api/v1/admin/facts/{f_id}/verify",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Income cert verified by admin", "sync_to_profile": False},
        )
        assert rv.status_code == 200
        assert rv.json()["canonical_sync"] is None

        post_fast, post_fallback = _run(_eval_both_paths())
        assert post_fast is True
        assert post_fallback is True

        # 3. Also test a REJECTED USER_INPUT fact is ignored on BOTH paths
        cit2 = _make_user_and_citizen(("CITIZEN",), with_citizen=True, annual_income=None)
        try:
            f2_id, _ = _add_fact(
                cit2["citizen_id"],
                fact_code="ANNUAL_INCOME",
                fact_value="150000",
                data_type="DECIMAL",
                source="USER_INPUT",
                verification_status="USER_PROVIDED",
                verified=False,
            )
            rr = client.post(
                f"/api/v1/admin/facts/{f2_id}/reject",
                headers=_headers(admin_actor["token"]),
                json={"reason": "Self-declared income invalidated against tax records"},
            )
            assert rr.status_code == 200

            async def _eval_rejected() -> tuple[bool, bool]:
                await cache.clear_all()
                async with _TestSession() as s:
                    res_s = await s.execute(
                        select(SchemeMaster)
                        .options(
                            selectinload(SchemeMaster.rule_groups).selectinload(SchemeRuleGroup.rules),
                            selectinload(SchemeMaster.eligibility_rules),
                        )
                        .where(SchemeMaster.scheme_id == scheme_id)
                    )
                    scheme = res_s.scalar_one()
                    res_c = await s.execute(
                        select(CitizenMaster)
                        .options(
                            selectinload(CitizenMaster.financial_profile),
                            selectinload(CitizenMaster.profile_facts),
                        )
                        .where(CitizenMaster.citizen_id == cit2["citizen_id"])
                    )
                    citizen = res_c.scalar_one()
                    engine = EligibilityEngine()
                    facts_dict = await ProfileRepository(s).load_all_active_facts(cit2["citizen_id"])
                    return (
                        engine.evaluate_scheme(citizen, scheme, facts_dict=facts_dict)[0],
                        engine.evaluate_scheme(citizen, scheme, facts_dict=None)[0],
                    )

            rej_fast, rej_fallback = _run(_eval_rejected())
            assert rej_fast is False
            assert rej_fallback is False
        finally:
            _cleanup(user_ids=[cit2["user_id"]], citizen_ids=[cit2["citizen_id"]])
    finally:
        _run(cache.clear_all())
        _cleanup(
            user_ids=[cit["user_id"]],
            citizen_ids=[cit["citizen_id"]],
            scheme_ids=[scheme_id] if scheme_id else [],
        )


# ===========================================================================
# 11. Transaction rollback safety when audit write fails
# ===========================================================================


def test_admin_verify_rollback_when_audit_fails(client, admin_actor, monkeypatch):
    cit = _make_user_and_citizen(("CITIZEN",), with_citizen=True, annual_income=None)
    try:
        f_id, _ = _add_fact(
            cit["citizen_id"],
            fact_code="ANNUAL_INCOME",
            fact_value="140000",
            data_type="DECIMAL",
            source="DOCUMENT",
            verification_status="DOCUMENT_EXTRACTED",
            verified=False,
        )

        monkeypatch.setattr(
            AdminAuditService,
            "record",
            AsyncMock(side_effect=RuntimeError("simulated audit failure secret-trace")),
        )

        resp = client.post(
            f"/api/v1/admin/facts/{f_id}/verify",
            headers=_headers(admin_actor["token"]),
            json={"reason": "Should rollback atomically", "sync_to_profile": True},
        )
        assert resp.status_code == 500
        # Sanitized error detail: internal error string must not leak
        assert "secret-trace" not in resp.text

        # Everything rolled back: fact still unverified, no ADMIN_VERIFIED provenance, profile intact
        fact_db = _fetch_fact(f_id)
        assert fact_db.verified is False
        assert fact_db.verification_status == "DOCUMENT_EXTRACTED"
        assert not any(p.action_performed == "ADMIN_VERIFIED" for p in fact_db.provenance_records)

        cm = _fetch_citizen_profiles(cit["citizen_id"])
        assert cm.financial_profile.annual_income is None
        assert cm.profile_version == 1
    finally:
        _cleanup(user_ids=[cit["user_id"]], citizen_ids=[cit["citizen_id"]])
