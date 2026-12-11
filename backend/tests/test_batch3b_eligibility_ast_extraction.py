"""
Batch 3B Tests: AI Eligibility Rule & AST Extraction Engine (Categories A-F).

All external LLM providers (Gemini, Groq) are mocked deterministically via
``httpx.MockTransport`` / pooled client mocks against isolated PG16 + Redis DB 15.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from datetime import date, datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings, get_settings
from app.main import app
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount, UserRole, UserSession
from app.models.citizen import (
    CitizenMaster,
    DemographicProfile,
    FinancialProfile,
    LocationProfile,
)
from app.models.scheme import SchemeMaster
from app.models.scheme_metadata_candidate import SchemeMetadataCandidate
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
from app.services.ast_evaluator import MAX_AST_DEPTH
from app.services.eligibility_ast_extraction_service import (
    DeterministicEligibilityASTExtractor,
    EligibilityAstExtractionError,
    EligibilityAstExtractionService,
    EligibilityAstProviderError,
    GeminiEligibilityASTExtractor,
    GroqEligibilityASTExtractor,
    validate_and_ground_ast,
)
from app.services.eligibility_engine import EligibilityEngine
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


def _make_user_with_role(role_name: str, prefix: str) -> dict:
    marker = uuid.uuid4().hex[:8]
    email = f"{prefix}_{marker}@example.com"

    async def _create():
        async with _TestSession() as s:
            repo = AuthRepository(s)
            user = UserAccount(
                email=email,
                password_hash="not_a_real_hash",
                full_name=f"B3B {role_name.title()} {marker}",
                provider="LOCAL",
            )
            s.add(user)
            await s.flush()
            s.add(UserRole(user_id=user.user_id, role=role_name))
            token = uuid.uuid4().hex + uuid.uuid4().hex
            await repo.create_session(user.user_id, token, ttl_hours=1.0)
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


async def _seed_snapshot_with_normalized(
    *,
    normalized_text: str,
    extracted_text: str | None = None,
    scheme_id: uuid.UUID | None = None,
    with_metadata_candidate: bool = False,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None, uuid.UUID, uuid.UUID | None]:
    marker = uuid.uuid4().hex[:8]
    async with _TestSession() as s:
        src = SchemeSource(
            source_name=f"B3B Source {marker}",
            source_type="GOVERNMENT_PORTAL",
            base_url=f"https://b3b-{marker}.maharashtra.gov.in/",
            status="ACTIVE",
        )
        s.add(src)
        await s.flush()

        doc = SchemeSourceDocument(
            source_id=src.source_id,
            scheme_id=scheme_id,
            document_name=f"b3b-gr-{marker}",
            document_url=f"https://b3b-{marker}.maharashtra.gov.in/gr.pdf",
            language="mr",
            detected_language="mr",
            version=1,
            content_hash=hashlib.sha256(normalized_text.encode("utf-8")).hexdigest(),
            content_type="application/pdf",
            processing_status="PROCESSED",
            translation_status="PROCESSED",
            ingestion_mode="URL_FETCH",
        )
        s.add(doc)
        await s.flush()

        ext_id: uuid.UUID | None = None
        if extracted_text:
            ext_row = SchemeSourceContent(
                source_document_id=doc.source_document_id,
                content_type="EXTRACTED_TEXT",
                raw_content=extracted_text,
                language="mr",
                processing_status="PROCESSED",
                extraction_version="doc-extract-v1",
            )
            s.add(ext_row)
            await s.flush()
            ext_id = ext_row.content_id

        norm_row = SchemeSourceContent(
            source_document_id=doc.source_document_id,
            content_type="NORMALIZED",
            raw_content=normalized_text,
            language="en",
            processing_status="PROCESSED",
            extraction_version="doc-trans-v1",
            source_content_id=ext_id,
            source_text_hash=hashlib.sha256(normalized_text.encode("utf-8")).hexdigest(),
            translation_provider="mock_mt",
            translation_model="mock-v1",
        )
        s.add(norm_row)
        await s.flush()

        meta_id: uuid.UUID | None = None
        if with_metadata_candidate:
            meta = SchemeMetadataCandidate(
                source_document_id=doc.source_document_id,
                normalized_content_id=norm_row.content_id,
                extracted_content_id=ext_id,
                scheme_id=scheme_id,
                scheme_name=f"Seeded Metadata {marker}",
                extraction_method="DETERMINISTIC_FALLBACK",
                status="EXTRACTED",
            )
            s.add(meta)
            await s.flush()
            meta_id = meta.candidate_id

        await s.commit()
        return src.source_id, doc.source_document_id, ext_id, norm_row.content_id, meta_id


# ----------------------------------------------------------------------
# Category A & B: Simple Conditions + Logical AST + Engine Compatibility
# ----------------------------------------------------------------------


def test_deterministic_extracts_canonical_conditions_or_not_exclusion_and_evaluates():
    doc_text = """=== Page 1 ===

# Post-Matric Welfare Scholarship

Eligibility Criteria
- Minimum age 18 years and maximum age 25 years.
- Annual family income must not exceed Rs. 2.5 lakh.
- Applicant must be permanent resident of Maharashtra.
- Social category belonging to SC, ST, or OBC.
- Education qualification: Undergraduate and currently studying.
- Applicant age >= 60 or 40% or more disability.

=== Page 2 ===

Exclusions
- Applicants who are income tax payer or already receiving another scholarship are excluded.
"""
    bundle = DeterministicEligibilityASTExtractor().extract_bundle(doc_text)
    root = bundle.rule_tree.model_dump(mode="json")

    def _flatten(node: dict) -> list[dict]:
        if node.get("type") == "condition":
            return [node]
        acc = []
        for ch in node.get("children", []):
            acc.extend(_flatten(ch))
        return acc

    leaves = _flatten(root)
    by_param = {}
    for leaf in leaves:
        by_param.setdefault(leaf["parameter_name"], []).append(leaf)

    # Category A canonical vocabulary checks
    age_ops = {(c["operator"], str(c["required_value"])) for c in by_param["age"]}
    assert (">=", "18") in age_ops
    assert ("<=", "25") in age_ops
    assert by_param["annual_income"][0]["operator"] == "<="
    assert by_param["annual_income"][0]["required_value"] == "250000"
    assert by_param["annual_income"][0]["unit"] == "INR/year"
    assert by_param["state"][0]["required_value"] == "MAHARASHTRA"
    assert by_param["social_category"][0]["operator"] == "IN"
    assert by_param["social_category"][0]["required_value"] == "SC,ST,OBC"
    # UNDERGRADUATE -> canonical GRADUATE
    assert by_param["education_level"][0]["required_value"] == "GRADUATE"
    assert by_param["currently_studying"][0]["required_value"] == "true"
    assert by_param["disability_percentage"][0]["operator"] == ">="
    assert by_param["disability_percentage"][0]["required_value"] == "40"

    # Category B: OR branch preserved AND EXCLUSION group preserved separately with OR
    or_groups = [
        g
        for g in root["children"]
        if g.get("type") == "group" and g.get("operator") == "OR" and g.get("requirement_type") == "ELIGIBILITY"
    ]
    assert len(or_groups) == 1
    excl_groups = [
        g
        for g in root["children"]
        if g.get("type") == "group" and g.get("requirement_type") == "EXCLUSION"
    ]
    assert len(excl_groups) == 1
    assert excl_groups[0]["operator"] == "OR"
    excl_params = {c["parameter_name"] for c in excl_groups[0]["children"]}
    assert {"is_income_tax_payer", "scholarship_currently_received"} == excl_params

    # Prove direct deterministic evaluation compatibility with EligibilityEngine!
    # Build simplified valid AST using engine-native parameters with NOT + OR + EXCLUSION
    engine_tree = {
        "type": "group",
        "operator": "AND",
        "requirement_type": "ELIGIBILITY",
        "children": [
            {"type": "condition", "parameter_name": "annual_income", "operator": "<=", "required_value": "250000"},
            {"type": "condition", "parameter_name": "state", "operator": "==", "required_value": "MAHARASHTRA"},
            {"type": "condition", "parameter_name": "education_level", "operator": "==", "required_value": "GRADUATE"},
            {
                "type": "group",
                "operator": "OR",
                "children": [
                    {"type": "condition", "parameter_name": "age", "operator": ">=", "required_value": "60"},
                    {"type": "condition", "parameter_name": "disability_status", "operator": "!=", "required_value": "NONE"},
                ],
            },
            {
                "type": "group",
                "operator": "OR",
                "requirement_type": "EXCLUSION",
                "children": [
                    {"type": "condition", "parameter_name": "is_income_tax_payer", "operator": "==", "required_value": "true"},
                ],
            },
        ],
    }

    citizen_ok = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="Test Citizen",
        date_of_birth=date(1960, 1, 1),
        gender="FEMALE",
        demographic_profile=DemographicProfile(
            social_category="SC", education_level="UNDERGRADUATE", disability_status="NONE"
        ),
        financial_profile=FinancialProfile(annual_income=180000, is_income_tax_payer=False),
        location_profile=LocationProfile(state="Maharashtra", district="Pune", area_type="RURAL"),
    )
    eligible, details, _ = EligibilityEngine().evaluate_ast(
        citizen_ok, rule_tree=engine_tree, facts_dict={"EDUCATION_LEVEL": "GRADUATE"}
    )
    assert eligible is True
    assert details["eligibility_status"] == "ELIGIBLE"

    # Trigger EXCLUSION (tax payer == true -> disqualified even if all else matches!)
    citizen_ok.financial_profile.is_income_tax_payer = True
    eligible2, details2, _ = EligibilityEngine().evaluate_ast(
        citizen_ok, rule_tree=engine_tree, facts_dict={"EDUCATION_LEVEL": "GRADUATE"}
    )
    assert eligible2 is False
    assert details2["eligibility_status"] == "NOT_ELIGIBLE"


def test_social_categories_education_not_exists_not_in_and_dates():
    text = """=== Page 1 ===
Applicant belonging to OPEN or GENERAL category only.
Social category excluding OBC, SEBC.
Must be pursuing Postgraduate studies.
Applicant must not be an income tax payer.
Date of birth on or after 01/01/2000.
Domicile state must exist.
Income must not exceed Rs. 25,000.
"""
    bundle = DeterministicEligibilityASTExtractor().extract_bundle(text)
    root = bundle.rule_tree.model_dump(mode="json")

    def _walk(node):
        yield node
        for c in node.get("children", []):
            yield from _walk(c)

    all_nodes = list(_walk(root))
    cats = [n for n in all_nodes if n.get("parameter_name") == "social_category"]
    # Distinguishes GEN (from OPEN/GENERAL) & NOT_IN (OBC,SEBC)
    assert any(c["operator"] == "NOT_IN" and c["required_value"] == "OBC,SEBC" for c in cats)
    assert any(c["operator"] == "==" and c["required_value"] == "GEN" for c in cats)

    edus = [n for n in all_nodes if n.get("parameter_name") == "education_level"]
    assert any(e["required_value"] == "POST_GRADUATE" for e in edus)

    # Unary NOT node for "must not be an income tax payer"
    not_groups = [n for n in all_nodes if n.get("type") == "group" and n.get("operator") == "NOT"]
    assert len(not_groups) == 1
    assert len(not_groups[0]["children"]) == 1
    assert not_groups[0]["children"][0]["parameter_name"] == "is_income_tax_payer"

    # DATE_ON_OR_AFTER and EXISTS preserved
    assert any(
        n.get("parameter_name") == "date_of_birth"
        and n.get("operator") == "DATE_ON_OR_AFTER"
        and n.get("required_value") == "2000-01-01"
        for n in all_nodes
    )
    assert any(
        n.get("parameter_name") == "state" and n.get("operator") == "EXISTS"
        for n in all_nodes
    )

    # Ambiguous income period ("Income must not exceed Rs. 25,000" without annual/monthly)
    # MUST NOT guess annual vs monthly; recorded in ambiguities!
    assert any(a["field"] == "income_period" for a in bundle.ambiguities)


# ----------------------------------------------------------------------
# Category C: Strict AST & Canonical Validation Rejections + Conflicts
# ----------------------------------------------------------------------


def test_validation_rejects_bad_param_op_type_unit_depth_not_arity_and_untraceable_evidence():
    norm_text = "=== Page 1 ===\nApplicant must be at least 18 years old and annual income <= Rs. 2,50,000.\nMonthly income <= Rs. 15,000."
    dummy_doc = SchemeSourceDocument(
        source_document_id=uuid.uuid4(),
        source_id=uuid.uuid4(),
        document_name="val.pdf",
        document_url="https://example.gov.in/val.pdf",
    )
    dummy_norm = SchemeSourceContent(
        content_id=uuid.uuid4(),
        source_document_id=dummy_doc.source_document_id,
        content_type="NORMALIZED",
        raw_content=norm_text,
        language="en",
    )

    def _base_tree(cond_or_group: dict) -> dict:
        return {"type": "group", "operator": "AND", "children": [cond_or_group]}

    # 1. Unknown parameter
    with pytest.raises(EligibilityAstExtractionError, match="Unsupported or unknown canonical parameter"):
        validate_and_ground_ast(
            _base_tree(
                {
                    "type": "condition",
                    "parameter_name": "favorite_color",
                    "operator": "==",
                    "required_value": "BLUE",
                    "evidence_text": "Applicant must be at least 18 years old",
                }
            ),
            normalized_text=norm_text,
            doc=dummy_doc,
            norm_row=dummy_norm,
            ext_row=None,
            extraction_method="LLM",
        )

    # 2. Invalid comparison operator
    with pytest.raises(EligibilityAstExtractionError, match="Unsupported AST comparison operator"):
        validate_and_ground_ast(
            _base_tree(
                {
                    "type": "condition",
                    "parameter_name": "age",
                    "operator": "REGEX",
                    "required_value": "18",
                    "evidence_text": "Applicant must be at least 18 years old",
                }
            ),
            normalized_text=norm_text,
            doc=dummy_doc,
            norm_row=dummy_norm,
            ext_row=None,
            extraction_method="LLM",
        )

    # 3. Invalid value type for numeric parameter
    with pytest.raises(EligibilityAstExtractionError, match="Invalid numeric value"):
        validate_and_ground_ast(
            _base_tree(
                {
                    "type": "condition",
                    "parameter_name": "age",
                    "operator": ">=",
                    "required_value": "eighteen_ish",
                    "unit": "years",
                    "evidence_text": "Applicant must be at least 18 years old",
                }
            ),
            normalized_text=norm_text,
            doc=dummy_doc,
            norm_row=dummy_norm,
            ext_row=None,
            extraction_method="LLM",
        )

    # 4. Invalid unit for parameter (age measured in INR!)
    with pytest.raises(EligibilityAstExtractionError, match="Invalid unit 'INR' for parameter 'age'"):
        validate_and_ground_ast(
            _base_tree(
                {
                    "type": "condition",
                    "parameter_name": "age",
                    "operator": ">=",
                    "required_value": "18",
                    "unit": "INR",
                    "evidence_text": "Applicant must be at least 18 years old",
                }
            ),
            normalized_text=norm_text,
            doc=dummy_doc,
            norm_row=dummy_norm,
            ext_row=None,
            extraction_method="LLM",
        )

    # 5. Unsupported logical operator
    with pytest.raises(EligibilityAstExtractionError, match="Unsupported logical operator"):
        validate_and_ground_ast(
            {
                "type": "group",
                "operator": "XOR",
                "children": [
                    {
                        "type": "condition",
                        "parameter_name": "age",
                        "operator": ">=",
                        "required_value": "18",
                        "evidence_text": "Applicant must be at least 18 years old",
                    }
                ],
            },
            normalized_text=norm_text,
            doc=dummy_doc,
            norm_row=dummy_norm,
            ext_row=None,
            extraction_method="LLM",
        )

    # 6. Unary NOT with 2 children rejected
    with pytest.raises(EligibilityAstExtractionError, match="Unary NOT group must contain exactly 1 child"):
        validate_and_ground_ast(
            {
                "type": "group",
                "operator": "NOT",
                "children": [
                    {
                        "type": "condition",
                        "parameter_name": "age",
                        "operator": ">=",
                        "required_value": "18",
                        "evidence_text": "Applicant must be at least 18 years old",
                    },
                    {
                        "type": "condition",
                        "parameter_name": "annual_income",
                        "operator": "<=",
                        "required_value": "250000",
                        "evidence_text": "annual income <= Rs. 2,50,000",
                    },
                ],
            },
            normalized_text=norm_text,
            doc=dummy_doc,
            norm_row=dummy_norm,
            ext_row=None,
            extraction_method="LLM",
        )

    # 7. Excessive AST depth (> MAX_AST_DEPTH) rejected
    deep: dict = {
        "type": "condition",
        "parameter_name": "age",
        "operator": ">=",
        "required_value": "18",
        "evidence_text": "Applicant must be at least 18 years old",
    }
    for _ in range(MAX_AST_DEPTH + 2):
        deep = {"type": "group", "operator": "AND", "children": [deep]}
    with pytest.raises(EligibilityAstExtractionError, match="Maximum AST depth exceeded"):
        validate_and_ground_ast(
            deep,
            normalized_text=norm_text,
            doc=dummy_doc,
            norm_row=dummy_norm,
            ext_row=None,
            extraction_method="LLM",
        )

    # 8. Missing or hallucinated source evidence rejected
    with pytest.raises(EligibilityAstExtractionError, match="Missing source evidence"):
        validate_and_ground_ast(
            _base_tree(
                {
                    "type": "condition",
                    "parameter_name": "age",
                    "operator": ">=",
                    "required_value": "18",
                    "evidence_text": "",
                }
            ),
            normalized_text=norm_text,
            doc=dummy_doc,
            norm_row=dummy_norm,
            ext_row=None,
            extraction_method="LLM",
        )
    with pytest.raises(EligibilityAstExtractionError, match="Untraceable source evidence"):
        validate_and_ground_ast(
            _base_tree(
                {
                    "type": "condition",
                    "parameter_name": "age",
                    "operator": ">=",
                    "required_value": "18",
                    "evidence_text": "Completely fabricated requirement not in text",
                }
            ),
            normalized_text=norm_text,
            doc=dummy_doc,
            norm_row=dummy_norm,
            ext_row=None,
            extraction_method="LLM",
        )

    # 9. Conflicting conjunctive bounds mark INVALID (Batch 3C hardening),
    # while REGISTRY-only parameter alone flags NEEDS_REVIEW.
    _, _, warnings, val_status, _ = validate_and_ground_ast(
        {
            "type": "group",
            "operator": "AND",
            "children": [
                {
                    "type": "condition",
                    "parameter_name": "age",
                    "operator": ">=",
                    "required_value": "60",
                    "unit": "years",
                    "evidence_text": "Applicant must be at least 18 years old",
                },
                {
                    "type": "condition",
                    "parameter_name": "age",
                    "operator": "<=",
                    "required_value": "25",
                    "unit": "years",
                    "evidence_text": "Applicant must be at least 18 years old",
                },
                {
                    "type": "condition",
                    "parameter_name": "monthly_income",
                    "operator": "<=",
                    "required_value": "15000",
                    "unit": "INR/month",
                    "evidence_text": "Monthly income <= Rs. 15,000",
                },
            ],
        },
        normalized_text=norm_text,
        doc=dummy_doc,
        norm_row=dummy_norm,
        ext_row=None,
        extraction_method="LLM",
    )
    assert val_status == "INVALID"
    codes = {w["code"] for w in warnings}
    assert "CONFLICTING_BOUNDS" in codes
    assert "CONDITION_REVIEW_FLAG" in codes

    _, _, reg_warnings, reg_status, _ = validate_and_ground_ast(
        _base_tree(
            {
                "type": "condition",
                "parameter_name": "monthly_income",
                "operator": "<=",
                "required_value": "15000",
                "unit": "INR/month",
                "evidence_text": "Monthly income <= Rs. 15,000",
            }
        ),
        normalized_text=norm_text,
        doc=dummy_doc,
        norm_row=dummy_norm,
        ext_row=None,
        extraction_method="LLM",
    )
    assert reg_status == "NEEDS_REVIEW"
    assert "CONDITION_REVIEW_FLAG" in {w["code"] for w in reg_warnings}


# ----------------------------------------------------------------------
# Category D: Multi-Page Chunked LLM Merging & Original-Language Provenance
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_chunked_gemini_and_groq_preserve_exclusions_and_provenance(monkeypatch):
    # Build a 2-page doc (~11k on page 1 + page 2) so _chunk_page_slices produces 2 page-bounded chunks
    filler = "Background scheme guidelines and administrative compliance clauses. " * 175
    page1_en = f"Applicant must reside in Maharashtra and annual family income <= Rs. 2.5 lakh.\n{filler}"
    page2_en = "Exclusion: Applicant must not be an income tax payer."
    full_norm = f"=== Page 1 ===\n\n{page1_en}\n\n=== Page 2 ===\n\n{page2_en}"
    full_ext = (
        "=== Page 1 ===\n\nअर्जदार महाराष्ट्राचा कायमचा रहिवासी असावा आणि वार्षिक उत्पन्न रु. २.५ लाख पर्यंत असावे.\n\n"
        "=== Page 2 ===\n\nअपवाद: अर्जदार आयकरदाता नसावा."
    )

    src_id, doc_id, ext_id, norm_id, meta_id = await _seed_snapshot_with_normalized(
        normalized_text=full_norm,
        extracted_text=full_ext,
        with_metadata_candidate=True,
    )

    chunk_calls: list[str] = []

    async def fake_post(url: str, headers=None, json=None, timeout=None):
        import json as _json

        user_prompt = json["contents"][0]["parts"][0]["text"] if "contents" in json else json["messages"][1]["content"]
        chunk_calls.append(user_prompt)

        if "Page 1" in user_prompt and "Page 2" not in user_prompt:
            payload = {
                "rule_tree": {
                    "type": "group",
                    "group_name": "Page 1 Eligibility",
                    "operator": "AND",
                    "requirement_type": "ELIGIBILITY",
                    "children": [
                        {
                            "type": "condition",
                            "parameter_name": "annual_income",
                            "operator": "<=",
                            "required_value": "2.5 lakh",
                            "unit": "INR/year",
                            "source_page": 1,
                            "evidence_text": "annual family income <= Rs. 2.5 lakh",
                            "confidence": 0.95,
                        }
                    ],
                }
            }
        else:
            payload = {
                "rule_tree": {
                    "type": "group",
                    "group_name": "Page 2 Exclusion",
                    "operator": "OR",
                    "requirement_type": "EXCLUSION",
                    "children": [
                        {
                            "type": "condition",
                            "parameter_name": "is_income_tax_payer",
                            "operator": "==",
                            "required_value": "true",
                            "source_page": 2,
                            "evidence_text": "Applicant must not be an income tax payer.",
                            "confidence": 0.93,
                        }
                    ],
                }
            }

        if "generativelanguage.googleapis.com" in url:
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": _json.dumps(payload)}]}}]},
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": _json.dumps(payload)}}]},
        )

    pooled = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(500)))
    monkeypatch.setattr(pooled, "post", fake_post)
    monkeypatch.setattr(eaes, "get_shared_async_client", lambda: pooled)

    try:
        # 1. Verify Gemini chunking preserves EXCLUSION across 2 chunks
        gem = GeminiEligibilityASTExtractor(api_key="gem-secret", model="gemini-ast")
        async with _TestSession() as s:
            svc = EligibilityAstExtractionService(s)
            cand, reused = await svc.extract_ast_from_snapshot(
                doc_id, custom_llm_extractor=gem
            )
            await s.commit()

        assert reused is False
        assert len(chunk_calls) == 2
        assert cand.normalized_content_id == norm_id
        assert cand.extracted_content_id == ext_id
        assert cand.metadata_candidate_id == meta_id
        assert cand.extraction_method == "LLM"
        assert cand.model_provider == "gemini"
        assert cand.validation_status == "VALID"

        tree = cand.raw_extraction_payload
        excl_children = [
            ch for ch in tree["children"] if ch.get("requirement_type") == "EXCLUSION"
        ]
        assert len(excl_children) == 1

        # Verify condition-level provenance maps to both Normalized English and Marathi EXTRACTED_TEXT!
        provs = cand.condition_provenance_json
        assert len(provs) == 2
        p1_prov = next(v for v in provs.values() if v["parameter_name"] == "annual_income")
        p2_prov = next(v for v in provs.values() if v["parameter_name"] == "is_income_tax_payer")
        assert p1_prov["required_value"] == "250000"
        assert p1_prov["source_page"] == 1
        assert "वार्षिक उत्पन्न" in (p1_prov["original_language_evidence_text"] or "")
        assert p2_prov["source_page"] == 2
        assert "आयकरदाता" in (p2_prov["original_language_evidence_text"] or "")

        # 2. Verify Groq extractor works via same pooled client
        groq = GroqEligibilityASTExtractor(api_key="groq-secret", model="groq-ast")
        groq_bundle = await groq.extract_ast_bundle(full_norm, document_name="test.pdf")
        assert groq_bundle.rule_tree.children
    finally:
        await pooled.aclose()
        await _drop_artifacts_async(source_ids=[src_id])


# ----------------------------------------------------------------------
# Category E & F: Candidate Lifecycle, Editing, Audit, Auth & Publish Safety
# ----------------------------------------------------------------------


def test_http_ast_candidate_lifecycle_editing_review_and_publish_safety(monkeypatch):
    admin = _make_user_with_role("ADMIN", "b3b_admin")
    citizen = _make_user_with_role("CITIZEN", "b3b_citizen")

    # Seed an active scheme with a published active rule version v1 to prove ZERO mutation!
    scheme_id = uuid.uuid4()
    active_v1_id = uuid.uuid4()
    marker = uuid.uuid4().hex[:8]
    v1_tree = {
        "type": "group",
        "node_id": f"root-{marker}",
        "group_name": "Published Active Rules",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "node_id": f"cond-{marker}",
                "parameter_name": "age",
                "operator": ">=",
                "required_value": "21",
                "unit": "years",
                "rule_description": "Age >= 21",
            }
        ],
    }

    async def _seed_scheme():
        async with _TestSession() as s:
            s.add(
                SchemeMaster(
                    scheme_id=scheme_id,
                    scheme_name=f"B3B Protected Scheme {marker}",
                    department_name="Social Justice",
                    scheme_category="EDUCATION",
                    status="ACTIVE",
                )
            )
            await s.flush()
            s.add(
                SchemeRuleVersion(
                    version_id=active_v1_id,
                    scheme_id=scheme_id,
                    version_number=1,
                    status="ACTIVE",
                    rule_tree=v1_tree,
                    tree_hash="deadbeef" * 8,
                    change_summary="Initial published v1",
                    published_by_user_id=admin["user_id"],
                    approved_by_user_id=admin["user_id"],
                )
            )
            await s.flush()
            sch = await s.get(SchemeMaster, scheme_id)
            sch.active_rule_version_id = active_v1_id
            await s.commit()

    _run_sync(_seed_scheme())

    norm_doc = """=== Page 1 ===
# Yuva Scholarship
- Applicant minimum age 18 years.
- Annual family income must not exceed Rs. 3 lakh.
- Must reside in Maharashtra.
Exclusions:
- Income tax payer are not eligible.
"""
    src_id, doc_id, ext_id, norm_id, _ = _run_sync(
        _seed_snapshot_with_normalized(
            normalized_text=norm_doc,
            extracted_text="=== Page 1 ===\nयुवा शिष्यवृत्ती योजना",
            scheme_id=scheme_id,
        )
    )

    monkeypatch.setattr(
        eaes,
        "get_settings",
        lambda: Settings(DATABASE_URL=_test_db_url, GOOGLE_API_KEY="", GROQ_API_KEY=""),
    )

    try:
        with TestClient(app) as client:
            # 1. Auth checks: 401 anonymous, 403 citizen
            assert (
                client.post(f"/api/v1/admin/snapshots/{doc_id}/extract-eligibility-ast").status_code
                == 401
            )
            assert (
                client.post(
                    f"/api/v1/admin/snapshots/{doc_id}/extract-eligibility-ast",
                    headers={"Authorization": f"Bearer {citizen['token']}"},
                ).status_code
                == 403
            )

            # 2. Extract draft AST candidate (never publishes active version!)
            ext_resp = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/extract-eligibility-ast",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"force_strategy": "auto"},
            )
            assert ext_resp.status_code == 200, ext_resp.text
            ext_json = ext_resp.json()
            assert ext_json["reused"] is False
            cand = ext_json["candidate"]
            cand_id = cand["candidate_id"]
            assert cand["status"] == "EXTRACTED"
            assert cand["validation_status"] == "VALID"
            assert cand["candidate_version"] == 1
            assert cand["normalized_content_id"] == str(norm_id)
            assert cand["extracted_content_id"] == str(ext_id)
            assert cand["rule_tree"]["operator"] == "AND"

            # 3. Idempotent reuse on repeat extraction
            rep_resp = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/extract-eligibility-ast",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"force_strategy": "auto"},
            )
            assert rep_resp.status_code == 200
            assert rep_resp.json()["reused"] is True
            assert rep_resp.json()["candidate"]["candidate_id"] == cand_id

            # 4. List & Get endpoints
            assert (
                client.get(
                    f"/api/v1/admin/snapshots/{doc_id}/eligibility-candidates",
                    headers={"Authorization": f"Bearer {admin['token']}"},
                ).json()["total"]
                == 1
            )
            detail_resp = client.get(
                f"/api/v1/admin/eligibility-candidates/{cand_id}",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert detail_resp.status_code == 200
            assert len(detail_resp.json()["condition_provenance_json"]) >= 3

            # 5. Edit AST -> increments candidate_version & appends ast_history_json
            edited_tree = dict(cand["rule_tree"])
            edited_tree["children"] = list(edited_tree["children"]) + [
                {
                    "type": "condition",
                    "parameter_name": "education_level",
                    "operator": "==",
                    "required_value": "POSTGRADUATE",
                    "rule_description": "Postgraduate students",
                }
            ]
            patch_resp = client.patch(
                f"/api/v1/admin/eligibility-candidates/{cand_id}/ast",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"rule_tree": edited_tree, "review_notes": "Added postgraduate gate"},
            )
            assert patch_resp.status_code == 200, patch_resp.text
            patched = patch_resp.json()
            assert patched["candidate_version"] == 2
            assert len(patched["ast_history_json"]) == 1
            assert patched["ast_history_json"][0]["candidate_version"] == 1
            # POSTGRADUATE normalized cleanly to POST_GRADUATE
            assert any(
                v["required_value"] == "POST_GRADUATE"
                for v in patched["condition_provenance_json"].values()
            )

            # 6. Review transitions: REJECTED -> direct APPROVED blocked (400); reopen then APPROVE succeeds
            rej_resp = client.post(
                f"/api/v1/admin/eligibility-candidates/{cand_id}/review",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"decision": "REJECTED", "review_notes": "Hold for verification"},
            )
            assert rej_resp.status_code == 200
            assert rej_resp.json()["status"] == "REJECTED"

            # Verify rejected candidate CANNOT be published accidentally!
            async def _try_publish_rejected():
                async with _TestSession() as sp:
                    pub = RulePublishingService(sp)
                    actor = await sp.get(UserAccount, admin["user_id"])
                    with pytest.raises(RulePublishingError, match="Only APPROVED candidates can be published"):
                        await pub.publish_candidate(
                            candidate_id=uuid.UUID(cand_id),
                            publisher=actor,
                            change_summary="Should fail",
                        )

            _run_sync(_try_publish_rejected())

            # Direct REJECTED -> APPROVED rejected cleanly (400)
            assert (
                client.post(
                    f"/api/v1/admin/eligibility-candidates/{cand_id}/review",
                    headers={"Authorization": f"Bearer {admin['token']}"},
                    json={"decision": "APPROVED"},
                ).status_code
                == 400
            )

            # Reopen via IN_REVIEW then APPROVE -> STILL never modifies active SchemeRuleVersion!
            assert (
                client.post(
                    f"/api/v1/admin/eligibility-candidates/{cand_id}/review",
                    headers={"Authorization": f"Bearer {admin['token']}"},
                    json={"decision": "IN_REVIEW"},
                ).status_code
                == 200
            )
            app_resp = client.post(
                f"/api/v1/admin/eligibility-candidates/{cand_id}/review",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"decision": "APPROVED", "review_notes": "Ready for later publish"},
            )
            assert app_resp.status_code == 200
            assert app_resp.json()["status"] == "APPROVED"

            # 7. Verify published SchemeMaster.active_rule_version_id & v1 remain untouched & audit recorded
            async def _verify_safety_and_audit():
                async with _TestSession() as s:
                    sch = await s.get(SchemeMaster, scheme_id)
                    assert sch.active_rule_version_id == active_v1_id
                    vers = (
                        await s.execute(
                            select(SchemeRuleVersion).where(
                                SchemeRuleVersion.scheme_id == scheme_id
                            )
                        )
                    ).scalars().all()
                    assert len(vers) == 1
                    assert vers[0].rule_tree == v1_tree
                    actions = set(
                        (
                            await s.execute(
                                select(AdminAuditLog.action).where(
                                    AdminAuditLog.actor_user_id == admin["user_id"]
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    return actions

            actions = _run_sync(_verify_safety_and_audit())
            assert {
                "AST_ELIGIBILITY_EXTRACTED",
                "AST_CANDIDATE_UPDATED",
                "AST_CANDIDATE_REJECTED",
                "AST_CANDIDATE_IN_REVIEW",
                "AST_CANDIDATE_APPROVED",
            }.issubset(actions)
    finally:
        get_settings.cache_clear()
        _run_sync(_drop_artifacts_async(source_ids=[src_id], scheme_ids=[scheme_id]))
        _cleanup_user(admin)
        _cleanup_user(citizen)


def test_exclusion_semantics_end_to_end_never_collapses_into_normal_or(monkeypatch):
    """
    Closeout Check 1: Trace requirement_type='EXCLUSION' through AST validation,
    candidate persistence, RuleExtractionService.validate_rule_tree(), RuleDiffService,
    and AstEvaluator — confirming an EXCLUSION group never collapses into a normal
    ELIGIBILITY OR group and properly disqualifies matching citizens.
    """
    from app.services.ast_evaluator import AstEvaluator
    from app.services.rule_diff_service import RuleDiffService
    from app.services.rule_extraction_service import RuleExtractionService
    from app.utils.rule_hash import canonicalize_tree

    admin = _make_user_with_role("ADMIN", "b3b_excl_admin")
    norm_doc = """=== Page 1 ===
# Senior & Tax Exclusion Check
- Minimum age 18 years.
Exclusions:
- Income tax payer or BPL card holder must be excluded.
"""
    # Use engine-native booleans (is_income_tax_payer, is_bpl_card_holder) in exclusion
    src_id, doc_id, _, _, _ = _run_sync(
        _seed_snapshot_with_normalized(
            normalized_text=norm_doc,
            extracted_text="=== Page 1 ===\nअपवाद: आयकरदाता नसावा.",
        )
    )

    class _ExclLLM:
        name = "gemini"
        model_version = "gemini-excl"
        is_configured = True

        async def extract_ast_bundle(self, normalized_text, *, document_name, page_map_json=None):
            return LLMEligibilityASTBundle.model_validate(
                {
                    "rule_tree": {
                        "type": "group",
                        "group_name": "Root",
                        "operator": "AND",
                        "requirement_type": "ELIGIBILITY",
                        "children": [
                            {
                                "type": "condition",
                                "parameter_name": "age",
                                "operator": ">=",
                                "required_value": "18",
                                "unit": "years",
                                "source_page": 1,
                                "evidence_text": "Minimum age 18 years.",
                            },
                            {
                                "type": "group",
                                "group_name": "Disqualification Gate",
                                "operator": "OR",
                                "requirement_type": "EXCLUSION",
                                "children": [
                                    {
                                        "type": "condition",
                                        "parameter_name": "is_income_tax_payer",
                                        "operator": "==",
                                        "required_value": "true",
                                        "source_page": 1,
                                        "evidence_text": "Income tax payer or BPL card holder must be excluded.",
                                    },
                                    {
                                        "type": "condition",
                                        "parameter_name": "is_bpl_card_holder",
                                        "operator": "==",
                                        "required_value": "true",
                                        "source_page": 1,
                                        "evidence_text": "Income tax payer or BPL card holder must be excluded.",
                                    },
                                ],
                            },
                        ],
                    }
                }
            )

    try:
        async def _run_trace():
            async with _TestSession() as s:
                svc = EligibilityAstExtractionService(s)
                cand, _ = await svc.extract_ast_from_snapshot(
                    doc_id, custom_llm_extractor=_ExclLLM(), admin_user=await s.get(UserAccount, admin["user_id"])
                )
                await s.commit()

                # 1. Reload from PG16 & check persisted EXCLUSION requirement_type
                reloaded = await s.get(SchemeRuleCandidate, cand.candidate_id)
                persisted_tree = reloaded.raw_extraction_payload
                excl_node = next(
                    c for c in persisted_tree["children"] if c.get("type") == "group"
                )
                assert excl_node["operator"] == "OR"
                assert excl_node["requirement_type"] == "EXCLUSION"

                # 2. Validate & canonicalize via RuleExtractionService (publish pre-flight path!)
                rex = RuleExtractionService(s)
                built = rex.build_candidate_tree(reloaded)
                validated = rex.validate_rule_tree(built)
                pub_dict = canonicalize_tree(validated)
                pub_excl = next(c for c in pub_dict["children"] if c.get("type") == "group")
                assert pub_excl["operator"] == "OR"
                assert pub_excl["requirement_type"] == "EXCLUSION"
                assert "EXCLUDE IF" in rex.generate_tree_explanation(pub_dict)

                # 3. Verify RuleDiffService distinguishes EXCLUSION(OR) from normal ELIGIBILITY(OR)!
                corrupted_tree = json.loads(json.dumps(pub_dict))
                corrupted_tree["children"][1]["requirement_type"] = "ELIGIBILITY"
                diff_out = RuleDiffService(s).compute_tree_diff(pub_dict, corrupted_tree)
                assert diff_out["has_changes"] is True
                assert any("requirement type changed" in msg for msg in diff_out["logic_changes"])

                return pub_dict, corrupted_tree

        pub_dict, corrupted_tree = _run_sync(_run_trace())

        # 4. Evaluate in real AstEvaluator: tax payer MUST be disqualified under pub_dict
        disqualified_citizen = CitizenMaster(
            citizen_id=uuid.uuid4(),
            full_name="Taxpayer",
            date_of_birth=date(1995, 1, 1),
            financial_profile=FinancialProfile(is_income_tax_payer=True, is_bpl_card_holder=False),
        )
        ok_excl, det_excl, _ = AstEvaluator().evaluate_tree(pub_dict, disqualified_citizen)
        assert ok_excl is False
        assert det_excl["eligibility_status"] == "NOT_ELIGIBLE"

        # Verify contrast: if EXCLUSION had collapsed into normal OR, Taxpayer would pass!
        ok_corrupt, _, _ = AstEvaluator().evaluate_tree(corrupted_tree, disqualified_citizen)
        assert ok_corrupt is True

        # Non-excluded citizen passes cleanly
        eligible_citizen = CitizenMaster(
            citizen_id=uuid.uuid4(),
            full_name="Eligible Non-Taxpayer",
            date_of_birth=date(1995, 1, 1),
            financial_profile=FinancialProfile(is_income_tax_payer=False, is_bpl_card_holder=False),
        )
        ok_elig, det_elig, _ = AstEvaluator().evaluate_tree(pub_dict, eligible_citizen)
        assert ok_elig is True
        assert det_elig["eligibility_status"] == "ELIGIBLE"
    finally:
        _run_sync(_drop_artifacts_async(source_ids=[src_id]))
        _cleanup_user(admin)


def test_ast_round_trip_nested_and_or_not_exclusion_edit_revalidate_publish_compat(monkeypatch):
    """
    Closeout Check 2: Full round-trip extracting nested AND/OR/NOT + EXCLUSION,
    persisting & retrieving via HTTP, editing one condition, revalidating the
    complete AST, confirming publish-format compatibility (RuleExtractionService +
    canonicalize_tree + AstEvaluator), and asserting zero active rule versions mutated.
    """
    from app.services.ast_evaluator import AstEvaluator
    from app.services.rule_extraction_service import RuleExtractionService
    from app.utils.rule_hash import canonicalize_tree, hash_rule_tree

    admin = _make_user_with_role("ADMIN", "b3b_rt_admin")
    scheme_id = uuid.uuid4()
    marker = uuid.uuid4().hex[:8]
    _run_sync(
        _seed_scheme_only := (
            lambda: _create_empty_scheme(scheme_id, marker)
        )()
    ) if False else None

    async def _mk_scheme():
        async with _TestSession() as s:
            s.add(
                SchemeMaster(
                    scheme_id=scheme_id,
                    scheme_name=f"RoundTrip Scheme {marker}",
                    status="ACTIVE",
                )
            )
            await s.commit()

    _run_sync(_mk_scheme())

    norm_doc = """=== Page 1 ===
# Nested Logic Welfare Grant
- Minimum age 18 years.
- Either annual family income must not exceed Rs. 2.5 lakh or BPL card holder.
- Applicant must NOT be an income tax payer.
Exclusions:
- Applicants who are currently studying and employment status EMPLOYED are excluded.
"""
    src_id, doc_id, _, _, _ = _run_sync(
        _seed_snapshot_with_normalized(
            normalized_text=norm_doc,
            extracted_text="=== Page 1 ===\nनियम अटी",
            scheme_id=scheme_id,
        )
    )

    class _NestedLLM:
        name = "gemini"
        model_version = "gemini-rt"
        is_configured = True

        async def extract_ast_bundle(self, normalized_text, *, document_name, page_map_json=None):
            return LLMEligibilityASTBundle.model_validate(
                {
                    "rule_tree": {
                        "type": "group",
                        "group_name": "Root Criteria",
                        "operator": "AND",
                        "requirement_type": "ELIGIBILITY",
                        "children": [
                            {
                                "type": "condition",
                                "parameter_name": "age",
                                "operator": ">=",
                                "required_value": "18",
                                "unit": "years",
                                "source_page": 1,
                                "evidence_text": "Minimum age 18 years.",
                            },
                            {
                                "type": "group",
                                "group_name": "Economic Gate",
                                "operator": "OR",
                                "requirement_type": "ELIGIBILITY",
                                "children": [
                                    {
                                        "type": "condition",
                                        "parameter_name": "annual_income",
                                        "operator": "<=",
                                        "required_value": "250000",
                                        "unit": "INR/year",
                                        "source_page": 1,
                                        "evidence_text": "Either annual family income must not exceed Rs. 2.5 lakh or BPL card holder.",
                                    },
                                    {
                                        "type": "condition",
                                        "parameter_name": "is_bpl_card_holder",
                                        "operator": "==",
                                        "required_value": "true",
                                        "source_page": 1,
                                        "evidence_text": "Either annual family income must not exceed Rs. 2.5 lakh or BPL card holder.",
                                    },
                                ],
                            },
                            {
                                "type": "group",
                                "group_name": "Not Tax Payer",
                                "operator": "NOT",
                                "requirement_type": "ELIGIBILITY",
                                "children": [
                                    {
                                        "type": "condition",
                                        "parameter_name": "is_income_tax_payer",
                                        "operator": "==",
                                        "required_value": "true",
                                        "source_page": 1,
                                        "evidence_text": "Applicant must NOT be an income tax payer.",
                                    }
                                ],
                            },
                            {
                                "type": "group",
                                "group_name": "Exclusion Branch",
                                "operator": "AND",
                                "requirement_type": "EXCLUSION",
                                "children": [
                                    {
                                        "type": "condition",
                                        "parameter_name": "employment_status",
                                        "operator": "==",
                                        "required_value": "EMPLOYED",
                                        "source_page": 1,
                                        "evidence_text": "Applicants who are currently studying and employment status EMPLOYED are excluded.",
                                    }
                                ],
                            },
                        ],
                    }
                }
            )

    monkeypatch.setattr(
        eaes,
        "resolve_ast_llm_extractor",
        lambda settings, **kwargs: _NestedLLM(),
    )

    try:
        with TestClient(app) as client:
            # 1. Extract and persist draft candidate
            ext = client.post(
                f"/api/v1/admin/snapshots/{doc_id}/extract-eligibility-ast",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"force_strategy": "llm"},
            )
            assert ext.status_code == 200, ext.text
            cand_id = ext.json()["candidate"]["candidate_id"]

            # 2. Retrieve candidate over HTTP
            got = client.get(
                f"/api/v1/admin/eligibility-candidates/{cand_id}",
                headers={"Authorization": f"Bearer {admin['token']}"},
            )
            assert got.status_code == 200
            tree = got.json()["rule_tree"]
            assert [c.get("operator") for c in tree["children"] if c.get("type") == "group"] == [
                "OR",
                "NOT",
                "AND",
            ]
            assert tree["children"][-1]["requirement_type"] == "EXCLUSION"

            # 3. Edit one condition (age >= 18 -> age >= 21) and revalidate complete AST
            edited = json.loads(json.dumps(tree))
            edited["children"][0]["required_value"] = "21"
            edited["children"][0]["rule_description"] = "Minimum age 21 years"

            upd = client.patch(
                f"/api/v1/admin/eligibility-candidates/{cand_id}/ast",
                headers={"Authorization": f"Bearer {admin['token']}"},
                json={"rule_tree": edited, "review_notes": "Updated age threshold to 21"},
            )
            assert upd.status_code == 200, upd.text
            upd_json = upd.json()
            assert upd_json["candidate_version"] == 2
            assert upd_json["validation_status"] == "VALID"
            revalidated_tree = upd_json["rule_tree"]
            assert revalidated_tree["children"][0]["required_value"] == "21"

            # 4. Verify publish-pipeline compatibility (validate_rule_tree + canonicalize_tree + hash + AstEvaluator)
            async def _check_publish_compat_and_no_active_version():
                async with _TestSession() as s:
                    cand_row = await s.get(SchemeRuleCandidate, uuid.UUID(cand_id))
                    rex = RuleExtractionService(s)
                    cand_group = rex.build_candidate_tree(cand_row)
                    pub_ready = rex.validate_rule_tree(cand_group)
                    pub_dict = canonicalize_tree(pub_ready)
                    assert len(hash_rule_tree(pub_dict)) == 64

                    # Confirm NO SchemeRuleVersion or SchemeMaster.active_rule_version_id created!
                    sch = await s.get(SchemeMaster, scheme_id)
                    assert sch.active_rule_version_id is None
                    vers = (
                        await s.execute(
                            select(SchemeRuleVersion).where(
                                SchemeRuleVersion.scheme_id == scheme_id
                            )
                        )
                    ).scalars().all()
                    assert vers == []
                    return pub_dict

            pub_dict = _run_sync(_check_publish_compat_and_no_active_version())

            # Evaluate publish-ready AST directly in AstEvaluator
            # Citizen age 20 fails updated age >= 21 rule!
            c20 = CitizenMaster(
                citizen_id=uuid.uuid4(),
                full_name="Age 20",
                date_of_birth=date(date.today().year - 20, 1, 1),
                financial_profile=FinancialProfile(
                    annual_income=100000, is_bpl_card_holder=False, is_income_tax_payer=False, employment_status="UNEMPLOYED"
                ),
            )
            passed_20, _, _ = AstEvaluator().evaluate_tree(pub_dict, c20)
            assert passed_20 is False

            # Citizen age 25 with income 100k, non-taxpayer, unemployed passes!
            c25 = CitizenMaster(
                citizen_id=uuid.uuid4(),
                full_name="Age 25",
                date_of_birth=date(date.today().year - 25, 1, 1),
                financial_profile=FinancialProfile(
                    annual_income=100000, is_bpl_card_holder=False, is_income_tax_payer=False, employment_status="UNEMPLOYED"
                ),
            )
            passed_25, det_25, _ = AstEvaluator().evaluate_tree(pub_dict, c25)
            assert passed_25 is True
            assert det_25["eligibility_status"] == "ELIGIBLE"
    finally:
        _run_sync(_drop_artifacts_async(source_ids=[src_id], scheme_ids=[scheme_id]))
        _cleanup_user(admin)
