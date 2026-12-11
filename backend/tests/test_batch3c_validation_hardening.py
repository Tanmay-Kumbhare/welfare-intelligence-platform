"""
Batch 3C Tests: Evidence, Confidence and Validation Hardening.

Tests all 12 Batch 3C hardening requirements against isolated PostgreSQL 16
and Redis DB 15 using deterministic fixtures and mocked LLM providers.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings, get_settings
from app.main import app
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.scheme import SchemeMaster
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_rule_version import SchemeRuleVersion
from app.models.scheme_source import (
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
)
from app.repositories.auth_repository import AuthRepository
from app.schemas.rule_candidate import LLMEligibilityASTBundle
from app.services import eligibility_ast_extraction_service as eaes
from app.services.eligibility_ast_extraction_service import (
    AST_EXTRACTION_VERSION,
    VALIDATION_VERSION,
    DeterministicEligibilityASTExtractor,
    EligibilityAstExtractionError,
    EligibilityAstExtractionService,
    validate_and_ground_ast,
)
from app.services.rule_extraction_service import ExtractionError, RuleExtractionService
from app.services.rule_publishing_service import RulePublishingError, RulePublishingService

_test_db_url = (
    os.environ.get("TEST_DATABASE_URL")
    or get_settings().TEST_DATABASE_URL
    or get_settings().DATABASE_URL
)
_test_engine = create_async_engine(_test_db_url, poolclass=NullPool)
_TestSession = async_sessionmaker(_test_engine, expire_on_commit=False)


def _run_sync(coro):
    return asyncio.run(coro)


def _make_admin() -> dict:
    marker = uuid.uuid4().hex[:8]
    email = f"b3c_admin_{marker}@example.com"

    async def _create():
        async with _TestSession() as s:
            user = UserAccount(
                email=email,
                password_hash="not_a_real_hash",
                full_name=f"B3C Admin {marker}",
                provider="LOCAL",
            )
            s.add(user)
            await s.flush()
            s.add(UserRole(user_id=user.user_id, role="ADMIN"))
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
            await s.execute(
                delete(UserRole).where(UserRole.user_id == info["user_id"])
            )
            await s.execute(
                delete(UserAccount).where(UserAccount.user_id == info["user_id"])
            )
            await s.commit()

    _run_sync(_drop())


async def _drop_artifacts_async(
    *,
    source_ids: list[uuid.UUID] | None = None,
    scheme_ids: list[uuid.UUID] | None = None,
) -> None:
    source_ids = source_ids or []
    scheme_ids = scheme_ids or []
    async with _TestSession() as s:
        doc_ids: list[uuid.UUID] = []
        if source_ids:
            doc_ids = list(
                (
                    await s.execute(
                        select(SchemeSourceDocument.source_document_id).where(
                            SchemeSourceDocument.source_id.in_(source_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
        if doc_ids:
            cand_ids = list(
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
            if cand_ids:
                await s.execute(
                    delete(AdminAuditLog).where(
                        AdminAuditLog.entity_type == "RULE_CANDIDATE",
                        AdminAuditLog.entity_id.in_(cand_ids),
                    )
                )
            await s.execute(
                delete(AdminAuditLog).where(
                    AdminAuditLog.entity_type == "SCHEME_SOURCE_DOCUMENT",
                    AdminAuditLog.entity_id.in_(doc_ids),
                )
            )
            await s.execute(
                delete(SchemeRuleCandidate).where(
                    SchemeRuleCandidate.source_document_id.in_(doc_ids)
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
        if source_ids:
            await s.execute(
                delete(SchemeSource).where(SchemeSource.source_id.in_(source_ids))
            )
        if scheme_ids:
            await s.execute(
                delete(SchemeRuleVersion).where(
                    SchemeRuleVersion.scheme_id.in_(scheme_ids)
                )
            )
            await s.execute(
                delete(SchemeMaster).where(SchemeMaster.scheme_id.in_(scheme_ids))
            )
        await s.commit()


def _make_doc_and_contents(
    norm_text: str,
    ext_text: str | None = None,
) -> tuple[SchemeSourceDocument, SchemeSourceContent, SchemeSourceContent | None]:
    doc = SchemeSourceDocument(
        source_document_id=uuid.uuid4(),
        source_id=uuid.uuid4(),
        document_name="hardening-test.pdf",
        document_url="https://example.gov.in/hardening.pdf",
        language="mr",
    )
    ext_row = (
        SchemeSourceContent(
            content_id=uuid.uuid4(),
            source_document_id=doc.source_document_id,
            content_type="EXTRACTED_TEXT",
            raw_content=ext_text,
            language="mr",
            processing_status="PROCESSED",
        )
        if ext_text is not None
        else None
    )
    norm_row = SchemeSourceContent(
        content_id=uuid.uuid4(),
        source_document_id=doc.source_document_id,
        content_type="NORMALIZED",
        raw_content=norm_text,
        language="en",
        source_content_id=ext_row.content_id if ext_row else None,
        processing_status="PROCESSED",
    )
    return doc, norm_row, ext_row


# ----------------------------------------------------------------------
# Tests 1-4: Evidence Verification, Page Checks & Cross-Content Alignment
# ----------------------------------------------------------------------


def test_1_4_valid_evidence_page_alignment_and_non_existent_or_wrong_page_checks():
    norm_text = (
        "=== Page 1 ===\n\n"
        "Applicant age must be at least 18 years.\n"
        "Annual family income must not exceed Rs. 2.5 lakh.\n\n"
        "=== Page 2 ===\n\n"
        "Applicant must be permanent resident of Maharashtra.\n"
    )
    ext_text = (
        "=== Page 1 ===\n\n"
        "अर्जदाराचे वय किमान १८ वर्षे असावे. वार्षिक कौटुंबिक उत्पन्न रु. २.५ लाख पर्यंत असावे.\n\n"
        "=== Page 2 ===\n\n"
        "अर्जदार महाराष्ट्राचा कायमचा रहिवासी असावा.\n"
    )
    doc, norm_row, ext_row = _make_doc_and_contents(norm_text, ext_text)

    # 1 & 4: Valid evidence with exact page numbers and aligned Marathi EXTRACTED_TEXT
    valid_tree = {
        "type": "group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "parameter_name": "age",
                "operator": ">=",
                "required_value": "18",
                "unit": "years",
                "source_page": 1,
                "evidence_text": "Applicant age must be at least 18 years.",
                "confidence": 0.99,  # Blind high LLM score must still be capped
            },
            {
                "type": "condition",
                "parameter_name": "state",
                "operator": "==",
                "required_value": "MAHARASHTRA",
                "source_page": 2,
                "evidence_text": "Applicant must be permanent resident of Maharashtra.",
                "confidence": 0.91,
            },
        ],
    }
    tree_out, prov_map, warnings, val_status, avg_conf = validate_and_ground_ast(
        valid_tree,
        normalized_text=norm_text,
        doc=doc,
        norm_row=norm_row,
        ext_row=ext_row,
        extraction_method="LLM",
    )
    assert val_status == "VALID"
    assert warnings == []
    assert avg_conf is not None and avg_conf <= 0.92
    p1 = next(v for v in prov_map.values() if v["parameter_name"] == "age")
    p2 = next(v for v in prov_map.values() if v["parameter_name"] == "state")
    assert p1["source_page"] == 1
    assert p1["evidence_match_quality"] == "EXACT"
    assert p1["normalized_content_id"] == str(norm_row.content_id)
    assert p1["extracted_content_id"] == str(ext_row.content_id)
    assert "वय किमान १८" in (p1["original_language_evidence_text"] or "")
    assert p2["source_page"] == 2
    assert "महाराष्ट्राचा कायमचा" in (p2["original_language_evidence_text"] or "")

    # 2: Evidence does NOT exist in source content -> strict raises 400; diagnostic marks INVALID
    fake_tree = {
        "type": "group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "parameter_name": "age",
                "operator": ">=",
                "required_value": "18",
                "unit": "years",
                "source_page": 1,
                "evidence_text": "Completely invented requirement never written in GR.",
                "confidence": 0.99,
            }
        ],
    }
    with pytest.raises(EligibilityAstExtractionError, match="Untraceable source evidence"):
        validate_and_ground_ast(
            fake_tree,
            normalized_text=norm_text,
            doc=doc,
            norm_row=norm_row,
            ext_row=ext_row,
            extraction_method="LLM",
            fail_on_ungrounded=True,
        )
    _, fake_prov, fake_w, fake_status, fake_conf = validate_and_ground_ast(
        fake_tree,
        normalized_text=norm_text,
        doc=doc,
        norm_row=norm_row,
        ext_row=ext_row,
        extraction_method="LLM",
        fail_on_ungrounded=False,
    )
    assert fake_status == "INVALID"
    assert any(w["code"] == "UNTRACEABLE_EVIDENCE" for w in fake_w)
    assert fake_conf == 0.0

    # 3: Incorrect page reference (quote on Page 1 claims source_page=9) -> NEEDS_REVIEW + penalty + resolves page=1
    wrong_page_tree = {
        "type": "group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "parameter_name": "age",
                "operator": ">=",
                "required_value": "18",
                "unit": "years",
                "source_page": 9,
                "evidence_text": "Applicant age must be at least 18 years.",
                "confidence": 0.95,
            }
        ],
    }
    _, wp_prov, wp_w, wp_status, wp_conf = validate_and_ground_ast(
        wrong_page_tree,
        normalized_text=norm_text,
        doc=doc,
        norm_row=norm_row,
        ext_row=ext_row,
        extraction_method="LLM",
    )
    assert wp_status == "NEEDS_REVIEW"
    assert any(w["code"] == "PAGE_REFERENCE_MISMATCH" for w in wp_w)
    wp_entry = next(iter(wp_prov.values()))
    assert wp_entry["claimed_page"] == 9
    assert wp_entry["source_page"] == 1
    assert wp_conf is not None and wp_conf < 0.78

    # 4b: Evidence silently reused from an unrelated condition -> flagged + confidence reduced
    unrelated_tree = {
        "type": "group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "parameter_name": "annual_income",
                "operator": "<=",
                "required_value": "250000",
                "unit": "INR/year",
                "source_page": 2,
                "evidence_text": "Applicant must be permanent resident of Maharashtra.",
                "confidence": 0.96,
            }
        ],
    }
    _, unr_prov, unr_w, unr_status, unr_conf = validate_and_ground_ast(
        unrelated_tree,
        normalized_text=norm_text,
        doc=doc,
        norm_row=norm_row,
        ext_row=ext_row,
        extraction_method="LLM",
    )
    assert unr_status == "NEEDS_REVIEW"
    assert any(w["code"] == "UNSUPPORTED_EVIDENCE_REUSE" for w in unr_w)
    assert unr_conf is not None and unr_conf < 0.70

    # 4c: Content linkage mismatch flagged CRITICAL -> INVALID
    mismatched_norm = SchemeSourceContent(
        content_id=uuid.uuid4(),
        source_document_id=uuid.uuid4(),  # Wrong document!
        content_type="NORMALIZED",
        raw_content=norm_text,
        language="en",
    )
    _, _, cl_w, cl_status, _ = validate_and_ground_ast(
        valid_tree,
        normalized_text=norm_text,
        doc=doc,
        norm_row=mismatched_norm,
        ext_row=ext_row,
        extraction_method="LLM",
    )
    assert cl_status == "INVALID"
    assert any(w["code"] == "CONTENT_LINKAGE_MISMATCH" for w in cl_w)


# ----------------------------------------------------------------------
# Tests 5-10: Contradictions, Ambiguities, Units, Unsupported Params & Confidence
# ----------------------------------------------------------------------


def test_5_contradictory_age_and_date_thresholds_mark_invalid():
    norm_text = (
        "=== Page 1 ===\nApplicant minimum age 60 years.\nDate of birth after 2010-01-01.\n"
        "=== Page 2 ===\nApplicant maximum age 25 years.\nDate of birth before 2005-01-01.\n"
    )
    doc, norm_row, _ = _make_doc_and_contents(norm_text)

    bad_age_tree = {
        "type": "group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "parameter_name": "age",
                "operator": ">=",
                "required_value": "60",
                "unit": "years",
                "source_page": 1,
                "evidence_text": "Applicant minimum age 60 years.",
                "confidence": 0.95,
            },
            {
                "type": "condition",
                "parameter_name": "age",
                "operator": "<=",
                "required_value": "25",
                "unit": "years",
                "source_page": 2,
                "evidence_text": "Applicant maximum age 25 years.",
                "confidence": 0.95,
            },
            {
                "type": "condition",
                "parameter_name": "date_of_birth",
                "operator": "DATE_AFTER",
                "required_value": "2010-01-01",
                "source_page": 1,
                "evidence_text": "Date of birth after 2010-01-01.",
            },
            {
                "type": "condition",
                "parameter_name": "date_of_birth",
                "operator": "DATE_BEFORE",
                "required_value": "2005-01-01",
                "source_page": 2,
                "evidence_text": "Date of birth before 2005-01-01.",
            },
        ],
    }
    _, _, warnings, val_status, conf = validate_and_ground_ast(
        bad_age_tree,
        normalized_text=norm_text,
        doc=doc,
        norm_row=norm_row,
        ext_row=None,
        extraction_method="LLM",
    )
    assert val_status == "INVALID"
    codes = {w["code"] for w in warnings}
    assert "CONFLICTING_BOUNDS" in codes
    assert "CONFLICTING_DATE_BOUNDS" in codes
    age_conflict = next(w for w in warnings if w["code"] == "CONFLICTING_BOUNDS")
    assert age_conflict["pages"] == [1, 2]
    assert conf is not None and conf <= 0.35


def test_6_contradictory_income_and_eligibility_vs_exclusion_contradictions():
    norm_text = (
        "=== Page 1 ===\nAnnual family income must not exceed Rs. 2.5 lakh.\nValid BPL card holder required.\n"
        "=== Page 2 ===\nAnnual family income must not exceed Rs. 8 lakh.\nExcluded if valid BPL card holder.\n"
    )
    doc, norm_row, _ = _make_doc_and_contents(norm_text)

    # 6a. Contradictory income thresholds across pages -> NEEDS_REVIEW (HIGH warning) + penalized confidence
    inc_conflict_tree = {
        "type": "group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "parameter_name": "annual_income",
                "operator": "<=",
                "required_value": "250000",
                "unit": "INR/year",
                "source_page": 1,
                "evidence_text": "Annual family income must not exceed Rs. 2.5 lakh.",
                "confidence": 0.94,
            },
            {
                "type": "condition",
                "parameter_name": "annual_income",
                "operator": "<=",
                "required_value": "800000",
                "unit": "INR/year",
                "source_page": 2,
                "evidence_text": "Annual family income must not exceed Rs. 8 lakh.",
                "confidence": 0.94,
            },
        ],
    }
    _, _, iw, istatus, iconf = validate_and_ground_ast(
        inc_conflict_tree,
        normalized_text=norm_text,
        doc=doc,
        norm_row=norm_row,
        ext_row=None,
        extraction_method="LLM",
    )
    assert istatus == "NEEDS_REVIEW"
    assert any(w["code"] == "CONFLICTING_UPPER_THRESHOLDS" and w["pages"] == [1, 2] for w in iw)
    assert iconf is not None and iconf <= 0.78

    # 6b. Contradictory ELIGIBILITY vs EXCLUSION on same requirement -> INVALID!
    elig_excl_conflict = {
        "type": "group",
        "operator": "AND",
        "requirement_type": "ELIGIBILITY",
        "children": [
            {
                "type": "condition",
                "parameter_name": "is_bpl_card_holder",
                "operator": "==",
                "required_value": "true",
                "source_page": 1,
                "evidence_text": "Valid BPL card holder required.",
                "confidence": 0.95,
            },
            {
                "type": "group",
                "operator": "OR",
                "requirement_type": "EXCLUSION",
                "children": [
                    {
                        "type": "condition",
                        "parameter_name": "is_bpl_card_holder",
                        "operator": "==",
                        "required_value": "true",
                        "source_page": 2,
                        "evidence_text": "Excluded if valid BPL card holder.",
                        "confidence": 0.95,
                    }
                ],
            },
        ],
    }
    _, _, ew, estatus, econf = validate_and_ground_ast(
        elig_excl_conflict,
        normalized_text=norm_text,
        doc=doc,
        norm_row=norm_row,
        ext_row=None,
        extraction_method="LLM",
    )
    assert estatus == "INVALID"
    assert any(w["code"] == "CONTRADICTORY_ELIGIBILITY_AND_EXCLUSION" for w in ew)
    assert econf is not None and econf <= 0.35


def test_7_8_9_10_missing_income_period_land_units_unsupported_param_and_confidence():
    norm_text = (
        "=== Page 1 ===\n"
        "Applicant minimum age 18 years.\n"
        "Income must not exceed Rs. 25,000.\n"
        "Agricultural land holding <= 2.\n"
        "=== Page 2 ===\n"
        "Agricultural land holding must not exceed 5 acres.\n"
        "Applicant residing in Pune district and monthly income <= Rs. 15,000.\n"
    )
    doc, norm_row, _ = _make_doc_and_contents(norm_text)

    # 7 & 8a: Deterministic extractor leaves ambiguous income period out (flagged as ambiguity) & flags missing land unit
    det_bundle = DeterministicEligibilityASTExtractor().extract_bundle(norm_text)
    assert any(a["field"] == "income_period" for a in det_bundle.ambiguities)

    # Validate tree with missing land unit + incompatible land units + unsupported REGISTRY params + fuzzy match
    mixed_tree = {
        "type": "group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "parameter_name": "land_holding_size",
                "operator": "<=",
                "required_value": "2",
                "unit": None,
                "source_page": 1,
                "evidence_text": "Agricultural land holding <= 2.",
                "confidence": 0.99,
            },
            {
                "type": "condition",
                "parameter_name": "land_holding_size",
                "operator": "<=",
                "required_value": "5",
                "unit": "acres",
                "source_page": 2,
                "evidence_text": "Agricultural land holding must not exceed 5 acres.",
                "confidence": 0.99,
            },
            {
                "type": "condition",
                "parameter_name": "district",
                "operator": "==",
                "required_value": "PUNE",
                "source_page": 2,
                "evidence_text": "Applicant residing in Pune district and monthly income <= Rs. 15,000.",
                "confidence": 0.99,
            },
            {
                "type": "condition",
                "parameter_name": "monthly_income",
                "operator": "<=",
                "required_value": "15000",
                "unit": "INR/month",
                "source_page": 2,
                # Slight paraphrase -> triggers single-page FUZZY match!
                "evidence_text": "Applicant residing in Pune district with monthly income <= Rs. 15,000.",
                "confidence": 0.99,
            },
        ],
    }

    _, prov, warnings, val_status, avg_conf = validate_and_ground_ast(
        mixed_tree,
        normalized_text=norm_text,
        doc=doc,
        norm_row=norm_row,
        ext_row=None,
        extraction_method="LLM",
        base_warnings=[
            {
                "code": "AMBIGUOUS_CLAUSE",
                "severity": "MEDIUM",
                "detail": "Income period missing (annual vs monthly).",
            }
        ],
    )
    assert val_status == "NEEDS_REVIEW"
    warn_details = " | ".join(w.get("detail", "") for w in warnings)
    assert "Landholding unit (acres vs hectares) missing" in warn_details
    assert "profile_mapping schema" in warn_details
    assert any(w["code"] == "FUZZY_EVIDENCE_MATCH" for w in warnings)

    # Confidence is substantially reduced despite raw LLM 0.99 across every weak condition!
    assert avg_conf is not None and avg_conf < 0.75
    fuzzy_cond = next(v for v in prov.values() if v["parameter_name"] == "monthly_income")
    assert fuzzy_cond["evidence_match_quality"] == "FUZZY"
    assert fuzzy_cond["engine_supported"] is False
    assert fuzzy_cond["confidence"] < 0.50


# ----------------------------------------------------------------------
# Tests 11-12: Review Readiness, INVALID Publish Blocks & History Audit
# ----------------------------------------------------------------------


def test_11_12_invalid_candidates_blocked_from_approval_publishing_and_preserve_history():
    admin = _make_admin()
    scheme_id = uuid.uuid4()
    marker = uuid.uuid4().hex[:8]

    async def _seed_all():
        async with _TestSession() as s:
            s.add(
                SchemeMaster(
                    scheme_id=scheme_id,
                    scheme_name=f"B3C Publish Block Scheme {marker}",
                    status="ACTIVE",
                )
            )
            src = SchemeSource(
                source_name=f"B3C Source {marker}",
                source_type="GOVERNMENT_PORTAL",
                base_url=f"https://b3c-{marker}.maharashtra.gov.in/",
                status="ACTIVE",
            )
            s.add(src)
            await s.flush()
            doc = SchemeSourceDocument(
                source_id=src.source_id,
                scheme_id=scheme_id,
                document_name=f"b3c-doc-{marker}",
                document_url=f"https://b3c-{marker}.maharashtra.gov.in/gr.pdf",
                language="mr",
                detected_language="mr",
                version=1,
                content_hash=hashlib.sha256(b"norm").hexdigest(),
                content_type="application/pdf",
                processing_status="PROCESSED",
                translation_status="PROCESSED",
            )
            s.add(doc)
            await s.flush()
            ext = SchemeSourceContent(
                source_document_id=doc.source_document_id,
                content_type="EXTRACTED_TEXT",
                raw_content="=== Page 1 ===\nअर्जदाराचे वय किमान १८ वर्षे असावे.",
                language="mr",
                processing_status="PROCESSED",
            )
            s.add(ext)
            await s.flush()
            norm = SchemeSourceContent(
                source_document_id=doc.source_document_id,
                content_type="NORMALIZED",
                raw_content="=== Page 1 ===\nMinimum age 18 years.\nAnnual income must not exceed Rs. 2.5 lakh.",
                language="en",
                source_content_id=ext.content_id,
                processing_status="PROCESSED",
            )
            s.add(norm)
            await s.flush()

            # Seed an extracted candidate whose evidence text was tampered/invalidated or forged
            cand = SchemeRuleCandidate(
                source_document_id=doc.source_document_id,
                normalized_content_id=norm.content_id,
                extracted_content_id=ext.content_id,
                scheme_id=scheme_id,
                group_name="Root",
                group_operator="AND",
                parameter_name="age",
                operator=">=",
                required_value="18",
                unit="years",
                source_text="Non-existent fabricated sentence.",
                source_span="Non-existent fabricated sentence.",
                source_page=1,
                extraction_method="LLM",
                extraction_version="ast-extract-v1",
                ast_schema_version="ast-v2",
                model_provider="gemini",
                confidence=0.98,
                validation_status="VALID",
                validation_warnings=[],
                candidate_version=1,
                ast_history_json=[],
                status="EXTRACTED",
                raw_extraction_payload={
                    "type": "group",
                    "group_name": "Root",
                    "operator": "AND",
                    "requirement_type": "ELIGIBILITY",
                    "children": [
                        {
                            "type": "condition",
                            "node_id": str(uuid.uuid4()),
                            "parameter_name": "age",
                            "operator": ">=",
                            "required_value": "18",
                            "unit": "years",
                            "source_page": 1,
                            "source_span": "Non-existent fabricated sentence.",
                            "source_text": "Non-existent fabricated sentence.",
                            "confidence": 0.98,
                        }
                    ],
                },
            )
            s.add(cand)
            await s.commit()
            return src.source_id, doc.source_document_id, cand.candidate_id

    src_id, doc_id, cand_id = _run_sync(_seed_all())

    try:
        with TestClient(app) as client:
            # 1. Run revalidation endpoint -> catches untraceable evidence, sets INVALID, preserves v1 history & logs audit!
            val_resp = client.post(
                f"/api/v1/admin/eligibility-candidates/{cand_id}/validate",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert val_resp.status_code == 200, val_resp.text
            vj = val_resp.json()
            assert vj["validation_status"] == "INVALID"
            assert vj["review_readiness"] == "BLOCKED_INVALID"
            assert vj["is_publishable"] is False
            assert vj["confidence"] == 0.0
            assert vj["candidate_version"] == 2
            assert vj["extraction_version"] == AST_EXTRACTION_VERSION
            assert len(vj["ast_history_json"]) == 1
            assert vj["ast_history_json"][0]["candidate_version"] == 1
            assert vj["ast_history_json"][0]["validation_status"] == "VALID"
            assert vj["ast_history_json"][0]["confidence"] == 0.98

            # 2. Cannot approve an INVALID candidate on EITHER /eligibility-candidates OR /rule-candidates!
            assert (
                client.post(
                    f"/api/v1/admin/eligibility-candidates/{cand_id}/review",
                    headers={"Authorization": f"Bearer {admin['token']}"},
                    json={"decision": "APPROVED"},
                ).status_code
                == 400
            )
            assert (
                client.post(
                    f"/api/v1/admin/rule-candidates/{cand_id}/review",
                    headers={"Authorization": f"Bearer {admin['token']}"},
                    json={"decision": "APPROVED"},
                ).status_code
                == 400
            )

            # 3. Publish service strictly rejects INVALID even if status bypassed!
            async def _verify_publish_blocked_and_repair():
                async with _TestSession() as sp:
                    pub = RulePublishingService(sp)
                    actor = await sp.get(UserAccount, admin["user_id"])
                    row = await sp.get(SchemeRuleCandidate, cand_id)
                    # Force-simulate stale APPROVED status with INVALID validation_status
                    row.status = "APPROVED"
                    row.reviewed_by_user_id = actor.user_id
                    await sp.flush()
                    with pytest.raises(RulePublishingError, match="Cannot publish an INVALID"):
                        await pub.publish_candidate(
                            candidate_id=cand_id,
                            publisher=actor,
                            change_summary="Attempt invalid publish",
                        )
                    await sp.rollback()

            _run_sync(_verify_publish_blocked_and_repair())

            # 4. Admin repairs AST with valid grounded quote -> revalidates to VALID & READY_FOR_REVIEW while keeping full history!
            repaired_tree = dict(vj["rule_tree"])
            repaired_tree["children"] = [
                {
                    "type": "condition",
                    "parameter_name": "age",
                    "operator": ">=",
                    "required_value": "18",
                    "unit": "years",
                    "source_page": 1,
                    "evidence_text": "Minimum age 18 years.",
                }
            ]
            patch_resp = client.patch(
                f"/api/v1/admin/eligibility-candidates/{cand_id}/ast",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"rule_tree": repaired_tree, "review_notes": "Replaced forged quote with verified text"},
            )
            assert patch_resp.status_code == 200, patch_resp.text
            pj = patch_resp.json()
            assert pj["validation_status"] == "VALID"
            assert pj["review_readiness"] == "READY_FOR_REVIEW"
            assert pj["is_publishable"] is False  # Still requires explicit admin approval!
            assert pj["candidate_version"] == 3
            assert len(pj["ast_history_json"]) == 2
            assert pj["ast_history_json"][1]["validation_status"] == "INVALID"

            # Verify audit logs recorded revalidation & update
            async def _audit_actions():
                async with _TestSession() as s:
                    return set(
                        (
                            await s.execute(
                                select(AdminAuditLog.action).where(
                                    AdminAuditLog.entity_id == cand_id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )

            actions = _run_sync(_audit_actions())
            assert {"AST_CANDIDATE_REVALIDATED", "AST_CANDIDATE_UPDATED"}.issubset(actions)
    finally:
        _run_sync(_drop_artifacts_async(source_ids=[src_id], scheme_ids=[scheme_id]))
        _cleanup_user(admin)
