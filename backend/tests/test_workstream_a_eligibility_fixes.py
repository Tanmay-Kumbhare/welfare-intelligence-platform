"""Regression tests for Workstream A eligibility & profile normalization fixes.

Verifies end-to-end against vidyasetu_test (API + PostgreSQL + Redis DB 15):
1. UNDERGRADUATE -> GRADUATE & POSTGRADUATE -> POST_GRADUATE canonical mapping
2. OPEN -> GEN mapping while preserving distinct statutory categories
3. Derivation of CURRENTLY_STUDYING from current EducationRecord (is_current=True)
4. Consistent resolution of course and degree across ProfileSyncService & EligibilityEngine
5. Pre-persistence social_category validation (422 for <=10 and >10 char invalid inputs)
6. Saksham / Maharashtra PWD 40% benchmark disability threshold enforcement
7. Preservation of INSUFFICIENT_INFORMATION when required facts are genuinely missing
8. Profile fact refresh after education CRUD modifications
"""

from __future__ import annotations

import uuid
from datetime import date

import httpx
import pytest
from sqlalchemy import select, text

from app.cache import cache
from app.database import AsyncSessionLocal
from app.models.citizen import CitizenMaster, DemographicProfile, FinancialProfile, LocationProfile
from app.models.education_record import EducationRecord
from app.models.profile_fact import ProfileFact
from app.models.scheme import SchemeEligibilityRule, SchemeMaster, SchemeRuleGroup
from app.services.eligibility_engine import EligibilityEngine
from app.services.profile_mapping import (
    canonical_education_level,
    canonical_social_category,
    normalize_choice,
)


async def _cleanup_citizen_and_user(cid: str | None, uid: str | None) -> None:
    async with AsyncSessionLocal() as db:
        if cid:
            await db.execute(text("DELETE FROM tbl_eligibility_assessment WHERE citizen_id = :c"), {"c": cid})
            await db.execute(
                text(
                    "DELETE FROM tbl_profile_fact_provenance WHERE fact_id IN "
                    "(SELECT fact_id FROM tbl_profile_fact WHERE citizen_id = :c)"
                ),
                {"c": cid},
            )
            await db.execute(text("DELETE FROM tbl_profile_fact WHERE citizen_id = :c"), {"c": cid})
            await db.execute(text("DELETE FROM tbl_education_record WHERE citizen_id = :c"), {"c": cid})
            await db.execute(text("DELETE FROM tbl_demographic_profile WHERE citizen_id = :c"), {"c": cid})
            await db.execute(text("DELETE FROM tbl_financial_profile WHERE citizen_id = :c"), {"c": cid})
            await db.execute(text("DELETE FROM tbl_location_profile WHERE citizen_id = :c"), {"c": cid})
            await db.execute(text("DELETE FROM tbl_citizen_master WHERE citizen_id = :c"), {"c": cid})
        if uid:
            await db.execute(text("DELETE FROM tbl_user_session WHERE user_id = :u"), {"u": uid})
            await db.execute(text("DELETE FROM tbl_user_role WHERE user_id = :u"), {"u": uid})
            await db.execute(text("DELETE FROM tbl_user_account WHERE user_id = :u"), {"u": uid})
        await db.commit()
    try:
        if cache._client is not None:
            await cache._client.flushdb()
    except Exception:
        pass


def test_canonical_aliases_and_normalize_choice():
    assert canonical_education_level("UNDERGRADUATE") == "GRADUATE"
    assert canonical_education_level("postgraduate") == "POST_GRADUATE"
    assert canonical_education_level("10TH_SSC") == "SECONDARY"
    assert canonical_education_level("12TH_HSC") == "HIGHER_SECONDARY"
    assert canonical_social_category("OPEN") == "GEN"
    assert canonical_social_category("General") == "GEN"
    assert canonical_social_category("SC") == "SC"
    assert canonical_social_category("SEBC") == "SEBC"

    edu_choices = ("ILLITERATE", "PRIMARY", "SECONDARY", "HIGHER_SECONDARY", "GRADUATE", "POST_GRADUATE")
    assert normalize_choice("UNDERGRADUATE", edu_choices) == "GRADUATE"
    assert normalize_choice("POSTGRADUATE", edu_choices) == "POST_GRADUATE"
    assert normalize_choice("OPEN", ("GEN", "OBC", "SC", "ST")) == "GEN"


@pytest.mark.asyncio
async def test_wizard_sc_ug_btech_pipeline_and_fact_refresh():
    from app.main import app

    tag = uuid.uuid4().hex[:8]
    uid = cid = None
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            reg = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": f"ws_a_{tag}@example.com",
                    "password": "Password123!",
                    "citizen": {
                        "full_name": "Aarav Kamble",
                        "date_of_birth": "2004-06-15",
                        "gender": "MALE",
                        "mobile_number": "9876543210",
                        "citizen_type": "STUDENT",
                        "profile_types": ["STUDENT"],
                        "demographic": {
                            "social_category": "SC",
                            "education_level": "UNDERGRADUATE",
                            "disability_status": "NONE",
                        },
                        "financial": {
                            "annual_income": 180000,
                            "employment_status": "STUDENT",
                            "poverty_category": "APL",
                        },
                        "location": {
                            "state": "Maharashtra",
                            "district": "Pune",
                            "area_type": "URBAN",
                        },
                    },
                },
            )
            assert reg.status_code == 201, reg.text
            token = reg.json()["token"]
            uid = reg.json()["user_id"]
            hdr = {"Authorization": f"Bearer {token}"}
            cid = (await client.get("/api/v1/auth/me", headers=hdr)).json()["citizen_id"]

            # Add current B.Tech education record WITHOUT skip_fact_sync (wizard default fixed)
            edu_res = await client.post(
                f"/api/v1/citizens/{cid}/education",
                headers=hdr,
                json={
                    "level": "UNDERGRADUATE",
                    "is_current": True,
                    "percentage": 82.5,
                    "details": {
                        "degree": "B_TECH_BE",
                        "course": "Four Year B.Tech Program",
                        "branch": "Computer Science",
                        "institute": "COEP Pune",
                    },
                },
            )
            assert edu_res.status_code == 201, edu_res.text

            # Verify facts refreshed immediately in DB
            async with AsyncSessionLocal() as db:
                facts = {
                    f.fact_code: f.fact_value
                    for f in (
                        await db.execute(
                            select(ProfileFact).where(
                                ProfileFact.citizen_id == uuid.UUID(cid),
                                ProfileFact.effective_until.is_(None),
                            )
                        )
                    ).scalars().all()
                }
            assert facts.get("CURRENTLY_STUDYING") == "TRUE"
            assert facts.get("CURRENT_DEGREE") == "B_TECH_BE"
            assert facts.get("COURSE") == "Four Year B.Tech Program"
            assert facts.get("EDUCATION_LEVEL") == "UNDERGRADUATE"

            # Lookup seeded scheme_name by scheme_id once
            async with AsyncSessionLocal() as db:
                schemes_map = {
                    str(row.scheme_id): row.scheme_name
                    for row in (await db.execute(select(SchemeMaster))).scalars().all()
                }

            # Evaluate against seeded schemes
            ev = await client.post(f"/api/v1/eligibility/evaluate/{cid}", headers=hdr)
            assert ev.status_code == 200, ev.text
            by_name = {schemes_map[item["scheme_id"]]: item for item in ev.json()}

            nsp = by_name["NSP Post-Matric Scholarship for SC Students"]
            assert nsp["eligibility_status"] == "ELIGIBLE"
            assert nsp["eligibility_result"] is True

            top_sc = by_name["Top Class Education for SC Students"]
            assert top_sc["eligibility_status"] == "ELIGIBLE"
            assert top_sc["eligibility_result"] is True

            # PM-USP requires twelfth_percentile >= 80, which was not provided -> must stay INSUFFICIENT_INFORMATION
            pm_usp = by_name["PM-USP Central Sector Scholarship for College and University Students"]
            assert pm_usp["eligibility_status"] == "INSUFFICIENT_INFORMATION"
            assert "twelfth_percentile" in pm_usp["evaluation_details"]["missing_critical_facts"]

            # Update record to POSTGRADUATE and verify immediate fact refresh + eligibility
            rec_id = edu_res.json()["record_id"]
            upd_edu = await client.put(
                f"/api/v1/citizens/{cid}/education/{rec_id}",
                headers=hdr,
                json={"level": "POSTGRADUATE", "is_current": True},
            )
            assert upd_edu.status_code == 200, upd_edu.text
            ev_pg = await client.post(f"/api/v1/eligibility/evaluate/{cid}", headers=hdr)
            assert ev_pg.status_code == 200
            by_name_pg = {schemes_map[item["scheme_id"]]: item for item in ev_pg.json()}
            assert by_name_pg["Top Class Education for SC Students"]["eligibility_status"] == "ELIGIBLE"

            # Switch citizen to OPEN in Maharashtra -> EWS/EBC scheme recognizes OPEN == GEN
            put_open = await client.put(
                f"/api/v1/citizens/{cid}",
                headers=hdr,
                json={"demographic": {"social_category": "OPEN"}},
            )
            assert put_open.status_code == 200, put_open.text
            ev_open = await client.post(f"/api/v1/eligibility/evaluate/{cid}", headers=hdr)
            assert ev_open.status_code == 200
            by_name_open = {schemes_map[item["scheme_id"]]: item for item in ev_open.json()}
            ebcw = by_name_open["Rajarshi Chhatrapati Shahu Maharaj Shikshan Shulkh Shishyavrutti (EWS/EBC) - Maharashtra"]
            assert ebcw["eligibility_status"] == "ELIGIBLE"
            assert by_name_open["NSP Post-Matric Scholarship for SC Students"]["eligibility_status"] == "NOT_ELIGIBLE"

            # Invalid social_category validation: both <=10 and >10 char invalid inputs return 422 (no 500, no silent save)
            bad_short = await client.put(
                f"/api/v1/citizens/{cid}",
                headers=hdr,
                json={"demographic": {"social_category": "XYZ_BAD"}},
            )
            assert bad_short.status_code == 422

            bad_long = await client.put(
                f"/api/v1/citizens/{cid}",
                headers=hdr,
                json={"demographic": {"social_category": "XYZ_INVALID_OVER10"}},
            )
            assert bad_long.status_code == 422
    finally:
        await _cleanup_citizen_and_user(cid, uid)


def test_saksham_disability_threshold_and_course_resolution():
    engine = EligibilityEngine()

    saksham = SchemeMaster(
        scheme_name="AICTE Saksham Scholarship for Differently-Abled Students",
        group_combining_operator="AND",
        status="ACTIVE",
    )
    grp = SchemeRuleGroup(group_name="Disability & Education", intra_group_operator="AND")
    grp.rules = [
        SchemeEligibilityRule(parameter_name="currently_studying", operator="==", required_value="true"),
        SchemeEligibilityRule(parameter_name="disability_status", operator="!=", required_value="NONE"),
        SchemeEligibilityRule(parameter_name="education_level", operator="==", required_value="GRADUATE"),
    ]
    saksham.rule_groups = [grp]

    # Case 1: PWD_UNDER_40 must NOT pass benchmark disability check
    under40 = CitizenMaster(
        citizen_type="STUDENT",
        date_of_birth=date(2004, 1, 1),
        demographic_profile=DemographicProfile(education_level="UNDERGRADUATE", disability_status="PWD_UNDER_40"),
        education_records=[EducationRecord(level="UNDERGRADUATE", is_current=True, details={"degree": "B_TECH_BE", "course": "B.Tech"})],
    )
    ok_u40, det_u40, _ = engine.evaluate_scheme(
        under40, saksham, facts_dict={"CURRENTLY_STUDYING": "TRUE", "EDUCATION_LEVEL": "UNDERGRADUATE", "DISABILITY_STATUS": "PWD_UNDER_40"}
    )
    assert ok_u40 is False
    assert det_u40["eligibility_status"] == "NOT_ELIGIBLE"

    # Case 2: Dynamic form YES with explicit DISABILITY_PERCENTAGE < 40 also fails
    ok_pct25, det_pct25, _ = engine.evaluate_scheme(
        under40,
        saksham,
        facts_dict={"CURRENTLY_STUDYING": "TRUE", "EDUCATION_LEVEL": "UNDERGRADUATE", "DISABILITY_STATUS": "YES", "DISABILITY_PERCENTAGE": "25"},
    )
    assert ok_pct25 is False
    assert det_pct25["eligibility_status"] == "NOT_ELIGIBLE"

    # Case 3: PWD_40_PLUS passes Saksham
    over40 = CitizenMaster(
        citizen_type="STUDENT",
        date_of_birth=date(2004, 1, 1),
        demographic_profile=DemographicProfile(education_level="UNDERGRADUATE", disability_status="PWD_40_PLUS"),
    )
    ok_p40, det_p40, _ = engine.evaluate_scheme(
        over40, saksham, facts_dict={"CURRENTLY_STUDYING": "TRUE", "EDUCATION_LEVEL": "UNDERGRADUATE", "DISABILITY_STATUS": "PWD_40_PLUS"}
    )
    assert ok_p40 is True
    assert det_p40["eligibility_status"] == "ELIGIBLE"

    # Case 4: Course and degree resolution & missing info preservation
    course_scheme = SchemeMaster(scheme_name="B.Tech Scheme", group_combining_operator="AND", status="ACTIVE")
    c_grp = SchemeRuleGroup(group_name="Course", intra_group_operator="AND")
    c_grp.rules = [SchemeEligibilityRule(parameter_name="course", operator="==", required_value="B_TECH_BE")]
    course_scheme.rule_groups = [c_grp]

    ok_c, det_c, _ = engine.evaluate_scheme(under40, course_scheme, facts_dict={"COURSE": "B_TECH_BE"})
    assert ok_c is True and det_c["eligibility_status"] == "ELIGIBLE"

    ok_cm, det_cm, _ = engine.evaluate_scheme(over40, course_scheme, facts_dict={})
    assert ok_cm is False and det_cm["eligibility_status"] == "INSUFFICIENT_INFORMATION"
