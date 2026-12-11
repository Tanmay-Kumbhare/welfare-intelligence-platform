"""
Batch 4B Tests: Controlled Scheme Publishing and Version Management.

Covers all 14 required verification scenarios against isolated PostgreSQL 16
and Redis DB 15 without touching EligibilityEngine, AstEvaluator, live Supabase,
or protected Users routes/components.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.main import app
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.scheme import SchemeDocumentMaster, SchemeMaster
from app.models.scheme_candidate_bundle import SchemeCandidateBundle
from app.models.scheme_metadata_candidate import (
    SchemeDocumentCandidate,
    SchemeMetadataCandidate,
)
from app.models.scheme_publication_version import SchemePublicationVersion
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_rule_version import SchemeRuleVersion
from app.models.scheme_source import (
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
)
from app.repositories.auth_repository import AuthRepository
from app.schemas.scheme_publication import BundlePublishRequest
from app.schemas.scheme_review_bundle import SchemeCandidateLinkRequest
from app.services.eligibility_ast_extraction_service import EligibilityAstExtractionService
from app.services.scheme_candidate_linking_service import SchemeCandidateLinkingService
from app.services.scheme_metadata_extraction_service import (
    SchemeMetadataExtractionService,
)
from app.services.scheme_publishing_service import (
    SchemePublishingError,
    SchemePublishingService,
)

_test_db_url = (
    os.environ.get("TEST_DATABASE_URL")
    or get_settings().TEST_DATABASE_URL
    or get_settings().DATABASE_URL
)
_test_engine = create_async_engine(_test_db_url, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def _run_sync(coro):
    return asyncio.run(coro)


def _make_user(role: str | None = "ADMIN") -> dict:
    marker = uuid.uuid4().hex[:8]
    email = f"b4b_{'admin' if role == 'ADMIN' else 'user'}_{marker}@example.com"

    async def _create():
        async with _TestSession() as s:
            user = UserAccount(
                email=email,
                password_hash="not_a_real_hash",
                full_name=f"B4B {role or 'NONE'} {marker}",
                provider="LOCAL",
            )
            s.add(user)
            await s.flush()
            if role:
                s.add(UserRole(user_id=user.user_id, role=role))
            token = uuid.uuid4().hex + uuid.uuid4().hex
            await AuthRepository(s).create_session(user.user_id, token, ttl_hours=1.0)
            await s.commit()
            return {"user_id": user.user_id, "email": email, "token": token}

    return _run_sync(_create())


def _cleanup_user(info: dict) -> None:
    async def _drop():
        async with _TestSession() as s:
            await s.execute(
                delete(AdminAuditLog).where(AdminAuditLog.actor_user_id == info["user_id"])
            )
            await s.execute(
                delete(UserSession).where(UserSession.user_id == info["user_id"])
            )
            await s.execute(delete(UserRole).where(UserRole.user_id == info["user_id"]))
            await s.execute(
                delete(UserAccount).where(UserAccount.user_id == info["user_id"])
            )
            await s.commit()

    _run_sync(_drop())


def _cleanup_artifacts(
    *,
    source_ids: list[uuid.UUID] | None = None,
    scheme_ids: list[uuid.UUID] | None = None,
    bundle_ids: list[uuid.UUID] | None = None,
) -> None:
    async def _drop():
        s_ids = list(source_ids or [])
        sc_ids = list(scheme_ids or [])
        b_ids = list(bundle_ids or [])
        async with _TestSession() as s:
            doc_ids: list[uuid.UUID] = []
            if s_ids:
                doc_ids = list(
                    (
                        await s.execute(
                            select(SchemeSourceDocument.source_document_id).where(
                                SchemeSourceDocument.source_id.in_(s_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            # Discover any schemes & bundles created dynamically from these docs/bundles
            if b_ids:
                b_schemes = list(
                    (
                        await s.execute(
                            select(SchemeCandidateBundle.scheme_id).where(
                                SchemeCandidateBundle.bundle_id.in_(b_ids),
                                SchemeCandidateBundle.scheme_id.is_not(None),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                sc_ids.extend(b_schemes)
                p_schemes = list(
                    (
                        await s.execute(
                            select(SchemePublicationVersion.scheme_id).where(
                                SchemePublicationVersion.bundle_id.in_(b_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                sc_ids.extend(p_schemes)

            if doc_ids:
                for model in (
                    SchemeMetadataCandidate,
                    SchemeDocumentCandidate,
                    SchemeRuleCandidate,
                ):
                    b_found = list(
                        (
                            await s.execute(
                                select(model.bundle_id).where(
                                    model.source_document_id.in_(doc_ids),
                                    model.bundle_id.is_not(None),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    b_ids.extend(b_found)
                    s_found = list(
                        (
                            await s.execute(
                                select(model.scheme_id).where(
                                    model.source_document_id.in_(doc_ids),
                                    model.scheme_id.is_not(None),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    sc_ids.extend(s_found)

            sc_ids = list(set(sc_ids))
            b_ids = list(set(b_ids))

            if sc_ids:
                # Break circular FK SchemeMaster.active_rule_version_id -> SchemeRuleVersion
                await s.execute(
                    update(SchemeMaster)
                    .where(SchemeMaster.scheme_id.in_(sc_ids))
                    .values(active_rule_version_id=None)
                )
                pub_ids = list(
                    (
                        await s.execute(
                            select(SchemePublicationVersion.publication_id).where(
                                SchemePublicationVersion.scheme_id.in_(sc_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                rv_ids = list(
                    (
                        await s.execute(
                            select(SchemeRuleVersion.version_id).where(
                                SchemeRuleVersion.scheme_id.in_(sc_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if pub_ids or rv_ids:
                    await s.execute(
                        delete(AdminAuditLog).where(
                            AdminAuditLog.entity_id.in_([*pub_ids, *rv_ids, *sc_ids])
                        )
                    )
                await s.execute(
                    delete(SchemePublicationVersion).where(
                        SchemePublicationVersion.scheme_id.in_(sc_ids)
                    )
                )
                await s.execute(
                    delete(SchemeRuleVersion).where(
                        SchemeRuleVersion.scheme_id.in_(sc_ids)
                    )
                )
                await s.execute(
                    delete(SchemeDocumentMaster).where(
                        SchemeDocumentMaster.scheme_id.in_(sc_ids)
                    )
                )

            if b_ids:
                pub_b_ids = list(
                    (
                        await s.execute(
                            select(SchemePublicationVersion.publication_id).where(
                                SchemePublicationVersion.bundle_id.in_(b_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if pub_b_ids:
                    await s.execute(
                        delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(pub_b_ids))
                    )
                    await s.execute(
                        delete(SchemePublicationVersion).where(
                            SchemePublicationVersion.publication_id.in_(pub_b_ids)
                        )
                    )

            if doc_ids:
                r_ids = list(
                    (
                        await s.execute(
                            select(SchemeRuleCandidate.candidate_id).where(
                                SchemeRuleCandidate.source_document_id.in_(doc_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                m_ids = list(
                    (
                        await s.execute(
                            select(SchemeMetadataCandidate.candidate_id).where(
                                SchemeMetadataCandidate.source_document_id.in_(doc_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                d_ids = list(
                    (
                        await s.execute(
                            select(SchemeDocumentCandidate.doc_candidate_id).where(
                                SchemeDocumentCandidate.source_document_id.in_(doc_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if doc_ids or r_ids or m_ids or d_ids or b_ids:
                    await s.execute(
                        delete(AdminAuditLog).where(
                            AdminAuditLog.entity_id.in_(
                                [*doc_ids, *r_ids, *m_ids, *d_ids, *b_ids]
                            )
                        )
                    )
                await s.execute(
                    delete(SchemeRuleCandidate).where(
                        SchemeRuleCandidate.source_document_id.in_(doc_ids)
                    )
                )
                await s.execute(
                    delete(SchemeDocumentCandidate).where(
                        SchemeDocumentCandidate.source_document_id.in_(doc_ids)
                    )
                )
                await s.execute(
                    delete(SchemeMetadataCandidate).where(
                        SchemeMetadataCandidate.source_document_id.in_(doc_ids)
                    )
                )
                await s.execute(
                    delete(SchemeSourceContent).where(
                        SchemeSourceContent.source_document_id.in_(doc_ids)
                    )
                )
                await s.execute(
                    delete(SchemeSourceDocument).where(
                        SchemeSourceDocument.source_document_id.in_(doc_ids)
                    )
                )
            if b_ids:
                await s.execute(
                    delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(b_ids))
                )
                await s.execute(
                    delete(SchemeCandidateBundle).where(
                        SchemeCandidateBundle.bundle_id.in_(b_ids)
                    )
                )
            if s_ids:
                await s.execute(
                    delete(SchemeSource).where(SchemeSource.source_id.in_(s_ids))
                )
            if sc_ids:
                await s.execute(
                    delete(SchemeMaster).where(SchemeMaster.scheme_id.in_(sc_ids))
                )
            await s.commit()

    _run_sync(_drop())


async def _create_linked_bundle(
    session,
    *,
    source_id: uuid.UUID,
    admin_user: UserAccount,
    scheme_name: str,
    official_id: str | None,
    normalized_text: str,
    scheme_id: uuid.UUID | None = None,
    approve_all: bool = True,
) -> tuple[
    SchemeCandidateBundle,
    SchemeMetadataCandidate,
    list[SchemeDocumentCandidate],
    SchemeRuleCandidate,
]:
    doc = SchemeSourceDocument(
        source_id=source_id,
        scheme_id=scheme_id,
        document_name=f"b4b-{uuid.uuid4().hex[:6]}.pdf",
        document_url=f"https://example.gov.in/{uuid.uuid4().hex[:8]}.pdf",
        document_type="GUIDELINE",
        language="en",
        detected_language="en",
        version=1,
        content_hash=hashlib.sha256(normalized_text.encode("utf-8")).hexdigest(),
        content_type="application/pdf",
        ingestion_mode="MANUAL_PDF_UPLOAD",
        processing_status="PROCESSED",
        translation_status="PROCESSED",
    )
    session.add(doc)
    await session.flush()

    norm = SchemeSourceContent(
        source_document_id=doc.source_document_id,
        content_type="NORMALIZED",
        raw_content=normalized_text,
        language="en",
        processing_status="PROCESSED",
    )
    session.add(norm)
    await session.flush()

    meta, _ = await SchemeMetadataExtractionService(session).extract_metadata_from_snapshot(
        doc.source_document_id,
        scheme_id=scheme_id,
        force_strategy="deterministic",
        admin_user=admin_user,
    )
    meta.scheme_name = scheme_name
    if official_id is not None:
        meta.official_scheme_identifier = official_id
    await session.flush()

    rule, _ = await EligibilityAstExtractionService(session).extract_ast_from_snapshot(
        doc.source_document_id,
        scheme_id=scheme_id,
        metadata_candidate_id=meta.candidate_id,
        force_strategy="deterministic",
        admin_user=admin_user,
    )
    await session.flush()

    docs = list(meta.documents)
    if approve_all:
        meta.status = "APPROVED"
        meta.reviewed_by_user_id = admin_user.user_id
        for d in docs:
            d.status = "APPROVED"
            d.reviewed_by_user_id = admin_user.user_id
        rule.status = "APPROVED"
        rule.reviewed_by_user_id = admin_user.user_id
        await session.flush()

    link_svc = SchemeCandidateLinkingService(session)
    link_res = await link_svc.link_candidates(
        SchemeCandidateLinkRequest(
            scheme_id=scheme_id,
            canonical_scheme_name=scheme_name,
            official_scheme_identifier=official_id,
            metadata_candidate_ids=[meta.candidate_id],
            document_candidate_ids=[d.doc_candidate_id for d in docs],
            eligibility_candidate_ids=[rule.candidate_id],
        ),
        admin_user=admin_user,
    )
    bundle = await session.get(SchemeCandidateBundle, link_res.bundle.bundle_id)
    assert bundle is not None
    return bundle, meta, docs, rule


# ----------------------------------------------------------------------
# Tests 1, 2, 3, 7, 8, 9, 12, 13: Metadata, Document, Rule & Coordinated
# Publishing, Duplicate Prevention, History Preservation & Rollback
# ----------------------------------------------------------------------


def test_coordinated_publish_versioning_duplicate_guard_and_rollback():
    admin = _make_user("ADMIN")
    created_sources: list[uuid.UUID] = []
    created_bundles: list[uuid.UUID] = []
    created_schemes: list[uuid.UUID] = []

    async def _setup():
        async with _TestSession() as s:
            admin_obj = await s.get(UserAccount, admin["user_id"])
            src = SchemeSource(
                source_name=f"B4B Publish Source {uuid.uuid4().hex[:6]}",
                source_type="GOVERNMENT_PORTAL",
                base_url="https://mahadbt.maharashtra.gov.in",
                status="ACTIVE",
            )
            s.add(src)
            await s.flush()
            created_sources.append(src.source_id)

            v1_text = (
                "=== Page 1 ===\n"
                "Scheme Name: VidyaSetu Krishi Vikas Scheme\n"
                "Department: Department of Agriculture\n"
                "Category: Agriculture\n"
                "Benefits: Rs. 10,000 annual support.\n"
                "Application Mode: Online via https://agri.maharashtra.gov.in/apply\n"
                "## Eligibility\n"
                "Minimum age 18 years.\n"
                "Annual family income must not exceed Rs. 2.5 lakh.\n"
                "Required Documents:\n"
                "- Aadhaar Card (Mandatory)\n"
                "- Income Certificate (Mandatory)\n"
            )
            b1, m1, dc1, r1 = await _create_linked_bundle(
                s,
                source_id=src.source_id,
                admin_user=admin_obj,
                scheme_name="VidyaSetu Krishi Vikas Scheme",
                official_id="VKVS-2026-V1",
                normalized_text=v1_text,
                approve_all=True,
            )
            created_bundles.append(b1.bundle_id)
            await s.commit()
            return src.source_id, b1.bundle_id, m1.candidate_id, [d.doc_candidate_id for d in dc1], r1.candidate_id

    src_id, b1_id, m1_id, dc1_ids, r1_id = _run_sync(_setup())

    try:
        headers = {"Authorization": f"Bearer {admin['token']}"}
        with TestClient(app) as client:
            # 1. Read-only Preview (Test 14 part B: preview creates zero live records!)
            prev_resp = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}/publish-preview",
                headers=headers,
                json={"publish_metadata": True, "publish_documents": True, "publish_rules": True},
            )
            assert prev_resp.status_code == 200, prev_resp.text
            pv = prev_resp.json()
            assert pv["can_publish"] is True
            assert pv["will_create_scheme"] is True
            assert pv["publish_mode"] == "COORDINATED"
            assert {dc["document_type"] for dc in pv["document_changes"]} >= {
                "AADHAAR",
                "INCOME_CERTIFICATE",
            }
            # Verify SchemeMaster still does NOT exist after preview!
            async def _check_no_scheme_yet():
                async with _TestSession() as s:
                    sm = (
                        await s.execute(
                            select(SchemeMaster).where(
                                SchemeMaster.scheme_name == "VidyaSetu Krishi Vikas Scheme"
                            )
                        )
                    ).scalar_one_or_none()
                    assert sm is None

            _run_sync(_check_no_scheme_yet())

            # 2. Coordinated atomic publication (Tests 1, 2, 3, 8)
            pub_resp = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}/publish",
                headers=headers,
                json={"change_summary": "Initial coordinated v1 publish"},
            )
            assert pub_resp.status_code == 200, pub_resp.text
            p1 = pub_resp.json()
            scheme_id = p1["scheme_id"]
            created_schemes.append(uuid.UUID(scheme_id))
            p1_id = p1["publication_id"]
            v1_rule_id = p1["rule_version_id"]

            assert p1["publication_number"] == 1
            assert p1["status"] == "ACTIVE"
            assert p1["publish_mode"] == "COORDINATED"
            assert p1["published_components_json"]["metadata"] is True
            assert p1["published_components_json"]["documents"] is True
            assert p1["published_components_json"]["rules"] is True
            assert p1["metadata_snapshot_json"]["scheme_name"] == "VidyaSetu Krishi Vikas Scheme"
            assert p1["metadata_snapshot_json"]["scheme_version"] == 1
            assert len(p1["documents_snapshot_json"]) == 2
            assert v1_rule_id is not None

            # Verify live SchemeMaster, SchemeDocumentMaster & active SchemeRuleVersion
            async def _verify_v1_live():
                async with _TestSession() as s:
                    sm = await s.get(SchemeMaster, uuid.UUID(scheme_id))
                    assert sm is not None
                    assert sm.department_name == "Department of Agriculture"
                    assert str(sm.active_rule_version_id) == v1_rule_id
                    docs = list(
                        (
                            await s.execute(
                                select(SchemeDocumentMaster).where(
                                    SchemeDocumentMaster.scheme_id == sm.scheme_id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert {d.document_type for d in docs} == {"AADHAAR", "INCOME_CERTIFICATE"}

            _run_sync(_verify_v1_live())

            # 3. Duplicate publication prevention on retry (Test 7)
            dup_resp = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}/publish",
                headers=headers,
                json={"change_summary": "Duplicate retry should be blocked"},
            )
            assert dup_resp.status_code == 409

            # 4. Second update bundle linked to SAME scheme: preserves existing metadata & docs,
            # adds new BANK_PASSBOOK, updates description preserving optional missing fields,
            # publishes v2 rule version preserving v1 as SUPERSEDED!
            async def _setup_v2_bundle():
                async with _TestSession() as s:
                    admin_obj = await s.get(UserAccount, admin["user_id"])
                    v2_text = (
                        "=== Page 1 ===\n"
                        "Scheme Name: VidyaSetu Krishi Vikas Scheme\n"
                        "Benefits: Enhanced Rs. 15,000 annual grant.\n"
                        "## Eligibility\n"
                        "Minimum age 21 years.\n"
                        "Annual family income must not exceed Rs. 3 lakh.\n"
                        "Required Documents:\n"
                        "- Aadhaar Card (Optional)\n"
                        "- Bank Passbook (Mandatory)\n"
                    )
                    b2, m2, dc2, r2 = await _create_linked_bundle(
                        s,
                        source_id=src_id,
                        admin_user=admin_obj,
                        scheme_name="VidyaSetu Krishi Vikas Scheme",
                        official_id="VKVS-2026-V1",
                        normalized_text=v2_text,
                        scheme_id=uuid.UUID(scheme_id),
                        approve_all=True,
                    )
                    # Clear department_name on m2 to verify existing SchemeMaster.department_name is PRESERVED!
                    m2.department_name = None
                    created_bundles.append(b2.bundle_id)
                    await s.commit()
                    return (
                        b2.bundle_id,
                        m2.candidate_id,
                        [d.doc_candidate_id for d in dc2],
                        r2.candidate_id,
                    )

            b2_id, m2_id, dc2_ids, r2_id = _run_sync(_setup_v2_bundle())
            # Without explicit component IDs when multiple approved candidates exist, ambiguity blocks!
            ambig = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b2_id}/publish-components",
                headers=headers,
                json={"change_summary": "Ambiguous without explicit selection"},
            )
            assert ambig.status_code in (400, 409)

            pub2_resp = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b2_id}/publish-components",
                headers=headers,
                json={
                    "change_summary": "Coordinated v2 revision with PRESERVE_EXISTING on docs",
                    "publish_metadata": True,
                    "publish_documents": True,
                    "publish_rules": True,
                    "metadata_candidate_id": str(m2_id),
                    "document_candidate_ids": [str(x) for x in dc2_ids],
                    "eligibility_candidate_id": str(r2_id),
                    "document_merge_mode": "PRESERVE_EXISTING",
                },
            )
            assert pub2_resp.status_code == 200, pub2_resp.text
            p2 = pub2_resp.json()
            p2_id = p2["publication_id"]
            v2_rule_id = p2["rule_version_id"]
            assert p2["publication_number"] == 2
            assert p2["status"] == "ACTIVE"
            assert v2_rule_id != v1_rule_id
            # Department preserved because m2 omitted it
            assert p2["metadata_snapshot_json"]["department_name"] == "Department of Agriculture"
            assert p2["metadata_snapshot_json"]["scheme_version"] == 2
            # INCOME_CERTIFICATE was never silently deleted, AADHAAR mandatory_flag stayed True (PRESERVE_EXISTING), BANK_PASSBOOK added!
            docs_by_t = {d["document_type"]: d for d in p2["documents_snapshot_json"]}
            assert set(docs_by_t.keys()) == {"AADHAAR", "BANK_PASSBOOK", "INCOME_CERTIFICATE"}
            assert docs_by_t["AADHAAR"]["mandatory_flag"] is True

            # Verify Test 13: v1 SchemeRuleVersion is preserved and SUPERSEDED!
            async def _verify_v1_preserved_superseded():
                async with _TestSession() as s:
                    p1_row = await s.get(SchemePublicationVersion, uuid.UUID(p1_id))
                    v1_row = await s.get(SchemeRuleVersion, uuid.UUID(v1_rule_id))
                    v2_row = await s.get(SchemeRuleVersion, uuid.UUID(v2_rule_id))
                    assert p1_row.status == "SUPERSEDED"
                    assert v1_row.status == "SUPERSEDED"
                    assert v2_row.status == "ACTIVE"

            _run_sync(_verify_v1_preserved_superseded())

            # 5. Rollback to p1 (Tests 9, 12, 13)
            rb_resp = client.post(
                f"/api/v1/admin/schemes/{scheme_id}/publications/{p1_id}/rollback",
                headers=headers,
                json={
                    "reason": "Revert v2 grant & rule threshold change back to v1",
                    "expected_active_publication_id": p2_id,
                },
            )
            assert rb_resp.status_code == 200, rb_resp.text
            p3 = rb_resp.json()
            assert p3["publication_number"] == 3
            assert p3["status"] == "ACTIVE"
            assert p3["publish_mode"] == "ROLLBACK"
            assert p3["rolled_back_from_publication_id"] == p1_id
            assert {d["document_type"] for d in p3["documents_snapshot_json"]} == {
                "AADHAAR",
                "INCOME_CERTIFICATE",
            }
            assert p3["rule_version_id"] is not None
            assert p3["rule_version_id"] not in (v1_rule_id, v2_rule_id)

            # History & specific publication endpoints
            hist_resp = client.get(
                f"/api/v1/admin/schemes/{scheme_id}/publications",
                headers=headers,
            )
            assert hist_resp.status_code == 200
            hj = hist_resp.json()
            assert hj["total"] == 3
            statuses_by_num = {
                item["publication"]["publication_number"]: item["publication"]["status"]
                for item in hj["items"]
            }
            assert statuses_by_num == {1: "SUPERSEDED", 2: "ROLLED_BACK", 3: "ACTIVE"}
            # Audit events recorded on publications
            assert any(
                ev["action"] == "SCHEME_PUBLICATION_ROLLED_BACK"
                for ev in hj["items"][0]["audit_events"]
            )
            assert any(
                ev["action"] == "SCHEME_BUNDLE_PUBLISHED"
                for ev in hj["items"][2]["audit_events"]
            )

            single_pub = client.get(
                f"/api/v1/admin/schemes/{scheme_id}/publications/{p2_id}",
                headers=headers,
            )
            assert single_pub.status_code == 200
            assert single_pub.json()["status"] == "ROLLED_BACK"
    finally:
        _cleanup_artifacts(
            source_ids=created_sources,
            scheme_ids=created_schemes,
            bundle_ids=created_bundles,
        )
        _cleanup_user(admin)


# ----------------------------------------------------------------------
# Tests 4, 5, 6, 10: Unapproved, INVALID, NEEDS_REVIEW rejections &
# Atomicity (failed coordinated publish leaves ZERO partial data!)
# ----------------------------------------------------------------------


def test_rejections_and_atomic_rollback_on_partial_failure():
    admin = _make_user("ADMIN")
    created_sources: list[uuid.UUID] = []
    created_bundles: list[uuid.UUID] = []
    created_schemes: list[uuid.UUID] = []

    async def _setup():
        async with _TestSession() as s:
            admin_obj = await s.get(UserAccount, admin["user_id"])
            src = SchemeSource(
                source_name=f"B4B Guard Source {uuid.uuid4().hex[:6]}",
                source_type="GOVERNMENT_PDF",
                base_url="https://example.gov.in",
                status="ACTIVE",
            )
            s.add(src)
            await s.flush()
            created_sources.append(src.source_id)

            b_unapp, m_u, dc_u, r_u = await _create_linked_bundle(
                s,
                source_id=src.source_id,
                admin_user=admin_obj,
                scheme_name="Unapproved Guard Scheme",
                official_id="UGS-01",
                normalized_text=(
                    "=== Page 1 ===\n"
                    "Scheme Name: Unapproved Guard Scheme\n"
                    "Minimum age 18 years.\n"
                    "Required Documents:\n- Aadhaar Card (Mandatory)\n"
                ),
                approve_all=False,
            )
            created_bundles.append(b_unapp.bundle_id)

            # Bundle with valid APPROVED metadata + docs, but INVALID eligibility rule (atomic failure!)
            b_inv, m_i, dc_i, r_i = await _create_linked_bundle(
                s,
                source_id=src.source_id,
                admin_user=admin_obj,
                scheme_name="Atomic Failure Invalid Scheme",
                official_id="AFIS-02",
                normalized_text=(
                    "=== Page 1 ===\n"
                    "Scheme Name: Atomic Failure Invalid Scheme\n"
                    "Minimum age 18 years.\n"
                    "Required Documents:\n- Aadhaar Card (Mandatory)\n"
                ),
                approve_all=True,
            )
            r_i.validation_status = "INVALID"
            r_i.validation_warnings = [
                {"code": "CONFLICTING_BOUNDS", "severity": "CRITICAL", "detail": "Bad bounds"}
            ]
            created_bundles.append(b_inv.bundle_id)

            # Bundle with NEEDS_REVIEW eligibility rule
            b_nr, m_nr, dc_nr, r_nr = await _create_linked_bundle(
                s,
                source_id=src.source_id,
                admin_user=admin_obj,
                scheme_name="Needs Review Guard Scheme",
                official_id="NRGS-03",
                normalized_text=(
                    "=== Page 1 ===\n"
                    "Scheme Name: Needs Review Guard Scheme\n"
                    "Minimum age 18 years.\n"
                ),
                approve_all=True,
            )
            r_nr.validation_status = "NEEDS_REVIEW"
            created_bundles.append(b_nr.bundle_id)

            await s.commit()
            return b_unapp.bundle_id, m_u.candidate_id, [d.doc_candidate_id for d in dc_u], r_u.candidate_id, b_inv.bundle_id, b_nr.bundle_id

    b_unapp_id, m_u_id, dc_u_ids, r_u_id, b_inv_id, b_nr_id = _run_sync(_setup())

    try:
        headers = {"Authorization": f"Bearer {admin['token']}"}
        with TestClient(app) as client:
            # 1. Unapproved candidate rejection (Test 4)
            resp_unapp = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b_unapp_id}/publish",
                headers=headers,
                json={"change_summary": "Should fail unapproved"},
            )
            assert resp_unapp.status_code == 400

            # Approve ONLY metadata, keep document & eligibility unapproved -> RULES_ONLY & DOCUMENTS_ONLY still fail!
            client.post(
                f"/api/v1/admin/metadata-candidates/{m_u_id}/review",
                headers=headers,
                json={"decision": "APPROVED"},
            )
            assert (
                client.post(
                    f"/api/v1/admin/scheme-review-bundles/{b_unapp_id}/publish",
                    headers=headers,
                    json={"change_summary": "Should fail unapproved docs/rules"},
                ).status_code
                == 400
            )

            # 2. Metadata-only succeeds cleanly when metadata approved & others deselected!
            meta_only = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b_unapp_id}/publish",
                headers=headers,
                json={
                    "change_summary": "Publish approved metadata only",
                    "publish_metadata": True,
                    "publish_documents": False,
                    "publish_rules": False,
                },
            )
            assert meta_only.status_code == 200, meta_only.text
            unapp_scheme_id = meta_only.json()["scheme_id"]
            created_schemes.append(uuid.UUID(unapp_scheme_id))
            assert meta_only.json()["publish_mode"] == "METADATA_ONLY"
            # Confirm unapproved children were NOT silently approved or published!
            assert meta_only.json()["documents_snapshot_json"] == []
            assert meta_only.json()["rule_version_id"] is None

            # Approve doc only -> document-only publish succeeds!
            for did in dc_u_ids:
                client.post(
                    f"/api/v1/admin/document-candidates/{did}/review",
                    headers=headers,
                    json={"decision": "APPROVED"},
                )
            doc_only = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b_unapp_id}/publish",
                headers=headers,
                json={
                    "change_summary": "Publish approved documents only",
                    "publish_metadata": False,
                    "publish_documents": True,
                    "publish_rules": False,
                },
            )
            assert doc_only.status_code == 200, doc_only.text
            assert doc_only.json()["publish_mode"] == "DOCUMENTS_ONLY"
            assert {d["document_type"] for d in doc_only.json()["documents_snapshot_json"]} == {
                "AADHAAR"
            }

            # 3. INVALID candidate rejection & zero partial writes (Tests 5 & 10)
            inv_resp = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b_inv_id}/publish",
                headers=headers,
                json={"change_summary": "Should fail due to INVALID rule"},
            )
            assert inv_resp.status_code == 400

            # 4. NEEDS_REVIEW candidate rejection (Test 6)
            nr_resp = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b_nr_id}/publish",
                headers=headers,
                json={"change_summary": "Should fail due to NEEDS_REVIEW rule"},
            )
            assert nr_resp.status_code == 400

            # Confirm NEITHER invalid nor needs-review scheme was partially created in SchemeMaster!
            async def _verify_zero_partial_data():
                async with _TestSession() as s:
                    cnt = (
                        await s.execute(
                            select(func.count())
                            .select_from(SchemeMaster)
                            .where(
                                SchemeMaster.scheme_name.in_(
                                    [
                                        "Atomic Failure Invalid Scheme",
                                        "Needs Review Guard Scheme",
                                    ]
                                )
                            )
                        )
                    ).scalar_one()
                    assert cnt == 0

            _run_sync(_verify_zero_partial_data())

            # 5. Simulate mid-transaction DB failure during rule publish on clean metadata+docs (Test 10)
            async def _simulate_mid_flight_error():
                async with _TestSession() as s:
                    admin_obj = await s.get(UserAccount, admin["user_id"])
                    # Approve r_u so everything is valid; force rule_publisher to fail midway!
                    ru = await s.get(SchemeRuleCandidate, r_u_id)
                    ru.status = "APPROVED"
                    ru.reviewed_by_user_id = admin_obj.user_id
                    await s.flush()

                    svc = SchemePublishingService(s)

                    async def _boom(*args, **kwargs):
                        raise SchemePublishingError("Simulated downstream rule write crash", status_code=500)

                    svc.rule_publisher.publish_candidate = _boom  # type: ignore[method-assign]
                    with pytest.raises(SchemePublishingError, match="Simulated downstream"):
                        await svc.publish_bundle(
                            b_unapp_id,
                            BundlePublishRequest(
                                change_summary="Atomic rollback test",
                                publish_metadata=True,
                                publish_documents=False,
                                publish_rules=True,
                            ),
                            publisher=admin_obj,
                        )
                    await s.rollback()

                # Verify SchemeMaster version stayed at 2 (not incremented to 3!)
                async with _TestSession() as s2:
                    sm = await s2.get(SchemeMaster, uuid.UUID(unapp_scheme_id))
                    assert sm.scheme_version == 2
                    pub_cnt = (
                        await s2.execute(
                            select(func.count())
                            .select_from(SchemePublicationVersion)
                            .where(SchemePublicationVersion.scheme_id == sm.scheme_id)
                        )
                    ).scalar_one()
                    assert pub_cnt == 2

            _run_sync(_simulate_mid_flight_error())
    finally:
        _cleanup_artifacts(
            source_ids=created_sources,
            scheme_ids=created_schemes,
            bundle_ids=created_bundles,
        )
        _cleanup_user(admin)


# ----------------------------------------------------------------------
# Test 11: Concurrent publishing protection (row locks & single active pub)
# ----------------------------------------------------------------------


def test_concurrent_publishing_protection():
    admin = _make_user("ADMIN")
    created_sources: list[uuid.UUID] = []
    created_bundles: list[uuid.UUID] = []

    async def _setup():
        async with _TestSession() as s:
            admin_obj = await s.get(UserAccount, admin["user_id"])
            src = SchemeSource(
                source_name=f"B4B Concurrent Source {uuid.uuid4().hex[:6]}",
                source_type="GOVERNMENT_PORTAL",
                base_url="https://example.gov.in",
                status="ACTIVE",
            )
            s.add(src)
            await s.flush()
            created_sources.append(src.source_id)

            bundle, _, _, _ = await _create_linked_bundle(
                s,
                source_id=src.source_id,
                admin_user=admin_obj,
                scheme_name=f"Concurrent Scheme {uuid.uuid4().hex[:6]}",
                official_id=f"CONC-{uuid.uuid4().hex[:6]}",
                normalized_text=(
                    "=== Page 1 ===\n"
                    "Minimum age 18 years.\n"
                    "Required Documents:\n- Aadhaar Card (Mandatory)\n"
                ),
                approve_all=True,
            )
            created_bundles.append(bundle.bundle_id)
            await s.commit()
            return bundle.bundle_id

    bundle_id = _run_sync(_setup())

    try:
        async def _race():
            async def _worker():
                async with _TestSession() as s:
                    admin_obj = await s.get(UserAccount, admin["user_id"])
                    svc = SchemePublishingService(s)
                    try:
                        pub = await svc.publish_bundle(
                            bundle_id,
                            BundlePublishRequest(change_summary="Concurrent race attempt"),
                            publisher=admin_obj,
                        )
                        await s.commit()
                        return ("OK", pub.publication_id)
                    except SchemePublishingError as exc:
                        await s.rollback()
                        return ("ERR", exc.status_code)

            res1, res2 = await asyncio.gather(_worker(), _worker())
            statuses = sorted([res1[0], res2[0]])
            assert statuses == ["ERR", "OK"], (res1, res2)
            err_code = res1[1] if res1[0] == "ERR" else res2[1]
            assert err_code == 409

            async with _TestSession() as check_s:
                pubs = list(
                    (
                        await check_s.execute(
                            select(SchemePublicationVersion).where(
                                SchemePublicationVersion.bundle_id == bundle_id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(pubs) == 1

        _run_sync(_race())
    finally:
        _cleanup_artifacts(source_ids=created_sources, bundle_ids=created_bundles)
        _cleanup_user(admin)


# ----------------------------------------------------------------------
# Test 14: Authorization guards on all Batch 4B endpoints
# ----------------------------------------------------------------------


def test_authorization_guards_on_publishing_endpoints():
    non_admin = _make_user("CITIZEN")
    dummy = str(uuid.uuid4())
    try:
        with TestClient(app) as client:
            endpoints = [
                ("POST", f"/api/v1/admin/scheme-review-bundles/{dummy}/publish-preview", {}),
                ("POST", f"/api/v1/admin/scheme-review-bundles/{dummy}/publish", {"change_summary": "test"}),
                ("POST", f"/api/v1/admin/scheme-review-bundles/{dummy}/publish-components", {"change_summary": "test"}),
                ("GET", f"/api/v1/admin/scheme-review-bundles/{dummy}/publications", None),
                ("GET", f"/api/v1/admin/schemes/{dummy}/publications", None),
                ("GET", f"/api/v1/admin/schemes/{dummy}/publications/{dummy}", None),
                ("POST", f"/api/v1/admin/schemes/{dummy}/publications/{dummy}/rollback", {"reason": "test"}),
            ]
            for method, path, payload in endpoints:
                r = client.get(path) if method == "GET" else client.post(path, json=payload)
                assert r.status_code == 401, (method, path, r.status_code)

            headers = {"Authorization": f"Bearer {non_admin['token']}"}
            for method, path, payload in endpoints:
                r = (
                    client.get(path, headers=headers)
                    if method == "GET"
                    else client.post(path, headers=headers, json=payload)
                )
                assert r.status_code == 403, (method, path, r.status_code)
    finally:
        _cleanup_user(non_admin)


def test_doc_update_retirement_identifier_conflict_and_bundle_publications():
    admin = _make_user("ADMIN")
    created_sources: list[uuid.UUID] = []
    created_bundles: list[uuid.UUID] = []
    created_schemes: list[uuid.UUID] = []

    async def _setup():
        async with _TestSession() as s:
            admin_obj = await s.get(UserAccount, admin["user_id"])
            src = SchemeSource(
                source_name=f"B4B Selective Source {uuid.uuid4().hex[:6]}",
                source_type="GOVERNMENT_PORTAL",
                base_url="https://example.gov.in",
                status="ACTIVE",
            )
            scheme = SchemeMaster(
                scheme_name=f"Existing Selective Scheme {uuid.uuid4().hex[:6]}",
                official_scheme_identifier="ESS-100",
                status="ACTIVE",
                group_combining_operator="AND",
            )
            s.add_all([src, scheme])
            await s.flush()
            created_sources.append(src.source_id)
            created_schemes.append(scheme.scheme_id)

            # Seed existing doc requirements (AADHAAR MANDATORY, VOTER_ID MANDATORY)
            s.add(
                SchemeDocumentMaster(
                    scheme_id=scheme.scheme_id,
                    document_type="AADHAAR",
                    mandatory_flag=True,
                    description="Existing Aadhaar requirement",
                )
            )
            s.add(
                SchemeDocumentMaster(
                    scheme_id=scheme.scheme_id,
                    document_type="VOTER_ID",
                    mandatory_flag=True,
                    description="Existing Voter ID requirement",
                )
            )
            await s.flush()

            b, m, docs, r = await _create_linked_bundle(
                s,
                source_id=src.source_id,
                admin_user=admin_obj,
                scheme_name=scheme.scheme_name,
                official_id="ESS-100",
                scheme_id=scheme.scheme_id,
                normalized_text=(
                    "=== Page 1 ===\n"
                    f"Scheme Name: {scheme.scheme_name}\n"
                    "Minimum age 18 years.\n"
                    "Required Documents:\n"
                    "- Aadhaar Card (Optional)\n"
                    "- Bank Passbook (Mandatory)\n"
                ),
                approve_all=True,
            )
            created_bundles.append(b.bundle_id)
            await s.commit()
            return scheme.scheme_id, b.bundle_id, m.candidate_id, [d.doc_candidate_id for d in docs]

    scheme_id, bundle_id, meta_id, doc_ids = _run_sync(_setup())

    try:
        headers = {"Authorization": f"Bearer {admin['token']}"}
        with TestClient(app) as client:
            # Explicit UPDATE_EXISTING + retire_document_types=["VOTER_ID"]
            upd = client.post(
                f"/api/v1/admin/scheme-review-bundles/{bundle_id}/publish-components",
                headers=headers,
                json={
                    "change_summary": "Update AADHAAR optional, add BANK_PASSBOOK, retire VOTER_ID",
                    "publish_metadata": False,
                    "publish_documents": True,
                    "publish_rules": False,
                    "document_candidate_ids": [str(x) for x in doc_ids],
                    "document_merge_mode": "UPDATE_EXISTING",
                    "retire_document_types": ["VOTER_ID"],
                },
            )
            assert upd.status_code == 200, upd.text
            snaps = {d["document_type"]: d for d in upd.json()["documents_snapshot_json"]}
            assert set(snaps.keys()) == {"AADHAAR", "BANK_PASSBOOK"}
            assert snaps["AADHAAR"]["mandatory_flag"] is False
            assert snaps["BANK_PASSBOOK"]["mandatory_flag"] is True

            # Bundle publication history endpoint returns full record
            b_hist = client.get(
                f"/api/v1/admin/scheme-review-bundles/{bundle_id}/publications",
                headers=headers,
            )
            assert b_hist.status_code == 200
            assert b_hist.json()["total"] == 1

            # Conflicting official_scheme_identifier against SchemeMaster blocks metadata publish (409)
            async def _corrupt_meta_ident():
                async with _TestSession() as s:
                    mc = await s.get(SchemeMetadataCandidate, meta_id)
                    mc.official_scheme_identifier = "CONFLICTING-ID-999"
                    await s.commit()

            _run_sync(_corrupt_meta_ident())
            conf_pub = client.post(
                f"/api/v1/admin/scheme-review-bundles/{bundle_id}/publish",
                headers=headers,
                json={
                    "change_summary": "Should fail on conflicting official identifier",
                    "publish_metadata": True,
                    "publish_documents": False,
                    "publish_rules": False,
                },
            )
            assert conf_pub.status_code == 409
    finally:
        _cleanup_artifacts(
            source_ids=created_sources,
            scheme_ids=created_schemes,
            bundle_ids=created_bundles,
        )
        _cleanup_user(admin)

