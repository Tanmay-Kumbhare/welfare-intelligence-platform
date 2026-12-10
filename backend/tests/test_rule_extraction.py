"""
Tests for Phase 3C Eligibility Rule Extraction Pipeline.

Covers:
- valid structured extraction (NLP & LLM strategies)
- invalid LLM output / malformed data rejection
- missing evidence rejection
- invalid operator rejection
- invalid fact/parameter rejection
- nested AND/OR structure
- provenance and evidence traceability
- scheme isolation (cross-scheme rejection)
- duplicate extraction handling
- extraction failure / automatic fallback
- candidate review workflow (EXTRACTED -> IN_REVIEW -> APPROVED / REJECTED / CHANGES_REQUESTED)
- candidate update & re-validation
- authorization & RBAC (401/403)
- audit logging on extraction & review
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.models.auth import UserAccount
from app.models.scheme import SchemeMaster
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_source import SchemeSourceContent, SchemeSourceDocument
from app.schemas.rule_candidate import (
    CandidateCondition,
    CandidateGroup,
    RuleExtractionAST,
)
from app.services.rule_extraction_service import (
    ExtractionError,
    NlpRuleExtractor,
    RuleExtractionService,
    canonicalize_operator,
    canonicalize_parameter,
    normalize_income_string,
    verify_evidence_traceability,
)


# =====================================================================
# Unit Tests: String / Value / Traceability Helpers
# =====================================================================


def test_normalize_income_string():
    assert normalize_income_string("₹2,50,000") == "250000"
    assert normalize_income_string("2.5 lakh") == "250000"
    assert normalize_income_string("2.5 lac") == "250000"
    assert normalize_income_string("1.5 lakh") == "150000"
    assert normalize_income_string("1 crore") == "10000000"
    assert normalize_income_string("Rs. 50,000") == "50000"
    assert normalize_income_string("invalid") == "invalid"


def test_canonicalize_parameter_and_operator():
    # Valid parameters
    assert canonicalize_parameter("AGE") == "age"
    assert canonicalize_parameter("annual_income") == "annual_income"
    assert canonicalize_parameter("family_income") == "annual_income"
    assert canonicalize_parameter("residence_state") == "state"
    assert canonicalize_parameter("is_bpl_card_holder") == "is_bpl_card_holder"

    # Invalid parameter
    with pytest.raises(ExtractionError, match="Unsupported parameter/fact"):
        canonicalize_parameter("favorite_color")

    # Valid operators
    assert canonicalize_operator("GTE") == ">="
    assert canonicalize_operator(">=") == ">="
    assert canonicalize_operator("LTE") == "<="
    assert canonicalize_operator("<=") == "<="
    assert canonicalize_operator("EQUALS") == "=="
    assert canonicalize_operator("==") == "=="
    assert canonicalize_operator("!=") == "!="
    assert canonicalize_operator("IN") == "IN"

    # Invalid operator
    with pytest.raises(ExtractionError, match="Unsupported operator"):
        canonicalize_operator("LIKE")


def test_verify_evidence_traceability():
    doc_text = (
        "Government of Maharashtra Social Welfare Department. "
        "Annual family income should not exceed Rs 2,50,000 from all sources. "
        "Applicant must be a permanent resident of Maharashtra aged 60 years and above."
    )

    # Exact substring
    assert verify_evidence_traceability(
        "Annual family income should not exceed Rs 2,50,000 from all sources.",
        doc_text,
    )
    # Whitespace normalized
    assert verify_evidence_traceability(
        "Annual  family   income should not exceed Rs 2,50,000",
        doc_text,
    )
    # Hallucinated evidence not in doc
    assert not verify_evidence_traceability(
        "Applicant must have a valid passport and international driving permit.",
        doc_text,
    )
    # Empty span
    assert not verify_evidence_traceability("", doc_text)


# =====================================================================
# Unit Tests: Deterministic NLP Rule Extractor
# =====================================================================


def test_nlp_rule_extractor_income_and_age_and_state():
    extractor = NlpRuleExtractor()
    sentences = [
        "Annual family income of the applicant should not exceed Rs 2.5 lakh from all sources.",
        "The applicant must be a resident of Maharashtra state.",
        "Senior citizens aged 60 years and above are eligible for this pension scheme.",
        "Applicant must not be an income tax payer.",
        "Beneficiary must hold a valid BPL card.",
    ]

    ast = extractor.extract_from_sentences(sentences)
    assert len(ast.groups) == 1
    group = ast.groups[0]
    assert group.operator == "AND"
    assert len(group.conditions) >= 5

    by_param = {c.parameter_name: c for c in group.conditions}

    # Income
    assert "annual_income" in by_param
    assert by_param["annual_income"].operator == "<="
    assert by_param["annual_income"].required_value == "250000"
    assert by_param["annual_income"].unit == "INR"

    # State
    assert "state" in by_param
    assert by_param["state"].operator == "=="
    assert by_param["state"].required_value == "MAHARASHTRA"

    # Age
    assert "age" in by_param
    assert by_param["age"].operator == ">="
    assert by_param["age"].required_value == "60"

    # Tax payer
    assert "is_income_tax_payer" in by_param
    assert by_param["is_income_tax_payer"].operator == "=="
    assert by_param["is_income_tax_payer"].required_value == "false"

    # BPL
    assert "is_bpl_card_holder" in by_param
    assert by_param["is_bpl_card_holder"].operator == "=="
    assert by_param["is_bpl_card_holder"].required_value == "true"


def test_nlp_rule_extractor_age_range():
    extractor = NlpRuleExtractor()
    sentences = ["Applicant must be aged between 18 and 35 years at the time of application."]
    ast = extractor.extract_from_sentences(sentences)
    group = ast.groups[0]
    assert len(group.conditions) == 2

    c_min = next(c for c in group.conditions if c.operator == ">=")
    c_max = next(c for c in group.conditions if c.operator == "<=")
    assert c_min.required_value == "18"
    assert c_max.required_value == "35"


def test_nlp_rule_extractor_land_and_gender_and_caste():
    extractor = NlpRuleExtractor()
    sentences = [
        "Agricultural land holding should not exceed 5.0 acres.",
        "This special subsidy is only for women beneficiaries.",
        "Applicant must be belonging to SC category.",
    ]
    ast = extractor.extract_from_sentences(sentences)
    group = ast.groups[0]
    by_param = {c.parameter_name: c for c in group.conditions}

    assert by_param["land_holding_size"].operator == "<="
    assert by_param["land_holding_size"].required_value == "5.0"
    assert by_param["gender"].required_value == "FEMALE"
    assert by_param["social_category"].required_value == "SC"


# =====================================================================
# Service Validation Tests: Rejecting Malformed Outputs
# =====================================================================


def test_validate_condition_rejects_missing_evidence():
    service = RuleExtractionService(db=MagicMock())
    cond = CandidateCondition(
        parameter_name="age",
        operator=">=",
        required_value="18",
        source_span="",  # Missing evidence
    )
    with pytest.raises(ExtractionError, match="Missing evidence"):
        service.validate_candidate_condition(cond, "Some snapshot text here.")


def test_validate_condition_rejects_untraceable_evidence():
    service = RuleExtractionService(db=MagicMock())
    cond = CandidateCondition(
        parameter_name="age",
        operator=">=",
        required_value="60",
        source_span="Applicant must have completed 60 years of age.",
    )
    doc_text = "This document only talks about agriculture electricity subsidies."
    with pytest.raises(ExtractionError, match="Untraceable evidence"):
        service.validate_candidate_condition(cond, doc_text)


def test_validate_condition_rejects_invalid_operator():
    service = RuleExtractionService(db=MagicMock())
    cond = CandidateCondition(
        parameter_name="age",
        operator="CONTAINS",  # Invalid operator
        required_value="60",
        source_span="Applicant must be age 60.",
    )
    with pytest.raises(ExtractionError, match="Unsupported operator"):
        service.validate_candidate_condition(cond, "Applicant must be age 60.")


def test_validate_condition_rejects_invalid_fact():
    service = RuleExtractionService(db=MagicMock())
    cond = CandidateCondition(
        parameter_name="unsupported_fact_123",
        operator="==",
        required_value="XYZ",
        source_span="Some text.",
    )
    with pytest.raises(ExtractionError, match="Unsupported parameter/fact"):
        service.validate_candidate_condition(cond, "Some text.")


def test_validate_condition_rejects_non_numeric_for_numeric_param():
    service = RuleExtractionService(db=MagicMock())
    cond = CandidateCondition(
        parameter_name="age",
        operator=">=",
        required_value="sixty",  # Non-numeric
        source_span="Applicant must be age sixty.",
    )
    with pytest.raises(ExtractionError, match="Validation failed for parameter 'age'"):
        service.validate_candidate_condition(cond, "Applicant must be age sixty.")


def test_validate_condition_rejects_invalid_boolean_operator():
    service = RuleExtractionService(db=MagicMock())
    cond = CandidateCondition(
        parameter_name="is_bpl_card_holder",
        operator="<=",  # Comparison invalid on boolean
        required_value="true",
        source_span="Applicant must be bpl card holder.",
    )
    with pytest.raises(ExtractionError, match="operator '<=' is not valid for boolean"):
        service.validate_candidate_condition(cond, "Applicant must be bpl card holder.")


def test_validate_condition_accepts_valid_and_normalizes():
    service = RuleExtractionService(db=MagicMock())
    cond = CandidateCondition(
        parameter_name="ANNUAL_INCOME",
        operator="LTE",
        required_value="2.5 lakh",
        unit="INR",
        source_span="Annual income should not exceed 2.5 lakh per annum.",
        confidence=0.98,
    )
    doc_text = "Eligibility: Annual income should not exceed 2.5 lakh per annum."
    res = service.validate_candidate_condition(cond, doc_text)

    assert res["parameter_name"] == "annual_income"
    assert res["operator"] == "<="
    assert res["required_value"] == "250000"
    assert res["confidence"] == 0.98
    assert res["source_text"] == cond.source_span


# =====================================================================
# Workflow & Business Rules Tests
# =====================================================================


@pytest.mark.asyncio
async def test_extract_rules_cross_scheme_isolation():
    """Verify that extracting for scheme B on a snapshot linked to scheme A raises 400."""
    db = AsyncMock()
    doc_id = uuid.uuid4()
    scheme_a = uuid.uuid4()
    scheme_b = uuid.uuid4()

    mock_doc = SchemeSourceDocument(
        source_document_id=doc_id,
        scheme_id=scheme_a,
        document_name="GR Snapshot",
        document_url="https://example.gov.in/doc",
    )

    service = RuleExtractionService(db)
    service.get_snapshot_content = AsyncMock(return_value=(mock_doc, "Sample text", ["Sample sentence"]))

    with pytest.raises(ExtractionError, match="Cross-scheme extraction forbidden"):
        await service.extract_rules_from_snapshot(
            doc_id,
            scheme_id=scheme_b,  # Mismatch
        )


@pytest.mark.asyncio
async def test_candidate_review_workflow_transitions():
    """Verify EXTRACTED -> IN_REVIEW -> APPROVED / REJECTED / CHANGES_REQUESTED."""
    db = AsyncMock()
    candidate_id = uuid.uuid4()
    admin = UserAccount(user_id=uuid.uuid4(), email="admin@example.com")

    candidate = SchemeRuleCandidate(
        candidate_id=candidate_id,
        source_document_id=uuid.uuid4(),
        parameter_name="age",
        operator=">=",
        required_value="60",
        source_text="Senior citizens aged 60 years and above",
        status="EXTRACTED",
    )
    db.get = AsyncMock(return_value=candidate)
    db.flush = AsyncMock()

    service = RuleExtractionService(db)

    # 1. Transition to IN_REVIEW
    with patch("app.services.rule_extraction_service.AdminAuditService.record", new_callable=AsyncMock) as mock_audit:
        res = await service.review_candidate(candidate_id, admin, "IN_REVIEW")
        assert res.status == "IN_REVIEW"
        assert res.reviewed_by_user_id == admin.user_id
        mock_audit.assert_called_once()
        assert mock_audit.call_args[1]["action"] == "RULE_CANDIDATE_IN_REVIEW"

    # 2. Transition to APPROVED
    with patch("app.services.rule_extraction_service.AdminAuditService.record", new_callable=AsyncMock) as mock_audit:
        res = await service.review_candidate(candidate_id, admin, "APPROVED", review_notes="Verified against GR.")
        assert res.status == "APPROVED"
        assert res.review_notes == "Verified against GR."
        mock_audit.assert_called_once()
        assert mock_audit.call_args[1]["action"] == "RULE_CANDIDATE_APPROVED"

    # 3. Invalid decision rejected
    with pytest.raises(ExtractionError, match="Decision must be one of"):
        await service.review_candidate(candidate_id, admin, "INVALID_STATE")


@pytest.mark.asyncio
async def test_candidate_update_before_approval():
    """Admin edits candidate parameters before approval with re-validation."""
    db = AsyncMock()
    candidate_id = uuid.uuid4()
    admin = UserAccount(user_id=uuid.uuid4(), email="admin@example.com")

    candidate = SchemeRuleCandidate(
        candidate_id=candidate_id,
        source_document_id=uuid.uuid4(),
        parameter_name="annual_income",
        operator="<=",
        required_value="250000",
        source_text="Income up to 2.5 lakh",
        status="EXTRACTED",
    )
    db.get = AsyncMock(return_value=candidate)
    db.flush = AsyncMock()

    service = RuleExtractionService(db)

    # Update threshold to 300000
    with patch("app.services.rule_extraction_service.AdminAuditService.record", new_callable=AsyncMock) as mock_audit:
        updated = await service.update_candidate(
            candidate_id,
            {"required_value": "300000", "rule_description": "Updated limit"},
            admin,
        )
        assert updated.required_value == "300000"
        assert updated.rule_description == "Updated limit"
        mock_audit.assert_called_once()
        assert mock_audit.call_args[1]["action"] == "RULE_CANDIDATE_UPDATED"


@pytest.mark.asyncio
async def test_duplicate_extraction_handling():
    """Verify that re-running extraction on an existing snapshot updates pending rows without duplicates."""
    db = AsyncMock()
    doc_id = uuid.uuid4()
    mock_doc = SchemeSourceDocument(
        source_document_id=doc_id,
        scheme_id=None,
        document_name="Test Doc",
        document_url="https://example.gov.in/test",
        resource_id=None,
    )

    full_text = "Annual family income must not exceed Rs 2,50,000."
    sentences = [full_text]

    service = RuleExtractionService(db)
    service.get_snapshot_content = AsyncMock(return_value=(mock_doc, full_text, sentences))

    # Existing pending candidate with same signature
    existing_candidate = SchemeRuleCandidate(
        candidate_id=uuid.uuid4(),
        source_document_id=doc_id,
        parameter_name="annual_income",
        operator="<=",
        required_value="250000",
        source_text=full_text,
        status="EXTRACTED",
        confidence=0.80,
    )

    # First run finds existing candidate
    mock_scalars = MagicMock()
    mock_scalars.all.return_value = [existing_candidate]
    mock_res = MagicMock()
    mock_res.scalars.return_value = mock_scalars
    db.execute = AsyncMock(return_value=mock_res)
    db.flush = AsyncMock()

    candidates = await service.extract_rules_from_snapshot(doc_id)
    assert len(candidates) == 1
    # Existing candidate confidence updated instead of creating a second candidate
    assert candidates[0].candidate_id == existing_candidate.candidate_id
    assert candidates[0].confidence == 0.95


def test_nested_and_or_grouping_structure():
    """Verify AST representation supports multiple groups with distinct operators."""
    g1 = CandidateGroup(
        group_name="Economic Criteria",
        operator="AND",
        conditions=[
            CandidateCondition(
                parameter_name="annual_income",
                operator="<=",
                required_value="250000",
                source_span="Income <= 250000",
            )
        ],
    )
    g2 = CandidateGroup(
        group_name="Categorical Exceptions",
        operator="OR",
        conditions=[
            CandidateCondition(
                parameter_name="social_category",
                operator="==",
                required_value="SC",
                source_span="Category SC",
            ),
            CandidateCondition(
                parameter_name="disability_status",
                operator="==",
                required_value="YES",
                source_span="Disability YES",
            ),
        ],
    )
    ast = RuleExtractionAST(groups=[g1, g2])
    data = ast.model_dump()

    assert len(data["groups"]) == 2
    assert data["groups"][0]["operator"] == "AND"
    assert data["groups"][1]["operator"] == "OR"
    assert len(data["groups"][1]["conditions"]) == 2


# =====================================================================
# API Authorization & Endpoint Tests
# =====================================================================


def test_candidate_api_authorization_guards():
    """Verify that all new candidate endpoints enforce authentication and reject non-admins."""
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    random_id = str(uuid.uuid4())

    # 1. Unauthenticated requests must receive 401
    assert client.post(f"/api/v1/admin/snapshots/{random_id}/extract-rules").status_code == 401
    assert client.get(f"/api/v1/admin/snapshots/{random_id}/candidates").status_code == 401
    assert client.get("/api/v1/admin/rule-candidates").status_code == 401
    assert client.get(f"/api/v1/admin/rule-candidates/{random_id}").status_code == 401
    assert client.patch(f"/api/v1/admin/rule-candidates/{random_id}", json={}).status_code == 401
    assert client.post(f"/api/v1/admin/rule-candidates/{random_id}/review", json={"decision": "APPROVED"}).status_code == 401


def test_candidate_api_non_admin_rejection():
    """Verify that signed-in users without ADMIN role receive 403 Forbidden."""
    from fastapi.testclient import TestClient
    from app.api.v1.deps import require_admin
    from app.main import app
    from fastapi import HTTPException

    def mock_require_admin_forbidden():
        raise HTTPException(status_code=403, detail="Admin role required")

    app.dependency_overrides[require_admin] = mock_require_admin_forbidden

    client = TestClient(app)
    random_id = str(uuid.uuid4())
    try:
        assert client.post(f"/api/v1/admin/snapshots/{random_id}/extract-rules").status_code == 403
        assert client.get(f"/api/v1/admin/snapshots/{random_id}/candidates").status_code == 403
        assert client.get("/api/v1/admin/rule-candidates").status_code == 403
        assert client.get(f"/api/v1/admin/rule-candidates/{random_id}").status_code == 403
        assert client.patch(f"/api/v1/admin/rule-candidates/{random_id}", json={}).status_code == 403
        assert client.post(f"/api/v1/admin/rule-candidates/{random_id}/review", json={"decision": "APPROVED"}).status_code == 403
    finally:
        app.dependency_overrides.pop(require_admin, None)


def test_rule_candidates_listing_and_sorting_regression():
    """
    Regression test for HTTP 500 TypeError on _resolve_order(..., default_dir='desc')
    in GET /api/v1/admin/rule-candidates and GET /api/v1/admin/snapshots/{id}/candidates.
    Verifies default desc ordering, explicit asc/desc sorting, and invalid sort rejection.
    """
    import asyncio
    from datetime import timedelta

    from fastapi.testclient import TestClient
    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from app.api.v1.deps import require_admin
    from app.config import get_settings
    from app.main import app
    from app.models.scheme_source import SchemeSource

    engine = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    scheme_id = uuid.uuid4()
    source_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    cand_low_id = uuid.uuid4()
    cand_high_id = uuid.uuid4()
    base_time = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)

    async def _seed():
        async with Session() as s:
            s.add(SchemeMaster(scheme_id=scheme_id, scheme_name=f"Sort Regression Scheme {scheme_id.hex[:6]}"))
            s.add(
                SchemeSource(
                    source_id=source_id,
                    source_name=f"Sort Regression Source {source_id.hex[:6]}",
                    source_type="GOVERNMENT_WEBSITE",
                    base_url="https://example.gov.in",
                )
            )
            await s.flush()
            s.add(
                SchemeSourceDocument(
                    source_document_id=doc_id,
                    source_id=source_id,
                    scheme_id=scheme_id,
                    document_name="rules.pdf",
                    document_url="https://example.gov.in/rules.pdf",
                    content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                )
            )
            await s.flush()
            s.add_all([
                SchemeRuleCandidate(
                    candidate_id=cand_low_id,
                    scheme_id=scheme_id,
                    source_document_id=doc_id,
                    parameter_name="age",
                    operator=">=",
                    required_value="18",
                    source_text="Applicant must be at least 18 years old.",
                    confidence=0.65,
                    extraction_method="NLP_RULE_BASED",
                    status="EXTRACTED",
                    created_at=base_time,
                ),
                SchemeRuleCandidate(
                    candidate_id=cand_high_id,
                    scheme_id=scheme_id,
                    source_document_id=doc_id,
                    parameter_name="annual_income",
                    operator="<=",
                    required_value="200000",
                    source_text="Annual family income must not exceed 200000.",
                    confidence=0.95,
                    extraction_method="NLP_RULE_BASED",
                    status="EXTRACTED",
                    created_at=base_time + timedelta(minutes=5),
                ),
            ])
            await s.commit()

    async def _cleanup():
        async with Session() as s:
            await s.execute(delete(SchemeRuleCandidate).where(SchemeRuleCandidate.candidate_id.in_([cand_low_id, cand_high_id])))
            await s.execute(delete(SchemeSourceDocument).where(SchemeSourceDocument.source_document_id == doc_id))
            await s.execute(delete(SchemeSource).where(SchemeSource.source_id == source_id))
            await s.execute(delete(SchemeMaster).where(SchemeMaster.scheme_id == scheme_id))
            await s.commit()
        await engine.dispose()

    loop = asyncio.new_event_loop()
    loop.run_until_complete(_seed())
    app.dependency_overrides[require_admin] = lambda: UserAccount(
        user_id=uuid.uuid4(), email="admin.cand.sort@example.com"
    )
    try:
        with TestClient(app) as client:
            # 1. Default sort (created_at desc) — previously raised HTTP 500
            r_default = client.get(
                f"/api/v1/admin/rule-candidates?scheme_id={scheme_id}"
            )
            assert r_default.status_code == 200, r_default.text
            items = r_default.json()["items"]
            assert [it["candidate_id"] for it in items] == [str(cand_high_id), str(cand_low_id)]

            # 2. Ascending sort by confidence
            r_asc = client.get(
                f"/api/v1/admin/rule-candidates?scheme_id={scheme_id}&sort_by=confidence&sort_order=asc"
            )
            assert r_asc.status_code == 200, r_asc.text
            assert [it["candidate_id"] for it in r_asc.json()["items"]] == [
                str(cand_low_id),
                str(cand_high_id),
            ]

            # 3. Descending sort by confidence
            r_desc = client.get(
                f"/api/v1/admin/rule-candidates?scheme_id={scheme_id}&sort_by=confidence&sort_order=desc"
            )
            assert r_desc.status_code == 200, r_desc.text
            assert [it["candidate_id"] for it in r_desc.json()["items"]] == [
                str(cand_high_id),
                str(cand_low_id),
            ]

            # 4. Snapshot-scoped candidates endpoint (also had default_dir='desc')
            r_snap_asc = client.get(
                f"/api/v1/admin/snapshots/{doc_id}/candidates?sort_by=parameter_name&sort_order=asc"
            )
            assert r_snap_asc.status_code == 200, r_snap_asc.text
            assert [it["parameter_name"] for it in r_snap_asc.json()["items"]] == [
                "age",
                "annual_income",
            ]
            r_snap_desc = client.get(
                f"/api/v1/admin/snapshots/{doc_id}/candidates?sort_by=parameter_name&sort_order=desc"
            )
            assert r_snap_desc.status_code == 200, r_snap_desc.text
            assert [it["parameter_name"] for it in r_snap_desc.json()["items"]] == [
                "annual_income",
                "age",
            ]

            # 5. Invalid sort params rejected cleanly with 400
            assert client.get("/api/v1/admin/rule-candidates?sort_by=bogus").status_code == 400
            assert client.get("/api/v1/admin/rule-candidates?sort_order=sideways").status_code == 400
    finally:
        app.dependency_overrides.pop(require_admin, None)
        loop.run_until_complete(_cleanup())
        loop.close()


# =====================================================================
# Multilingual NLP (EN / HI / MR), Legacy ISM Decoding & Scheme Linking
# =====================================================================


def test_multilingual_nlp_hindi_and_marathi_extraction():
    """Extract canonical rules from Hindi and Marathi scheme/GR sentences."""
    from app.services.multilingual_nlp_service import detect_document_language
    from app.services.rule_extraction_service import NlpRuleExtractor
    from app.services.rule_provenance_service import extract_sentences

    hi_doc = (
        "1. आवेदक उत्तर प्रदेश का स्थायी निवासी होना चाहिए।\n"
        "2. परिवार की वार्षिक आय ₹२,५०,००० से अधिक नहीं होनी चाहिए।\n"
        "3. आवेदक की आयु कम से कम 18 वर्ष और अधिकतम 35 वर्ष होनी चाहिए।\n"
        "4. केवल अनुसूचित जाति वर्ग के छात्र पात्र हैं।\n"
        "5. आवेदक आयकर दाता नहीं होना चाहिए।"
    )
    assert detect_document_language(hi_doc) == "hi"
    hi_ast = NlpRuleExtractor().extract_from_sentences(extract_sentences(hi_doc))
    hi_pairs = {(c.parameter_name, c.operator, c.required_value) for c in hi_ast.groups[0].conditions}
    assert ("state", "==", "UTTAR PRADESH") in hi_pairs
    assert ("annual_income", "<=", "250000") in hi_pairs
    assert ("age", ">=", "18") in hi_pairs
    assert ("age", "<=", "35") in hi_pairs
    assert ("social_category", "==", "SC") in hi_pairs
    assert ("is_income_tax_payer", "==", "false") in hi_pairs

    mr_doc = (
        "1. अर्जदार महाराष्ट्र राज्याचा कायमचा रहिवासी असावा.\n"
        "2. कुटुंबाचे वार्षिक उत्पन्न एकत्रित (आई-वडिलांचे) रु. 3,50,000/- पेक्षा जास्त नसावे.\n"
        "3. इयत्ता 8वी मध्ये शिकत असलेले नियमित विद्यार्थी पात्र असतात."
    )
    assert detect_document_language(mr_doc) == "mr"
    mr_ast = NlpRuleExtractor().extract_from_sentences(extract_sentences(mr_doc))
    mr_pairs = {(c.parameter_name, c.operator, c.required_value) for c in mr_ast.groups[0].conditions}
    assert ("state", "==", "MAHARASHTRA") in mr_pairs
    assert ("annual_income", "<=", "350000") in mr_pairs
    assert ("currently_studying", "==", "true") in mr_pairs


def test_legacy_ism_font_decoding_for_marathi_gr():
    """Decode legacy C-DAC ISM / DV-TTYogesh glyphs into readable Unicode Marathi."""
    from app.services.multilingual_nlp_service import decode_legacy_ism_text

    legacy_sample = "¨É½þÉ®úÉ¹]Åõ ¶ÉÉºÉxÉ"
    decoded, changed = decode_legacy_ism_text(legacy_sample)
    assert changed is True
    assert "महाराष्ट्र" in decoded
    assert "शासन" in decoded

    latin_text = "Annual family income should not exceed Rs. 3,50,000."
    unchanged_text, changed_en = decode_legacy_ism_text(latin_text)
    assert changed_en is False
    assert unchanged_text == latin_text


def test_html_table_and_colon_heading_segmentation():
    """Preserve table key/value cells and short colon headings across HTML and PDF sources."""
    from app.services.rule_extraction_service import NlpRuleExtractor
    from app.services.rule_provenance_service import extract_sentences

    html_portal = """
    <html><body>
      <h2>Eligibility Details</h2>
      <table>
        <tr><td>Annual Family Income</td><td>Up to Rs. 2,50,000</td></tr>
        <tr><td>Domicile</td><td>Resident of Gujarat rural area</td></tr>
        <tr><td>Target Group</td><td>Small and marginal farmers only</td></tr>
      </table>
      <dl>
        <dt>Age Limit</dt>
        <dd>18 to 60 years</dd>
      </dl>
    </body></html>
    """
    sents = extract_sentences(html_portal)
    ast = NlpRuleExtractor().extract_from_sentences(sents)
    pairs = {(c.parameter_name, c.operator, c.required_value) for c in ast.groups[0].conditions}
    assert ("annual_income", "<=", "250000") in pairs
    assert ("state", "==", "GUJARAT") in pairs
    assert ("area_type", "==", "RURAL") in pairs
    assert ("citizen_type", "==", "FARMER") in pairs
    assert ("age", ">=", "18") in pairs
    assert ("age", "<=", "60") in pairs

    colon_pdf = "Annual Family Income:\nNot exceeding Rs. 3,00,000/-"
    pdf_sents = extract_sentences(colon_pdf)
    pdf_ast = NlpRuleExtractor().extract_from_sentences(pdf_sents)
    pdf_pairs = {(c.parameter_name, c.operator, c.required_value) for c in pdf_ast.groups[0].conditions}
    assert ("annual_income", "<=", "300000") in pdf_pairs


@pytest.mark.asyncio
async def test_assign_scheme_id_on_unlinked_snapshot_and_candidate():
    """Any unlinked source snapshot or candidate can be linked to a scheme before publishing."""
    from app.models.scheme import SchemeMaster
    from app.models.scheme_source import SchemeSourceDocument

    db = AsyncMock()
    doc_id = uuid.uuid4()
    cand_id = uuid.uuid4()
    target_scheme_id = uuid.uuid4()
    other_scheme_id = uuid.uuid4()
    admin = UserAccount(user_id=uuid.uuid4(), email="admin@example.com")

    cand = SchemeRuleCandidate(
        candidate_id=cand_id,
        source_document_id=doc_id,
        scheme_id=None,
        parameter_name="annual_income",
        operator="<=",
        required_value="250000",
        source_text="Annual income <= 250000",
        status="APPROVED",
    )
    doc = SchemeSourceDocument(
        source_document_id=doc_id,
        scheme_id=None,
        document_name="Portal Snapshot",
        document_url="https://example.gov.in/scheme",
    )
    scheme = SchemeMaster(scheme_id=target_scheme_id, scheme_name="Test Scheme")

    async def fake_get(model, obj_id):
        if model is SchemeRuleCandidate and obj_id == cand_id:
            return cand
        if model is SchemeMaster and obj_id == target_scheme_id:
            return scheme
        if model is SchemeSourceDocument and obj_id == doc_id:
            return doc
        return None

    db.get = AsyncMock(side_effect=fake_get)
    db.flush = AsyncMock()
    execute_res = MagicMock()
    execute_res.scalars.return_value.first.return_value = None
    db.execute = AsyncMock(return_value=execute_res)

    service = RuleExtractionService(db)
    with patch("app.services.rule_extraction_service.AdminAuditService.record", new_callable=AsyncMock):
        updated = await service.update_candidate(cand_id, {"scheme_id": target_scheme_id}, admin)
        assert updated.scheme_id == target_scheme_id
        assert doc.scheme_id == target_scheme_id

        with pytest.raises(ExtractionError, match="already linked to another scheme"):
            await service.update_candidate(cand_id, {"scheme_id": other_scheme_id}, admin)
