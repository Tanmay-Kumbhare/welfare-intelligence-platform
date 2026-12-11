"""End-to-end API regression tests for Workstream B & D (Admin ingestion, serialization, state transitions, governance & rollback).

Executes real HTTP requests over ASGI against vidyasetu_test PostgreSQL & Redis DB 15,
directly covering the previously reproduced HTTP 500 crashes:
- POST /admin/snapshots/{id}/extract-rules (NameError: timezone)
- PATCH /admin/rule-candidates/{id} (MissingGreenlet on updated_at)
- POST /admin/rule-candidates/{id}/review (MissingGreenlet on updated_at)
- Rule candidate state transitions & post-publication immutability
- Safe append-only rollback + audit log + live citizen evaluation switch
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text

from app.cache import cache
from app.database import AsyncSessionLocal
from app.models.scheme_source import SchemeSource, SchemeSourceContent, SchemeSourceDocument


async def _cleanup(ids: dict[str, list[str]]) -> None:
    async with AsyncSessionLocal() as db:
        for cid in ids["citizens"]:
            await db.execute(text("DELETE FROM tbl_eligibility_assessment WHERE citizen_id = :c"), {"c": cid})
            await db.execute(
                text(
                    "DELETE FROM tbl_profile_fact_provenance WHERE fact_id IN "
                    "(SELECT fact_id FROM tbl_profile_fact WHERE citizen_id = :c)"
                ),
                {"c": cid},
            )
            await db.execute(text("DELETE FROM tbl_profile_fact WHERE citizen_id = :c"), {"c": cid})
            await db.execute(text("DELETE FROM tbl_demographic_profile WHERE citizen_id = :c"), {"c": cid})
            await db.execute(text("DELETE FROM tbl_financial_profile WHERE citizen_id = :c"), {"c": cid})
            await db.execute(text("DELETE FROM tbl_location_profile WHERE citizen_id = :c"), {"c": cid})
            await db.execute(text("DELETE FROM tbl_citizen_master WHERE citizen_id = :c"), {"c": cid})
        for sid in ids["schemes"]:
            await db.execute(text("UPDATE tbl_scheme_master SET active_rule_version_id = NULL WHERE scheme_id = :s"), {"s": sid})
            await db.execute(text("DELETE FROM tbl_eligibility_assessment WHERE scheme_id = :s"), {"s": sid})
            await db.execute(text("DELETE FROM tbl_scheme_rule_version WHERE scheme_id = :s"), {"s": sid})
            await db.execute(text("DELETE FROM tbl_scheme_rule_candidate WHERE scheme_id = :s"), {"s": sid})
            await db.execute(text("DELETE FROM tbl_scheme_source_document WHERE scheme_id = :s"), {"s": sid})
            await db.execute(text("DELETE FROM tbl_scheme_master WHERE scheme_id = :s"), {"s": sid})
        for did in ids["docs"]:
            await db.execute(text("DELETE FROM tbl_scheme_rule_candidate WHERE source_document_id = :d"), {"d": did})
            await db.execute(text("DELETE FROM tbl_scheme_source_content WHERE source_document_id = :d"), {"d": did})
            await db.execute(text("DELETE FROM tbl_scheme_source_document WHERE source_document_id = :d"), {"d": did})
        for src_id in ids.get("sources", []):
            await db.execute(text("DELETE FROM tbl_scheme_source WHERE source_id = :s"), {"s": src_id})
        for uid in ids["users"]:
            await db.execute(text("DELETE FROM tbl_admin_audit_log WHERE actor_user_id = :u"), {"u": uid})
            await db.execute(text("DELETE FROM tbl_user_session WHERE user_id = :u"), {"u": uid})
            await db.execute(text("DELETE FROM tbl_user_role WHERE user_id = :u"), {"u": uid})
            await db.execute(text("DELETE FROM tbl_user_account WHERE user_id = :u"), {"u": uid})
        await db.commit()
    try:
        if cache._client is not None:
            await cache._client.flushdb()
    except Exception:
        pass


@pytest.mark.asyncio
async def test_admin_extract_edit_review_publish_rollback_and_citizen_eval_e2e():
    from app.main import app

    tag = uuid.uuid4().hex[:8]
    ids: dict[str, list[str]] = {"users": [], "citizens": [], "schemes": [], "docs": [], "sources": []}

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            # 1. Create citizen + admin account
            cit_reg = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": f"ws_b_cit_{tag}@example.com",
                    "password": "Password123!",
                    "citizen": {
                        "full_name": "Kavita Shinde",
                        "date_of_birth": "2003-04-10",
                        "gender": "FEMALE",
                        "mobile_number": "9876543210",
                        "citizen_type": "STUDENT",
                        "profile_types": ["STUDENT"],
                        "demographic": {"social_category": "SC", "education_level": "GRADUATE"},
                        "financial": {"annual_income": 150000, "employment_status": "STUDENT", "poverty_category": "APL"},
                        "location": {"state": "Maharashtra", "district": "Pune", "area_type": "URBAN"},
                    },
                },
            )
            assert cit_reg.status_code == 201, cit_reg.text
            cit_uid = cit_reg.json()["user_id"]
            cit_hdr = {"Authorization": f"Bearer {cit_reg.json()['token']}"}
            cit_id = (await client.get("/api/v1/auth/me", headers=cit_hdr)).json()["citizen_id"]
            ids["users"].append(cit_uid)
            ids["citizens"].append(cit_id)

            adm_reg = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": f"ws_b_adm_{tag}@example.com",
                    "password": "Password123!",
                    "citizen": {
                        "full_name": "Admin Verifier",
                        "date_of_birth": "1990-01-01",
                        "gender": "MALE",
                        "citizen_type": "GENERAL",
                        "profile_types": [],
                        "demographic": {"social_category": "GEN", "education_level": "GRADUATE"},
                        "financial": {"is_bpl_card_holder": False, "is_income_tax_payer": False},
                        "location": {"state": "Maharashtra"},
                    },
                },
            )
            assert adm_reg.status_code == 201, adm_reg.text
            adm_uid = adm_reg.json()["user_id"]
            adm_hdr = {"Authorization": f"Bearer {adm_reg.json()['token']}"}
            adm_cid = (await client.get("/api/v1/auth/me", headers=adm_hdr)).json().get("citizen_id")
            if adm_cid:
                ids["citizens"].append(adm_cid)
            ids["users"].append(adm_uid)
            async with AsyncSessionLocal() as db:
                await db.execute(
                    text("INSERT INTO tbl_user_role (user_id, role) VALUES (:u, 'ADMIN')"),
                    {"u": adm_uid},
                )
                await db.commit()

            # 2. Create scheme + unlinked snapshot (scheme_id=None initially) to verify linking via PATCH
            sch = await client.post(
                "/api/v1/admin/schemes",
                headers=adm_hdr,
                json={
                    "scheme_name": f"Gov Ingestion Test Scheme {tag}",
                    "department_name": "Social Justice",
                    "scheme_category": "EDUCATION",
                    "target_persona": "STUDENT",
                    "group_combining_operator": "AND",
                    "status": "ACTIVE",
                },
            )
            assert sch.status_code == 201, sch.text
            scheme_id = sch.json()["scheme_id"]
            ids["schemes"].append(scheme_id)

            async with AsyncSessionLocal() as db:
                src = SchemeSource(
                    source_name=f"MahaGR Source {tag}",
                    source_type="GOVERNMENT_PORTAL",
                    base_url=f"https://example.gov.in/src_{tag}",
                )
                db.add(src)
                await db.flush()
                ids["sources"].append(str(src.source_id))
                doc = SchemeSourceDocument(
                    source_id=src.source_id,
                    document_name=f"GR_2026_{tag}",
                    document_url=f"https://example.gov.in/gr_{tag}",
                    document_type="GOVERNMENT_PDF",
                    processing_status="EXTRACTED",
                )
                db.add(doc)
                await db.flush()
                doc_id = str(doc.source_document_id)
                ids["docs"].append(doc_id)
                gr_text = (
                    "Maharashtra State Technical Scholarship Notification 2026.\n"
                    "Annual family income of the applicant should not exceed Rs 2.5 lakh.\n"
                    "Applicant must be a permanent resident of Maharashtra.\n"
                    "This scheme is applicable to girls belonging to SC category.\n"
                )
                db.add(
                    SchemeSourceContent(
                        source_document_id=doc.source_document_id,
                        content_type="RAW",
                        raw_content=gr_text,
                        normalized_content=gr_text,
                        processing_status="PROCESSED",
                    )
                )
                await db.commit()

                # Also verify extracting from a snapshot without RAW content fails cleanly with 400 (never 500)
                empty_doc = SchemeSourceDocument(
                    source_id=src.source_id,
                    document_name=f"EMPTY_{tag}",
                    document_url=f"https://example.gov.in/empty_{tag}",
                    document_type="GOVERNMENT_PDF",
                    processing_status="PENDING",
                )
                db.add(empty_doc)
                await db.flush()
                empty_doc_id = str(empty_doc.source_document_id)
                ids["docs"].append(empty_doc_id)
                await db.commit()

            empty_ext = await client.post(
                f"/api/v1/admin/snapshots/{empty_doc_id}/extract-rules",
                headers=adm_hdr,
                json={"force_strategy": "nlp"},
            )
            assert empty_ext.status_code == 400, empty_ext.text

            # 3. Real HTTP POST /extract-rules (previously crashed 500 NameError: timezone)
            ext = await client.post(
                f"/api/v1/admin/snapshots/{doc_id}/extract-rules",
                headers=adm_hdr,
                json={"force_strategy": "nlp"},
            )
            assert ext.status_code == 200, ext.text
            candidates = ext.json()["candidates"]
            assert len(candidates) >= 2
            c0_id = candidates[0]["candidate_id"]
            c1_id = candidates[1]["candidate_id"]

            # Also verify re-running extraction refreshes unreviewed rows without MissingGreenlet 500
            ext_again = await client.post(
                f"/api/v1/admin/snapshots/{doc_id}/extract-rules",
                headers=adm_hdr,
                json={"force_strategy": "nlp"},
            )
            assert ext_again.status_code == 200, ext_again.text

            # 4. Link unlinked candidate c0 to scheme + update tree via HTTP PATCH (previously MissingGreenlet 500)
            link_c0 = await client.patch(
                f"/api/v1/admin/rule-candidates/{c0_id}",
                headers=adm_hdr,
                json={"scheme_id": scheme_id, "rule_description": "Combined GR eligibility"},
            )
            assert link_c0.status_code == 200, link_c0.text
            assert link_c0.json()["scheme_id"] == scheme_id

            tree_v1 = {
                "type": "group",
                "group_name": "Combined GR Rules",
                "operator": "AND",
                "children": [
                    {
                        "type": "condition",
                        "parameter_name": "annual_income",
                        "operator": "<=",
                        "required_value": "250000",
                        "source_text": candidates[0]["source_text"],
                    },
                    {
                        "type": "condition",
                        "parameter_name": "social_category",
                        "operator": "==",
                        "required_value": "SC",
                        "source_text": candidates[0]["source_text"],
                    },
                ],
            }
            patch_tree = await client.patch(
                f"/api/v1/admin/rule-candidates/{c0_id}",
                headers=adm_hdr,
                json={"rule_tree": tree_v1},
            )
            assert patch_tree.status_code == 200, patch_tree.text
            assert patch_tree.json()["status"] == "CHANGES_REQUESTED"

            # 5. Review state transitions + HTTP POST /review (previously MissingGreenlet 500)
            rej = await client.post(
                f"/api/v1/admin/rule-candidates/{c0_id}/review",
                headers=adm_hdr,
                json={"decision": "REJECTED", "review_notes": "Checking rejection guard"},
            )
            assert rej.status_code == 200, rej.text
            assert rej.json()["status"] == "REJECTED"

            # Direct REJECTED -> APPROVED must be blocked (400)
            bad_jump = await client.post(
                f"/api/v1/admin/rule-candidates/{c0_id}/review",
                headers=adm_hdr,
                json={"decision": "APPROVED"},
            )
            assert bad_jump.status_code == 400

            reopen = await client.post(
                f"/api/v1/admin/rule-candidates/{c0_id}/review",
                headers=adm_hdr,
                json={"decision": "IN_REVIEW", "review_notes": "Re-opened"},
            )
            assert reopen.status_code == 200
            appr1 = await client.post(
                f"/api/v1/admin/rule-candidates/{c0_id}/review",
                headers=adm_hdr,
                json={"decision": "APPROVED", "review_notes": "Approved for v1"},
            )
            assert appr1.status_code == 200, appr1.text
            assert appr1.json()["status"] == "APPROVED"

            # 6. Diff & Publish v1 via HTTP
            diff1 = await client.get(f"/api/v1/admin/rule-candidates/{c0_id}/diff", headers=adm_hdr)
            assert diff1.status_code == 200
            pub1 = await client.post(
                f"/api/v1/admin/rule-candidates/{c0_id}/publish",
                headers=adm_hdr,
                json={"change_summary": "Initial v1 income <= 250000 and SC"},
            )
            assert pub1.status_code == 200, pub1.text
            v1_id = pub1.json()["version_id"]
            assert pub1.json()["version_number"] == 1
            assert pub1.json()["status"] == "ACTIVE"

            # Already-published candidate cannot be edited or re-reviewed (409)
            assert (
                await client.patch(
                    f"/api/v1/admin/rule-candidates/{c0_id}",
                    headers=adm_hdr,
                    json={"rule_description": "Tamper"},
                )
            ).status_code == 409
            assert (
                await client.post(
                    f"/api/v1/admin/rule-candidates/{c0_id}/review",
                    headers=adm_hdr,
                    json={"decision": "REJECTED"},
                )
            ).status_code == 409

            # Citizen evaluation uses v1 -> ELIGIBLE
            ev1 = await client.post(f"/api/v1/eligibility/evaluate/{cit_id}", headers=cit_hdr)
            assert ev1.status_code == 200
            m1 = [x for x in ev1.json() if x["scheme_id"] == scheme_id][0]
            assert m1["eligibility_status"] == "ELIGIBLE"
            assert m1["rule_version_id"] == v1_id

            # 7. Publish stricter v2 (annual_income <= 50000) -> citizen becomes NOT_ELIGIBLE
            await client.patch(
                f"/api/v1/admin/rule-candidates/{c1_id}",
                headers=adm_hdr,
                json={
                    "scheme_id": scheme_id,
                    "rule_tree": {
                        "type": "group",
                        "group_name": "Strict V2",
                        "operator": "AND",
                        "children": [
                            {
                                "type": "condition",
                                "parameter_name": "annual_income",
                                "operator": "<=",
                                "required_value": "50000",
                                "source_text": candidates[1]["source_text"],
                            }
                        ],
                    },
                },
            )
            await client.post(
                f"/api/v1/admin/rule-candidates/{c1_id}/review",
                headers=adm_hdr,
                json={"decision": "APPROVED"},
            )
            pub2 = await client.post(
                f"/api/v1/admin/rule-candidates/{c1_id}/publish",
                headers=adm_hdr,
                json={"change_summary": "Tighten income cap to 50000", "expected_active_version_id": v1_id},
            )
            assert pub2.status_code == 200, pub2.text
            v2_id = pub2.json()["version_id"]
            assert pub2.json()["version_number"] == 2

            ev2 = await client.post(f"/api/v1/eligibility/evaluate/{cit_id}", headers=cit_hdr)
            m2 = [x for x in ev2.json() if x["scheme_id"] == scheme_id][0]
            assert m2["eligibility_status"] == "NOT_ELIGIBLE"
            assert m2["rule_version_id"] == v2_id

            # 8. Roll back safely from v2 to v1 -> non-admin rejected (403), stale expected_active rejected (409)
            assert (
                await client.post(
                    f"/api/v1/admin/schemes/{scheme_id}/rule-versions/{v1_id}/rollback",
                    headers=cit_hdr,
                    json={"reason": "Unauthorized attempt"},
                )
            ).status_code == 403
            assert (
                await client.post(
                    f"/api/v1/admin/schemes/{scheme_id}/rule-versions/{v1_id}/rollback",
                    headers=adm_hdr,
                    json={"reason": "Stale preview", "expected_active_version_id": v1_id},
                )
            ).status_code == 409

            rb = await client.post(
                f"/api/v1/admin/schemes/{scheme_id}/rule-versions/{v1_id}/rollback",
                headers=adm_hdr,
                json={"reason": "Reverting overly strict 50k income cap", "expected_active_version_id": v2_id},
            )
            assert rb.status_code == 200, rb.text
            rb_body = rb.json()
            assert rb_body["version_number"] == 3
            assert rb_body["status"] == "ACTIVE"
            assert "Rollback to v1:" in rb_body["change_summary"]
            v3_id = rb_body["version_id"]

            # History preserved cleanly: v3=ACTIVE, v2=ROLLED_BACK, v1=SUPERSEDED
            hist = (await client.get(f"/api/v1/admin/schemes/{scheme_id}/rule-versions", headers=adm_hdr)).json()
            status_by_ver = {v["version_number"]: v["status"] for v in hist["items"]}
            assert status_by_ver == {3: "ACTIVE", 2: "ROLLED_BACK", 1: "SUPERSEDED"}

            # Citizen immediately evaluates against restored v3 (ELIGIBLE again)
            ev3 = await client.post(f"/api/v1/eligibility/evaluate/{cit_id}", headers=cit_hdr)
            m3 = [x for x in ev3.json() if x["scheme_id"] == scheme_id][0]
            assert m3["eligibility_status"] == "ELIGIBLE"
            assert m3["rule_version_id"] == v3_id

            # Audit log captured both publication and rollback actions
            audits = (await client.get("/api/v1/admin/audit-logs", headers=adm_hdr, params={"page_size": 15})).json()
            actions = [a["action"] for a in audits["items"]]
            assert "SCHEME_RULE_VERSION_ROLLED_BACK" in actions
            assert "SCHEME_RULE_VERSION_PUBLISHED" in actions
    finally:
        await _cleanup(ids)
