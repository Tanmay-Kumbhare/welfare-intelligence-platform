"""
Batch 4A Tests: Scheme Candidate Linking and Unified Review Foundation.

Tests linking of metadata, required-document, and eligibility AST candidates into
unified logical scheme review bundles against isolated PG16 and Redis DB 15.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.main import app
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.scheme import SchemeMaster
from app.models.scheme_candidate_bundle import SchemeCandidateBundle
from app.models.scheme_metadata_candidate import (
    SchemeDocumentCandidate,
    SchemeMetadataCandidate,
)
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_source import (
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
)
from app.repositories.auth_repository import AuthRepository
from app.services.eligibility_ast_extraction_service import EligibilityAstExtractionService
from app.services.scheme_metadata_extraction_service import (
    SchemeMetadataExtractionService,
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
    email = f"b4a_{'admin' if role == 'ADMIN' else 'user'}_{marker}@example.com"

    async def _create():
        async with _TestSession() as s:
            user = UserAccount(
                email=email,
                password_hash="super_secret_hash_value_should_never_leak",
                full_name=f"B4A {role or 'NONE'} {marker}",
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
        s_ids = source_ids or []
        sc_ids = scheme_ids or []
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
                found_b_ids = list(
                    (
                        await s.execute(
                            select(SchemeMetadataCandidate.bundle_id).where(
                                SchemeMetadataCandidate.source_document_id.in_(doc_ids),
                                SchemeMetadataCandidate.bundle_id.is_not(None),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                found_b_ids.extend(
                    list(
                        (
                            await s.execute(
                                select(SchemeRuleCandidate.bundle_id).where(
                                    SchemeRuleCandidate.source_document_id.in_(doc_ids),
                                    SchemeRuleCandidate.bundle_id.is_not(None),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                )
                b_ids.extend(found_b_ids)

                entity_ids = [*doc_ids, *r_ids, *m_ids, *d_ids, *b_ids]
                if entity_ids:
                    await s.execute(
                        delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(entity_ids))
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
                unique_b = list(set(b_ids))
                await s.execute(
                    delete(AdminAuditLog).where(AdminAuditLog.entity_id.in_(unique_b))
                )
                await s.execute(
                    delete(SchemeCandidateBundle).where(
                        SchemeCandidateBundle.bundle_id.in_(unique_b)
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


async def _seed_doc_with_candidates(
    session,
    *,
    source_id: uuid.UUID,
    doc_name: str,
    scheme_name: str,
    official_id: str | None,
    normalized_text: str,
    extracted_text: str = "=== Page 1 ===\nमराठी मूळ मजकूर.",
    scheme_id: uuid.UUID | None = None,
    admin_user: UserAccount | None = None,
) -> tuple[SchemeSourceDocument, SchemeMetadataCandidate, list[SchemeDocumentCandidate], SchemeRuleCandidate]:
    doc = SchemeSourceDocument(
        source_id=source_id,
        scheme_id=scheme_id,
        document_name=doc_name,
        document_url=f"https://example.gov.in/{uuid.uuid4().hex[:8]}.pdf",
        document_type="GUIDELINE",
        language="mr",
        detected_language="mr",
        version=1,
        content_hash=hashlib.sha256(normalized_text.encode("utf-8")).hexdigest(),
        content_type="application/pdf",
        ingestion_mode="MANUAL_PDF_UPLOAD",
        storage_path="/internal/secret/storage/path/should_never_expose.pdf",
        processing_status="PROCESSED",
        translation_status="PROCESSED",
    )
    session.add(doc)
    await session.flush()

    ext = SchemeSourceContent(
        source_document_id=doc.source_document_id,
        content_type="EXTRACTED_TEXT",
        raw_content=extracted_text,
        language="mr",
        ocr_engine="pdfplumber",
        confidence=0.96,
        processing_status="PROCESSED",
    )
    session.add(ext)
    await session.flush()

    norm = SchemeSourceContent(
        source_document_id=doc.source_document_id,
        content_type="NORMALIZED",
        raw_content=normalized_text,
        language="en",
        source_content_id=ext.content_id,
        source_text_hash=hashlib.sha256(extracted_text.encode("utf-8")).hexdigest(),
        translation_provider="sarvam",
        processing_status="PROCESSED",
    )
    session.add(norm)
    await session.flush()

    meta_svc = SchemeMetadataExtractionService(session)
    meta_cand, _ = await meta_svc.extract_metadata_from_snapshot(
        doc.source_document_id,
        scheme_id=scheme_id,
        force_strategy="deterministic",
        admin_user=admin_user,
    )
    if official_id and not meta_cand.official_scheme_identifier:
        meta_cand.official_scheme_identifier = official_id
    if scheme_name and meta_cand.scheme_name != scheme_name:
        meta_cand.scheme_name = scheme_name
    await session.flush()

    ast_svc = EligibilityAstExtractionService(session)
    rule_cand, _ = await ast_svc.extract_ast_from_snapshot(
        doc.source_document_id,
        scheme_id=scheme_id,
        metadata_candidate_id=meta_cand.candidate_id,
        force_strategy="deterministic",
        admin_user=admin_user,
    )
    await session.flush()
    return doc, meta_cand, list(meta_cand.documents), rule_cand


# ----------------------------------------------------------------------
# 1. Link all three candidate types, idempotent linking & unified output
# ----------------------------------------------------------------------


def test_link_all_three_candidate_types_idempotent_and_unified_review_output():
    admin = _make_user("ADMIN")
    created_sources: list[uuid.UUID] = []
    created_bundles: list[uuid.UUID] = []

    async def _setup():
        async with _TestSession() as s:
            admin_obj = await s.get(UserAccount, admin["user_id"])
            src = SchemeSource(
                source_name=f"B4A Primary Source {uuid.uuid4().hex[:6]}",
                source_type="GOVERNMENT_PORTAL",
                base_url="https://mahadbt.maharashtra.gov.in",
                status="ACTIVE",
            )
            s.add(src)
            await s.flush()
            created_sources.append(src.source_id)

            norm_text = (
                "=== Page 1 ===\n"
                "Scheme Name: VidyaSetu Krishi Sahayata Yojana\n"
                "Department: Department of Agriculture\n"
                "Benefits: Financial grant of Rs. 12,000 per year.\n"
                "Application Mode: Online via https://agri.maharashtra.gov.in/apply\n"
                "## Eligibility\n"
                "Minimum age 18 years.\n"
                "=== Page 2 ===\n"
                "Annual family income must not exceed Rs. 2.5 lakh.\n"
                "Required Documents:\n"
                "- Aadhaar Card (Mandatory)\n"
                "- Income Certificate (Mandatory)\n"
            )
            doc, meta, docs, rule = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="vidyasetu-krishi-guidelines.pdf",
                scheme_name="VidyaSetu Krishi Sahayata Yojana",
                official_id="VKSY-2026-01",
                normalized_text=norm_text,
                admin_user=admin_obj,
            )
            await s.commit()
            return (
                doc.source_document_id,
                meta.candidate_id,
                [d.doc_candidate_id for d in docs],
                rule.candidate_id,
            )

    doc_id, meta_id, doc_cand_ids, rule_id = _run_sync(_setup())
    assert len(doc_cand_ids) >= 2

    try:
        headers = {"Authorization": f"Bearer {admin['token']}"}
        with TestClient(app) as client:
            # Link all 3 candidate types into a new logical scheme bundle (no SchemeMaster row!)
            resp = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "canonical_scheme_name": "VidyaSetu Krishi Sahayata Yojana",
                    "official_scheme_identifier": "VKSY-2026-01",
                    "metadata_candidate_ids": [str(meta_id)],
                    "document_candidate_ids": [str(x) for x in doc_cand_ids],
                    "eligibility_candidate_ids": [str(rule_id)],
                    "link_notes": "Initial unified linking from guideline PDF",
                },
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["reused"] is False
            assert data["newly_linked"] == {
                "metadata": 1,
                "document": len(doc_cand_ids),
                "eligibility": 1,
            }
            bundle = data["bundle"]
            bundle_id = bundle["bundle_id"]
            created_bundles.append(uuid.UUID(bundle_id))

            assert bundle["scheme_id"] is None  # Never creates SchemeMaster automatically
            assert bundle["canonical_scheme_name"] == "VidyaSetu Krishi Sahayata Yojana"
            assert bundle["official_scheme_identifier"] == "VKSY-2026-01"
            assert bundle["metadata_count"] == 1
            assert bundle["document_count"] == len(doc_cand_ids)
            assert bundle["eligibility_count"] == 1
            assert bundle["source_document_count"] == 1
            assert bundle["is_ready_to_publish"] is False
            assert bundle["unified_review_status"] == "AWAITING_REVIEW"

            # Provenance & page evidence intact
            assert len(bundle["source_documents"]) == 1
            src_doc = bundle["source_documents"][0]
            assert src_doc["source_document_id"] == str(doc_id)
            assert "storage_path" not in src_doc  # Internal filesystem path never exposed
            assert {c["content_type"] for c in src_doc["contents"]} == {
                "EXTRACTED_TEXT",
                "NORMALIZED",
            }
            elig = bundle["eligibility_candidates"][0]
            assert elig["validation_status"] in ("VALID", "NEEDS_REVIEW")
            assert len(elig["condition_provenance_json"]) >= 2
            pages = {
                v["source_page"] for v in elig["condition_provenance_json"].values()
            }
            assert 1 in pages and 2 in pages

            # Audit trail captured extraction + linking
            actions = {a["action"] for a in bundle["audit_history"]}
            assert "SCHEME_CANDIDATES_LINKED" in actions
            assert "METADATA_EXTRACTION_COMPLETED" in actions
            assert "AST_ELIGIBILITY_EXTRACTED" in actions

            # Idempotent repeat link call
            resp2 = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "canonical_scheme_name": "VidyaSetu Krishi Sahayata Yojana",
                    "official_scheme_identifier": "VKSY-2026-01",
                    "metadata_candidate_ids": [str(meta_id)],
                    "document_candidate_ids": [str(x) for x in doc_cand_ids],
                    "eligibility_candidate_ids": [str(rule_id)],
                },
            )
            assert resp2.status_code == 200, resp2.text
            d2 = resp2.json()
            assert d2["reused"] is True
            assert d2["newly_linked"] == {"metadata": 0, "document": 0, "eligibility": 0}
            assert d2["bundle"]["bundle_id"] == bundle_id

            # Confirm zero SchemeMaster rows were created
            async def _check_schemes():
                async with _TestSession() as s:
                    row = (
                        await s.execute(
                            select(SchemeMaster).where(
                                SchemeMaster.scheme_name
                                == "VidyaSetu Krishi Sahayata Yojana"
                            )
                        )
                    ).scalar_one_or_none()
                    assert row is None

            _run_sync(_check_schemes())
    finally:
        _cleanup_artifacts(source_ids=created_sources, bundle_ids=created_bundles)
        _cleanup_user(admin)


# ----------------------------------------------------------------------
# 2. Multiple source documents for same scheme, duplicates & conflicts
# ----------------------------------------------------------------------


def test_multiple_source_documents_same_scheme_duplicate_and_conflict_detection():
    admin = _make_user("ADMIN")
    created_sources: list[uuid.UUID] = []
    created_bundles: list[uuid.UUID] = []

    async def _setup():
        async with _TestSession() as s:
            src = SchemeSource(
                source_name=f"B4A MultiDoc Source {uuid.uuid4().hex[:6]}",
                source_type="GOVERNMENT_WEBSITE",
                base_url="https://gr.maharashtra.gov.in",
                status="ACTIVE",
            )
            s.add(src)
            await s.flush()
            created_sources.append(src.source_id)

            doc1_text = (
                "=== Page 1 ===\n"
                "Scheme Name: VidyaSetu Girls Education Mission\n"
                "Department: Higher Education Department\n"
                "Last Date: 2026-06-30\n"
                "Minimum age 18 years.\n"
                "Annual family income must not exceed Rs. 2.5 lakh.\n"
                "Required Documents:\n"
                "- Aadhaar Card (Mandatory)\n"
            )
            doc2_text = (
                "=== Page 1 ===\n"
                "Scheme Name: VidyaSetu Girls Education Mission - Addendum\n"
                "Department: Higher Education Department\n"
                "Last Date: 2026-09-30\n"
                "Minimum age 18 years.\n"
                "Annual family income must not exceed Rs. 2.5 lakh.\n"
                "Required Documents:\n"
                "- Aadhaar Card (Optional)\n"
            )
            d1, m1, dc1, r1 = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="girls-mission-guidelines.pdf",
                scheme_name="VidyaSetu Girls Education Mission",
                official_id="VGEM-2026",
                normalized_text=doc1_text,
            )
            d2, m2, dc2, r2 = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="girls-mission-addendum.pdf",
                scheme_name="VidyaSetu Girls Education Mission - Addendum",
                official_id="VGEM-2026",
                normalized_text=doc2_text,
            )
            await s.commit()
            return (
                d1.source_document_id,
                m1.candidate_id,
                [x.doc_candidate_id for x in dc1],
                r1.candidate_id,
                d2.source_document_id,
                m2.candidate_id,
                [x.doc_candidate_id for x in dc2],
                r2.candidate_id,
            )

    (
        d1_id,
        m1_id,
        dc1_ids,
        r1_id,
        d2_id,
        m2_id,
        dc2_ids,
        r2_id,
    ) = _run_sync(_setup())

    try:
        headers = {"Authorization": f"Bearer {admin['token']}"}
        with TestClient(app) as client:
            r_first = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "metadata_candidate_ids": [str(m1_id)],
                    "document_candidate_ids": [str(x) for x in dc1_ids],
                    "eligibility_candidate_ids": [str(r1_id)],
                },
            )
            assert r_first.status_code == 200, r_first.text
            bundle_id = r_first.json()["bundle"]["bundle_id"]
            created_bundles.append(uuid.UUID(bundle_id))

            # Link second document's candidates (resolved via official_scheme_identifier="VGEM-2026")
            r_second = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "metadata_candidate_ids": [str(m2_id)],
                    "document_candidate_ids": [str(x) for x in dc2_ids],
                    "eligibility_candidate_ids": [str(r2_id)],
                },
            )
            assert r_second.status_code == 200, r_second.text
            b = r_second.json()["bundle"]
            assert b["bundle_id"] == bundle_id
            assert b["source_document_count"] == 2
            assert {x["source_document_id"] for x in b["source_documents"]} == {
                str(d1_id),
                str(d2_id),
            }
            assert b["metadata_count"] == 2
            assert b["eligibility_count"] == 2

            dup_codes = {w["code"] for w in b["duplicate_warnings"]}
            conf_codes = {w["code"] for w in b["conflict_warnings"]}
            assert "DUPLICATE_DOCUMENT_CANDIDATE" in dup_codes
            assert "DUPLICATE_ELIGIBILITY_CANDIDATE" in dup_codes
            assert "CONFLICTING_DOCUMENT_REQUIREMENT" in conf_codes
            assert "CROSS_DOCUMENT_METADATA_CONFLICT" in conf_codes
            assert b["unified_review_status"] == "REQUIRES_HUMAN_REVIEW"
            assert b["overall_validation_status"] == "NEEDS_REVIEW"
            assert b["is_ready_to_publish"] is False
    finally:
        _cleanup_artifacts(source_ids=created_sources, bundle_ids=created_bundles)
        _cleanup_user(admin)


# ----------------------------------------------------------------------
# 3. Conflicting scheme identities, cross-scheme prevention & safe unlink
# ----------------------------------------------------------------------


def test_conflicting_identities_cross_scheme_prevention_and_unlink():
    admin = _make_user("ADMIN")
    created_sources: list[uuid.UUID] = []
    created_schemes: list[uuid.UUID] = []
    created_bundles: list[uuid.UUID] = []

    async def _setup():
        async with _TestSession() as s:
            src = SchemeSource(
                source_name=f"B4A Isolation Source {uuid.uuid4().hex[:6]}",
                source_type="GOVERNMENT_PORTAL",
                base_url="https://example.gov.in",
                status="ACTIVE",
            )
            s.add(src)
            scheme_a = SchemeMaster(
                scheme_name="Farmers Senior Pension Yojana",
                status="ACTIVE",
                group_combining_operator="AND",
            )
            scheme_b = SchemeMaster(
                scheme_name="Urban Youth Coding Fellowship",
                status="ACTIVE",
                group_combining_operator="AND",
            )
            s.add_all([scheme_a, scheme_b])
            await s.flush()
            created_sources.append(src.source_id)
            created_schemes.extend([scheme_a.scheme_id, scheme_b.scheme_id])

            _, m_a, _, r_a = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="farmers-pension.pdf",
                scheme_name="Farmers Senior Pension Yojana",
                official_id="FSPY-01",
                scheme_id=scheme_a.scheme_id,
                normalized_text="=== Page 1 ===\nMinimum age 60 years.\nAnnual family income must not exceed Rs. 1.5 lakh.",
            )
            _, m_b, _, r_b = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="urban-fellowship.pdf",
                scheme_name="Urban Youth Coding Fellowship",
                official_id="UYCF-99",
                scheme_id=None,
                normalized_text="=== Page 1 ===\nMinimum age 21 years.\nAnnual family income must not exceed Rs. 4 lakh.",
            )
            _, m_c, _, _ = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="farmers-mismatch.pdf",
                scheme_name="Farmers Senior Pension Yojana",
                official_id="DIFF-ID-77",
                scheme_id=None,
                normalized_text="=== Page 1 ===\nMinimum age 60 years.",
            )
            await s.commit()
            return (
                scheme_a.scheme_id,
                scheme_b.scheme_id,
                m_a.candidate_id,
                r_a.candidate_id,
                m_b.candidate_id,
                r_b.candidate_id,
                m_c.candidate_id,
            )

    sa_id, sb_id, ma_id, ra_id, mb_id, rb_id, mc_id = _run_sync(_setup())

    try:
        headers = {"Authorization": f"Bearer {admin['token']}"}
        with TestClient(app) as client:
            ok_resp = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "scheme_id": str(sa_id),
                    "metadata_candidate_ids": [str(ma_id)],
                    "eligibility_candidate_ids": [str(ra_id)],
                },
            )
            assert ok_resp.status_code == 200, ok_resp.text
            bundle_id = ok_resp.json()["bundle"]["bundle_id"]
            created_bundles.append(uuid.UUID(bundle_id))

            # 1. Cross-scheme scheme_id blocked (409)
            bad_scheme = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "bundle_id": bundle_id,
                    "scheme_id": str(sb_id),
                    "metadata_candidate_ids": [str(mb_id)],
                },
            )
            assert bad_scheme.status_code == 409

            # 2. Incompatible scheme name & identifier blocked (409)
            bad_name = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "bundle_id": bundle_id,
                    "metadata_candidate_ids": [str(mb_id)],
                },
            )
            assert bad_name.status_code == 409

            # 3. Linking eligibility candidate from doc belonging to another scheme blocked (409)
            bad_rule = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "bundle_id": bundle_id,
                    "eligibility_candidate_ids": [str(rb_id)],
                },
            )
            assert bad_rule.status_code == 409

            # 4. Conflicting official identifier even on matching scheme name blocked (409)
            bad_ident = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "bundle_id": bundle_id,
                    "metadata_candidate_ids": [str(mc_id)],
                },
            )
            assert bad_ident.status_code == 409

            # 5. Re-linking already linked candidate to a NEW distinct bundle blocked (409)
            other_bundle = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "canonical_scheme_name": "Farmers Senior Pension Yojana Archive",
                    "metadata_candidate_ids": [str(ma_id)],
                },
            )
            assert other_bundle.status_code == 409

            # 6. Safe unlink preserves candidate row & records audit log
            unlink_resp = client.post(
                f"/api/v1/admin/scheme-review-bundles/{bundle_id}/unlink",
                headers=headers,
                json={
                    "eligibility_candidate_ids": [str(ra_id)],
                    "reason": "Detach superseded rule candidate",
                },
            )
            assert unlink_resp.status_code == 200, unlink_resp.text
            uj = unlink_resp.json()
            assert uj["eligibility_count"] == 0
            assert "SCHEME_CANDIDATES_UNLINKED" in {a["action"] for a in uj["audit_history"]}
            # Eligibility candidate still exists cleanly in DB
            elig_get = client.get(
                f"/api/v1/admin/eligibility-candidates/{ra_id}",
                headers=headers,
            )
            assert elig_get.status_code == 200
    finally:
        _cleanup_artifacts(
            source_ids=created_sources,
            scheme_ids=created_schemes,
            bundle_ids=created_bundles,
        )
        _cleanup_user(admin)


# ----------------------------------------------------------------------
# 4. Review state consistency, INVALID blockers, non-cascading approval & AST history
# ----------------------------------------------------------------------


def test_review_states_invalid_blocks_non_cascading_approval_and_ast_history():
    admin = _make_user("ADMIN")
    created_sources: list[uuid.UUID] = []
    created_bundles: list[uuid.UUID] = []

    async def _setup():
        async with _TestSession() as s:
            src = SchemeSource(
                source_name=f"B4A ReviewState Source {uuid.uuid4().hex[:6]}",
                source_type="GOVERNMENT_PDF",
                base_url="https://example.gov.in",
                status="ACTIVE",
            )
            s.add(src)
            await s.flush()
            created_sources.append(src.source_id)

            _, m1, dc1, r1 = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="clean-scheme.pdf",
                scheme_name="Clean Review Lifecycle Scheme",
                official_id="CRLS-01",
                normalized_text=(
                    "=== Page 1 ===\n"
                    "Minimum age 18 years.\n"
                    "Required Documents:\n"
                    "- Aadhaar Card (Mandatory)\n"
                ),
            )
            # Mark invalid candidate (e.g. fabricated evidence invalidated via validation)
            _, m2, dc2, r2 = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="invalid-scheme.pdf",
                scheme_name="Invalid Eligibility Blocked Scheme",
                official_id="IEBS-02",
                normalized_text="=== Page 1 ===\nMinimum age 18 years.",
            )
            # Tamper r2 to have INVALID status even if raw status was mistakenly set APPROVED
            r2.validation_status = "INVALID"
            r2.status = "APPROVED"
            r2.validation_warnings = [
                {"code": "CONFLICTING_BOUNDS", "severity": "CRITICAL", "detail": "Impossible age bounds"}
            ]
            await s.commit()
            return (
                m1.candidate_id,
                [x.doc_candidate_id for x in dc1],
                r1.candidate_id,
                m2.candidate_id,
                [x.doc_candidate_id for x in dc2],
                r2.candidate_id,
            )

    m1_id, dc1_ids, r1_id, m2_id, dc2_ids, r2_id = _run_sync(_setup())

    try:
        headers = {"Authorization": f"Bearer {admin['token']}"}
        with TestClient(app) as client:
            b1_resp = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "canonical_scheme_name": "Clean Review Lifecycle Scheme",
                    "metadata_candidate_ids": [str(m1_id)],
                    "document_candidate_ids": [str(x) for x in dc1_ids],
                    "eligibility_candidate_ids": [str(r1_id)],
                },
            )
            assert b1_resp.status_code == 200, b1_resp.text
            b1_id = b1_resp.json()["bundle"]["bundle_id"]
            created_bundles.append(uuid.UUID(b1_id))
            assert b1_resp.json()["bundle"]["unified_review_status"] == "AWAITING_REVIEW"

            b2_resp = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "canonical_scheme_name": "Invalid Eligibility Blocked Scheme",
                    "metadata_candidate_ids": [str(m2_id)],
                    "document_candidate_ids": [str(x) for x in dc2_ids],
                    "eligibility_candidate_ids": [str(r2_id)],
                },
            )
            assert b2_resp.status_code == 200, b2_resp.text
            b2_data = b2_resp.json()["bundle"]
            b2_id = b2_data["bundle_id"]
            created_bundles.append(uuid.UUID(b2_id))

            # INVALID candidate must NEVER appear approved-effective or publishable!
            assert b2_data["unified_review_status"] == "INVALID_OR_BLOCKED"
            assert b2_data["overall_validation_status"] == "INVALID"
            assert b2_data["is_ready_to_publish"] is False
            b2_elig = b2_data["eligibility_candidates"][0]
            assert b2_elig["validation_status"] == "INVALID"
            assert b2_elig["review_readiness"] == "BLOCKED_INVALID"
            assert b2_elig["effective_approved"] is False
            assert b2_elig["is_publishable"] is False

            # Cannot approve parent bundle containing INVALID candidate
            bad_approve = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b2_id}/review",
                headers=headers,
                json={"decision": "APPROVED"},
            )
            assert bad_approve.status_code == 400

            # Parent approval on clean bundle NEVER silently approves child candidates
            parent_app = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}/review",
                headers=headers,
                json={"decision": "APPROVED", "review_notes": "Parent workspace reviewed"},
            )
            assert parent_app.status_code == 200, parent_app.text
            pj = parent_app.json()
            assert pj["bundle_review_status"] == "APPROVED"
            assert pj["metadata_candidates"][0]["status"] == "EXTRACTED"
            assert pj["document_candidates"][0]["status"] == "EXTRACTED"
            assert pj["eligibility_candidates"][0]["status"] == "EXTRACTED"
            assert pj["unified_review_status"] == "REQUIRES_HUMAN_REVIEW"
            assert pj["is_ready_to_publish"] is False

            # Edit AST candidate -> check historical version preserved inside unified view
            orig_tree = pj["eligibility_candidates"][0]["rule_tree"]
            edited_tree = json.loads(json.dumps(orig_tree))
            edited_tree["children"][0]["required_value"] = "21"
            edit_resp = client.patch(
                f"/api/v1/admin/eligibility-candidates/{r1_id}/ast",
                headers=headers,
                json={"rule_tree": edited_tree, "review_notes": "Adjusted minimum age"},
            )
            assert edit_resp.status_code == 200, edit_resp.text

            # Approve all child candidates individually -> unified status reaches APPROVED
            assert (
                client.post(
                    f"/api/v1/admin/metadata-candidates/{m1_id}/review",
                    headers=headers,
                    json={"decision": "APPROVED"},
                ).status_code
                == 200
            )
            for dcid in dc1_ids:
                assert (
                    client.post(
                        f"/api/v1/admin/document-candidates/{dcid}/review",
                        headers=headers,
                        json={"decision": "APPROVED"},
                    ).status_code
                    == 200
                )
            assert (
                client.post(
                    f"/api/v1/admin/eligibility-candidates/{r1_id}/review",
                    headers=headers,
                    json={"decision": "APPROVED"},
                ).status_code
                == 200
            )

            full_b1 = client.get(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}",
                headers=headers,
            )
            assert full_b1.status_code == 200, full_b1.text
            fb1 = full_b1.json()
            assert fb1["unified_review_status"] == "APPROVED"
            assert fb1["is_ready_to_publish"] is True
            assert fb1["eligibility_candidates"][0]["candidate_version"] == 2
            assert len(fb1["eligibility_candidates"][0]["ast_history_json"]) == 1

            # List filters accurately separate APPROVED vs INVALID_OR_BLOCKED
            list_invalid = client.get(
                "/api/v1/admin/scheme-review-bundles?review_status=INVALID_OR_BLOCKED&validation_status=INVALID",
                headers=headers,
            )
            assert list_invalid.status_code == 200
            inv_ids = {x["bundle_id"] for x in list_invalid.json()["items"]}
            assert b2_id in inv_ids
            assert b1_id not in inv_ids

            list_approved = client.get(
                "/api/v1/admin/scheme-review-bundles?review_status=APPROVED&validation_status=VALID",
                headers=headers,
            )
            assert list_approved.status_code == 200
            app_ids = {x["bundle_id"] for x in list_approved.json()["items"]}
            assert b1_id in app_ids
            assert b2_id not in app_ids

            # Rejection transition sets unified status to REJECTED
            rej_resp = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b2_id}/review",
                headers=headers,
                json={"decision": "REJECTED", "review_notes": "Corrupt thresholds"},
            )
            assert rej_resp.status_code == 200
            # INVALID eligibility candidate STILL blocks bundle as INVALID_OR_BLOCKED
            assert rej_resp.json()["unified_review_status"] == "INVALID_OR_BLOCKED"

            rej_clean = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}/review",
                headers=headers,
                json={"decision": "REJECTED", "review_notes": "Withdrawn scheme"},
            )
            assert rej_clean.status_code == 200
            assert rej_clean.json()["unified_review_status"] == "REJECTED"
    finally:
        _cleanup_artifacts(source_ids=created_sources, bundle_ids=created_bundles)
        _cleanup_user(admin)


# ----------------------------------------------------------------------
# 5. Authorization & zero sensitive exposure
# ----------------------------------------------------------------------


def test_authorization_guards_on_unified_review_endpoints():
    non_admin = _make_user("CITIZEN")
    dummy_id = str(uuid.uuid4())
    try:
        with TestClient(app) as client:
            endpoints = [
                ("POST", "/api/v1/admin/scheme-review-bundles/link", {"canonical_scheme_name": "X"}),
                ("GET", "/api/v1/admin/scheme-review-bundles", None),
                ("GET", f"/api/v1/admin/scheme-review-bundles/{dummy_id}", None),
                ("POST", f"/api/v1/admin/scheme-review-bundles/{dummy_id}/unlink", {}),
                ("POST", f"/api/v1/admin/scheme-review-bundles/{dummy_id}/review", {"decision": "IN_REVIEW"}),
            ]
            # Unauthenticated -> 401
            for method, path, payload in endpoints:
                resp = (
                    client.get(path)
                    if method == "GET"
                    else client.post(path, json=payload)
                )
                assert resp.status_code == 401, (method, path, resp.status_code)

            # Authenticated non-admin -> 403
            headers = {"Authorization": f"Bearer {non_admin['token']}"}
            for method, path, payload in endpoints:
                resp = (
                    client.get(path, headers=headers)
                    if method == "GET"
                    else client.post(path, headers=headers, json=payload)
                )
                assert resp.status_code == 403, (method, path, resp.status_code)
    finally:
        _cleanup_user(non_admin)


# ----------------------------------------------------------------------
# 6. Closeout verification: relationship integrity, all 10 review-state
#    invariants, pagination/child filters & bundle deletion safety
# ----------------------------------------------------------------------


def test_closeout_review_state_invariants_and_bundle_deletion_safety():
    admin = _make_user("ADMIN")
    created_sources: list[uuid.UUID] = []
    created_bundles: list[uuid.UUID] = []

    async def _setup():
        async with _TestSession() as s:
            admin_obj = await s.get(UserAccount, admin["user_id"])
            src = SchemeSource(
                source_name=f"B4A Closeout Source {uuid.uuid4().hex[:6]}",
                source_type="GOVERNMENT_PORTAL",
                base_url="https://mahadbt.maharashtra.gov.in",
                status="ACTIVE",
            )
            s.add(src)
            await s.flush()
            created_sources.append(src.source_id)

            # Scheme 1: clean baseline + 2 conflicting AST rules (for scenario 3, 6, 9, 10)
            d1, m1, dc1, r1 = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="closeout-clean-main.pdf",
                scheme_name="VidyaSetu Scholarship Standard",
                official_id="VSSS-100",
                normalized_text=(
                    "=== Page 1 ===\n"
                    "Scheme Name: VidyaSetu Scholarship Standard\n"
                    "Minimum age 18 years.\n"
                    "Required Documents:\n"
                    "- Aadhaar Card (Mandatory)\n"
                ),
                admin_user=admin_obj,
            )
            # Second doc for same scheme with different eligibility rule threshold
            d1b, m1b, dc1b, r1b = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="closeout-clean-alt.pdf",
                scheme_name="VidyaSetu Scholarship Standard",
                official_id="VSSS-100",
                normalized_text=(
                    "=== Page 1 ===\n"
                    "Scheme Name: VidyaSetu Scholarship Standard\n"
                    "Minimum age 21 years.\n"
                ),
                admin_user=admin_obj,
            )

            # Scheme 2: NEEDS_REVIEW eligibility candidate (monthly_income registry parameter)
            d2, m2, dc2, r2 = await _seed_doc_with_candidates(
                s,
                source_id=src.source_id,
                doc_name="closeout-needs-review.pdf",
                scheme_name="VidyaSetu Monthly Stipend",
                official_id="VMS-200",
                normalized_text=(
                    "=== Page 1 ===\n"
                    "Scheme Name: VidyaSetu Monthly Stipend\n"
                    "Monthly family income <= Rs. 15,000.\n"
                ),
                admin_user=admin_obj,
            )
            # Force NEEDS_REVIEW explicitly to test scenario 5 cleanly
            r2.validation_status = "NEEDS_REVIEW"
            r2.validation_warnings = [
                {"code": "CONDITION_REVIEW_FLAG", "severity": "MEDIUM", "detail": "Registry parameter requires review"}
            ]

            await s.commit()
            return (
                m1.candidate_id,
                [x.doc_candidate_id for x in dc1],
                r1.candidate_id,
                r1b.candidate_id,
                m2.candidate_id,
                r2.candidate_id,
            )

    m1_id, dc1_ids, r1_id, r1b_id, m2_id, r2_id = _run_sync(_setup())

    try:
        headers = {"Authorization": f"Bearer {admin['token']}"}
        with TestClient(app) as client:
            # --- Scenario 5: One eligibility candidate NEEDS_REVIEW ---
            b_nr = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "canonical_scheme_name": "VidyaSetu Monthly Stipend",
                    "official_scheme_identifier": "VMS-200",
                    "metadata_candidate_ids": [str(m2_id)],
                    "eligibility_candidate_ids": [str(r2_id)],
                },
            )
            assert b_nr.status_code == 200, b_nr.text
            b_nr_data = b_nr.json()["bundle"]
            b_nr_id = b_nr_data["bundle_id"]
            created_bundles.append(uuid.UUID(b_nr_id))
            assert b_nr_data["unified_review_status"] == "REQUIRES_HUMAN_REVIEW"
            assert b_nr_data["overall_validation_status"] == "NEEDS_REVIEW"
            assert b_nr_data["is_ready_to_publish"] is False
            assert b_nr_data["eligibility_candidates"][0]["is_publishable"] is False

            # Even if children are individually marked APPROVED, unresolved NEEDS_REVIEW stays unpublishable!
            assert (
                client.post(
                    f"/api/v1/admin/metadata-candidates/{m2_id}/review",
                    headers=headers,
                    json={"decision": "APPROVED"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/api/v1/admin/eligibility-candidates/{r2_id}/review",
                    headers=headers,
                    json={"decision": "APPROVED"},
                ).status_code
                == 200
            )
            b_nr_after = client.get(
                f"/api/v1/admin/scheme-review-bundles/{b_nr_id}",
                headers=headers,
            ).json()
            assert b_nr_after["unified_review_status"] == "REQUIRES_HUMAN_REVIEW"
            assert b_nr_after["is_ready_to_publish"] is False
            assert b_nr_after["eligibility_candidates"][0]["is_publishable"] is False

            # --- Scenario 3 & Scenario 6: Multiple conflicting eligibility + one child rejected ---
            b1_resp = client.post(
                "/api/v1/admin/scheme-review-bundles/link",
                headers=headers,
                json={
                    "canonical_scheme_name": "VidyaSetu Scholarship Standard",
                    "official_scheme_identifier": "VSSS-100",
                    "metadata_candidate_ids": [str(m1_id)],
                    "document_candidate_ids": [str(x) for x in dc1_ids],
                    "eligibility_candidate_ids": [str(r1_id), str(r1b_id)],
                },
            )
            assert b1_resp.status_code == 200, b1_resp.text
            b1_data = b1_resp.json()["bundle"]
            b1_id = b1_data["bundle_id"]
            created_bundles.append(uuid.UUID(b1_id))
            assert b1_data["unified_review_status"] == "REQUIRES_HUMAN_REVIEW"
            assert any(
                w["code"] == "MULTIPLE_ELIGIBILITY_CANDIDATES"
                for w in b1_data["conflict_warnings"]
            )

            # Reject r1b (Scenario 3 when other children remain unapproved -> still REQUIRES_HUMAN_REVIEW)
            assert (
                client.post(
                    f"/api/v1/admin/eligibility-candidates/{r1b_id}/review",
                    headers=headers,
                    json={"decision": "REJECTED", "review_notes": "Superseded rule variant"},
                ).status_code
                == 200
            )
            after_one_rej = client.get(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}",
                headers=headers,
            ).json()
            assert after_one_rej["unified_review_status"] == "REQUIRES_HUMAN_REVIEW"
            assert after_one_rej["is_ready_to_publish"] is False
            rej_item = [x for x in after_one_rej["eligibility_candidates"] if x["candidate_id"] == str(r1b_id)][0]
            assert rej_item["status"] == "REJECTED"
            assert rej_item["effective_approved"] is False

            # Approve all remaining active children -> Scenario 2 (APPROVED)
            assert (
                client.post(
                    f"/api/v1/admin/metadata-candidates/{m1_id}/review",
                    headers=headers,
                    json={"decision": "APPROVED"},
                ).status_code
                == 200
            )
            for dcid in dc1_ids:
                assert (
                    client.post(
                        f"/api/v1/admin/document-candidates/{dcid}/review",
                        headers=headers,
                        json={"decision": "APPROVED"},
                    ).status_code
                    == 200
                )
            assert (
                client.post(
                    f"/api/v1/admin/eligibility-candidates/{r1_id}/review",
                    headers=headers,
                    json={"decision": "APPROVED"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/api/v1/admin/scheme-review-bundles/{b1_id}/review",
                    headers=headers,
                    json={"decision": "APPROVED", "review_notes": "All valid children approved"},
                ).status_code
                == 200
            )
            approved_b1 = client.get(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}",
                headers=headers,
            ).json()
            assert approved_b1["unified_review_status"] == "APPROVED"
            assert approved_b1["is_ready_to_publish"] is True

            # --- Scenario 10: Previously approved child subsequently invalidated -> blocks! ---
            async def _invalidate_r1():
                async with _TestSession() as s:
                    rc = await s.get(SchemeRuleCandidate, r1_id)
                    rc.validation_status = "INVALID"
                    await s.commit()

            _run_sync(_invalidate_r1())
            post_inv = client.get(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}",
                headers=headers,
            ).json()
            assert post_inv["unified_review_status"] == "INVALID_OR_BLOCKED"
            assert post_inv["is_ready_to_publish"] is False
            r1_view = [x for x in post_inv["eligibility_candidates"] if x["candidate_id"] == str(r1_id)][0]
            assert r1_view["effective_approved"] is False
            assert r1_view["is_publishable"] is False

            # Restore r1 valid then test previously approved child subsequently REJECTED
            async def _restore_r1_valid():
                async with _TestSession() as s:
                    rc = await s.get(SchemeRuleCandidate, r1_id)
                    rc.validation_status = "VALID"
                    await s.commit()

            _run_sync(_restore_r1_valid())
            assert (
                client.post(
                    f"/api/v1/admin/eligibility-candidates/{r1_id}/review",
                    headers=headers,
                    json={"decision": "REJECTED", "review_notes": "Revoked after re-check"},
                ).status_code
                == 200
            )
            post_rej = client.get(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}",
                headers=headers,
            ).json()
            assert post_rej["unified_review_status"] == "REQUIRES_HUMAN_REVIEW"
            assert post_rej["is_ready_to_publish"] is False

            # Restore r1 approved & parent approved, then test Scenario 9: Unlink child after parent review
            assert (
                client.post(
                    f"/api/v1/admin/eligibility-candidates/{r1_id}/review",
                    headers=headers,
                    json={"decision": "IN_REVIEW"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/api/v1/admin/eligibility-candidates/{r1_id}/review",
                    headers=headers,
                    json={"decision": "APPROVED"},
                ).status_code
                == 200
            )
            unlinked = client.post(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}/unlink",
                headers=headers,
                json={"eligibility_candidate_ids": [str(r1_id)], "reason": "Remove post-review"},
            )
            assert unlinked.status_code == 200, unlinked.text
            uj = unlinked.json()
            assert uj["bundle_review_status"] == "CHANGES_REQUESTED"
            assert uj["unified_review_status"] == "REQUIRES_HUMAN_REVIEW"
            assert uj["is_ready_to_publish"] is False

            # Re-link r1 back for Scenario 7 & pagination/filter/security checks
            assert (
                client.post(
                    "/api/v1/admin/scheme-review-bundles/link",
                    headers=headers,
                    json={"bundle_id": b1_id, "eligibility_candidate_ids": [str(r1_id)]},
                ).status_code
                == 200
            )

            # --- Scenario 7: Critical scheme identity conflict detected on linked metadata ---
            async def _corrupt_identity():
                async with _TestSession() as s:
                    mc = await s.get(SchemeMetadataCandidate, m1_id)
                    mc.official_scheme_identifier = "CONFLICT-ID-999"
                    await s.commit()

            _run_sync(_corrupt_identity())
            crit_view = client.get(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}",
                headers=headers,
            ).json()
            assert crit_view["unified_review_status"] == "INVALID_OR_BLOCKED"
            assert crit_view["overall_validation_status"] == "INVALID"
            assert crit_view["is_ready_to_publish"] is False
            assert any(
                w["code"] == "CONFLICTING_SCHEME_IDENTITY"
                for w in crit_view["conflict_warnings"]
            )
            # Approving critically conflicted bundle blocked (400)
            assert (
                client.post(
                    f"/api/v1/admin/scheme-review-bundles/{b1_id}/review",
                    headers=headers,
                    json={"decision": "APPROVED"},
                ).status_code
                == 400
            )

            # --- Pagination, child filters & zero sensitive leak check ---
            paged = client.get(
                "/api/v1/admin/scheme-review-bundles?page=1&page_size=1",
                headers=headers,
            )
            assert paged.status_code == 200
            pj = paged.json()
            assert pj["page"] == 1
            assert pj["page_size"] == 1
            assert pj["total"] >= 2
            assert pj["total_pages"] >= 2
            assert len(pj["items"]) == 1

            child_filtered = client.get(
                f"/api/v1/admin/scheme-review-bundles/{b1_id}?review_status=REJECTED",
                headers=headers,
            )
            assert child_filtered.status_code == 200
            cfj = child_filtered.json()
            assert len(cfj["eligibility_candidates"]) == 1
            assert cfj["eligibility_candidates"][0]["candidate_id"] == str(r1b_id)

            raw_dump = json.dumps(crit_view)
            assert "super_secret_hash_value" not in raw_dump
            assert "should_never_expose.pdf" not in raw_dump
            assert "storage_path" not in raw_dump

        # --- Section 1: Deleting bundle does NOT delete candidate records or AST history ---
        async def _verify_bundle_delete_preserves_candidates():
            async with _TestSession() as s:
                b_obj = await s.get(SchemeCandidateBundle, uuid.UUID(b1_id))
                assert b_obj is not None
                await s.delete(b_obj)
                await s.commit()

                m_row = await s.get(SchemeMetadataCandidate, m1_id)
                r_row = await s.get(SchemeRuleCandidate, r1_id)
                assert m_row is not None and m_row.bundle_id is None
                assert r_row is not None and r_row.bundle_id is None
                assert isinstance(r_row.ast_history_json, list)

        _run_sync(_verify_bundle_delete_preserves_candidates())
    finally:
        _cleanup_artifacts(source_ids=created_sources, bundle_ids=created_bundles)
        _cleanup_user(admin)

