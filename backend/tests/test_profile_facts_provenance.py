"""
Tests for Phase 4: Citizen Profile Facts & Document Provenance Integration.

Covers all Phase 4 specifications:
1. Candidate fact creation from document extractions.
2. Handling null/unextracted fields gracefully (no empty/hallucinated facts).
3. Profile fact conflict detection.
4. Non-overwriting of profile data on conflict (profile values remain intact).
5. Marking conflicting fact status as PENDING_REVIEW.
6. Storing conflicting candidate value in provenance audit record.
7. Confirming fact when document matches profile (DOCUMENT_CONFIRMED).
8. Provenance audit record creation for every action.
9. Immutability of historical provenance records.
10. Eligibility engine ignoring unverified document facts.
11. Admin verification readiness (approval/rejection updates status and provenance).
12. API endpoints and ownership security (require_same_citizen enforcement).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.v1.citizens import (
    get_citizen_conflicting_facts,
    get_citizen_profile_facts,
    get_fact_provenance_history,
)
from app.api.v1.documents import integrate_document_facts_endpoint
from app.models.auth import UserAccount
from app.models.citizen import CitizenMaster
from app.models.document import CitizenDocument
from app.models.profile_fact import ProfileFact, ProfileFactProvenance
from app.models.scheme import SchemeEligibilityRule, SchemeMaster, SchemeRuleGroup
from app.services.document_provenance_service import (
    DocumentProvenanceService,
    get_fact_label,
    normalize_value_for_comparison,
    values_are_equivalent,
)
from app.services.eligibility_engine import EligibilityEngine


# ===========================================================================
# 1. Candidate Fact Creation from Document Extractions
# ===========================================================================
def test_map_document_to_candidate_facts():
    """Maps structured extraction data to standardized candidate facts."""
    doc = CitizenDocument(
        document_id=uuid.uuid4(),
        citizen_id=uuid.uuid4(),
        requirement_type="10TH_MARKSHEET",
        original_filename="10th_marksheet.pdf",
    )
    extracted_data = {
        "student_name": "KHUSHI GHUMRE",
        "date_of_birth": "31/01/2007",
        "gender": "Female",
        "percentage": 93.4,
        "roll_number": "15141389",
        "institution_name": "BRIGHT SCHOLAR KINDERGARTEN KORADI RD NAGPUR",
        "pincode": "440030",
        "district": "Nagpur",
        "state": "Maharashtra",
    }

    service = DocumentProvenanceService(db=MagicMock())
    candidates = service.map_document_to_candidate_facts(extracted_data, doc)

    codes = {c["fact_code"]: c["fact_value"] for c in candidates}
    assert codes["FULL_NAME"] == "Khushi Ghumre"
    assert codes["DATE_OF_BIRTH"] == "2007-01-31"
    assert codes["GENDER"] == "FEMALE"
    assert codes["MARKS_PERCENTAGE"] == "93.4"
    assert codes["ROLL_NUMBER"] == "15141389"
    assert "BRIGHT SCHOLAR" in codes["INSTITUTION"]
    assert codes["PINCODE"] == "440030"
    assert codes["DISTRICT"] == "NAGPUR"
    assert codes["STATE"] == "MAHARASHTRA"


# ===========================================================================
# 2. Handling Null/Empty Fields Gracefully
# ===========================================================================
def test_map_skips_null_and_empty_fields():
    """Never creates candidate profile facts for null, none, or empty values."""
    doc = CitizenDocument(
        document_id=uuid.uuid4(),
        citizen_id=uuid.uuid4(),
        requirement_type="AADHAAR_CARD",
        original_filename="aadhaar.pdf",
    )
    extracted_data = {
        "full_name": None,
        "date_of_birth": "",
        "gender": "None",
        "annual_income": None,
        "pincode": None,
        "district": "   ",
    }

    service = DocumentProvenanceService(db=MagicMock())
    candidates = service.map_document_to_candidate_facts(extracted_data, doc)
    assert len(candidates) == 0


# ===========================================================================
# 3. Value Equivalence and Normalization
# ===========================================================================
def test_value_equivalence_logic():
    """Validates type-aware semantic comparison between profile and document."""
    # Strings: case and whitespace insensitive
    assert values_are_equivalent("Aarav Patil", "aarav   patil", "STRING") is True
    assert values_are_equivalent("Aarav Patil", "Aarav Kumar Patil", "STRING") is False

    # Decimals: numeric normalization
    assert values_are_equivalent("240000", "240000.00", "DECIMAL") is True
    assert values_are_equivalent("2,40,000", "240000", "DECIMAL") is True
    assert values_are_equivalent("240000", "300000", "DECIMAL") is False

    # Dates: format normalization
    assert values_are_equivalent("2007-01-31", "31/01/2007", "DATE") is True
    assert values_are_equivalent("2007-01-31", "2007-02-01", "DATE") is False


# ===========================================================================
# 4. Integrate Facts: New Fact Creation
# ===========================================================================
@pytest.mark.asyncio
async def test_integrate_creates_new_candidate_fact():
    """Creates a new candidate ProfileFact when none existed for the citizen."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="10TH_MARKSHEET",
        original_filename="10th_marksheet.pdf",
        extracted_data={
            "student_name": "Khushi Ghumre",
            "roll_number": "15141389",
        },
    )

    # Mock DB session
    db = AsyncMock()
    db.add = MagicMock()
    # No existing open facts
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    db.execute.return_value = mock_result

    service = DocumentProvenanceService(db)
    result = await service.integrate_document_facts(doc)

    assert result["integrated_count"] == 2
    assert "FULL_NAME" in result["created_facts"]
    assert "ROLL_NUMBER" in result["created_facts"]
    assert len(result["conflicting_facts"]) == 0

    # Ensure db.add was called for ProfileFact and ProfileFactProvenance
    added_types = [type(call.args[0]).__name__ for call in db.add.call_args_list]
    assert added_types.count("ProfileFact") == 2
    assert added_types.count("ProfileFactProvenance") == 2


# ===========================================================================
# 5. Integrate Facts: Value Match (DOCUMENT_CONFIRMED)
# ===========================================================================
@pytest.mark.asyncio
async def test_integrate_confirms_matching_fact():
    """Adds a DOCUMENT_CONFIRMED provenance record without changing fact value."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()

    existing_fact = ProfileFact(
        fact_id=uuid.uuid4(),
        citizen_id=citizen_id,
        fact_code="FULL_NAME",
        fact_value="Khushi Ghumre",
        data_type="STRING",
        source="USER_INPUT",
        verified=False,
        verification_status="USER_PROVIDED",
    )
    existing_fact.provenance_records = []

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="10TH_MARKSHEET",
        original_filename="10th_marksheet.pdf",
        extracted_data={"student_name": "KHUSHI GHUMRE"},
    )

    db = AsyncMock()
    db.add = MagicMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [existing_fact]
    db.execute.return_value = mock_result

    service = DocumentProvenanceService(db)
    result = await service.integrate_document_facts(doc)

    assert result["integrated_count"] == 1
    assert "FULL_NAME" in result["confirmed_facts"]
    assert len(result["conflicting_facts"]) == 0

    # Existing fact value remains unchanged
    assert existing_fact.fact_value == "Khushi Ghumre"

    # Provenance record added with DOCUMENT_CONFIRMED
    added_prov = [call.args[0] for call in db.add.call_args_list if isinstance(call.args[0], ProfileFactProvenance)]
    assert len(added_prov) == 1
    assert added_prov[0].action_performed == "DOCUMENT_CONFIRMED"
    assert added_prov[0].source_reference == "10th_marksheet.pdf"


# ===========================================================================
# 6. Conflict Detection: Non-Overwriting & PENDING_REVIEW
# ===========================================================================
@pytest.mark.asyncio
async def test_conflict_preserves_profile_value_and_marks_pending_review():
    """
    Critical safeguard:
    When document extraction differs from profile:
    - Profile fact value is NOT overwritten.
    - Status is marked PENDING_REVIEW.
    - Provenance records previous value, new candidate value, and CONFLICT_DETECTED.
    """
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()

    # User originally entered "Khushi S Ghumre"
    existing_fact = ProfileFact(
        fact_id=uuid.uuid4(),
        citizen_id=citizen_id,
        fact_code="FULL_NAME",
        fact_value="Khushi S Ghumre",
        data_type="STRING",
        source="USER_INPUT",
        verified=False,
        verification_status="USER_PROVIDED",
    )
    existing_fact.provenance_records = []

    # Document extracted "Khushi Ghumre"
    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="10TH_MARKSHEET",
        original_filename="10th_marksheet.pdf",
        extracted_data={"student_name": "Khushi Ghumre"},
    )

    db = AsyncMock()
    db.add = MagicMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [existing_fact]
    db.execute.return_value = mock_result

    service = DocumentProvenanceService(db)
    result = await service.integrate_document_facts(doc)

    assert result["integrated_count"] == 1
    assert "FULL_NAME" in result["conflicting_facts"]

    # 1. Profile fact value MUST NOT be overwritten
    assert existing_fact.fact_value == "Khushi S Ghumre"

    # 2. Status updated to PENDING_REVIEW
    assert existing_fact.verification_status == "PENDING_REVIEW"

    # 3. Provenance record captures both values
    added_prov = [call.args[0] for call in db.add.call_args_list if isinstance(call.args[0], ProfileFactProvenance)]
    assert len(added_prov) == 1
    assert added_prov[0].action_performed == "CONFLICT_DETECTED"
    assert added_prov[0].previous_value == "Khushi S Ghumre"
    assert added_prov[0].new_value == "Khushi Ghumre"
    assert added_prov[0].verification_status == "PENDING_REVIEW"
    assert "conflicts with" in added_prov[0].reason


# ===========================================================================
# 7. Idempotency: Duplicate Integration Ignored
# ===========================================================================
@pytest.mark.asyncio
async def test_integrate_facts_is_idempotent():
    """Running integration again with the same document does not duplicate provenance."""
    citizen_id = uuid.uuid4()
    doc_id = uuid.uuid4()

    existing_fact = ProfileFact(
        fact_id=uuid.uuid4(),
        citizen_id=citizen_id,
        fact_code="FULL_NAME",
        fact_value="Khushi Ghumre",
        data_type="STRING",
        source="USER_INPUT",
        verification_status="USER_PROVIDED",
    )
    # Already has provenance for this doc_id and extracted value
    existing_prov = ProfileFactProvenance(
        provenance_id=uuid.uuid4(),
        fact_id=existing_fact.fact_id,
        document_id=doc_id,
        new_value="Khushi Ghumre",
        action_performed="DOCUMENT_CONFIRMED",
    )
    existing_fact.provenance_records = [existing_prov]

    doc = CitizenDocument(
        document_id=doc_id,
        citizen_id=citizen_id,
        requirement_type="10TH_MARKSHEET",
        original_filename="10th_marksheet.pdf",
        extracted_data={"student_name": "Khushi Ghumre"},
    )

    db = AsyncMock()
    db.add = MagicMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [existing_fact]
    db.execute.return_value = mock_result

    service = DocumentProvenanceService(db)
    result = await service.integrate_document_facts(doc)

    # No duplicate added
    assert len(db.add.call_args_list) == 0


# ===========================================================================
# 8. Scheme Eligibility Safeguard: Unverified Document Facts Ignored
# ===========================================================================
def test_eligibility_engine_ignores_unverified_document_facts():
    """
    Unverified document-extracted facts MUST NOT silently grant scheme eligibility.
    Only USER_INPUT, SYSTEM_DERIVED, or verified facts drive eligibility.
    """
    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="Test Student",
        date_of_birth=date(2007, 1, 31),
        gender="FEMALE",
    )

    # Add an UNVERIFIED document-extracted annual income of 50000
    unverified_income_fact = ProfileFact(
        fact_id=uuid.uuid4(),
        citizen_id=citizen.citizen_id,
        fact_code="ANNUAL_INCOME",
        fact_value="50000",
        data_type="DECIMAL",
        source="DOCUMENT",
        verified=False,
        verification_status="DOCUMENT_EXTRACTED",
        effective_until=None,
    )
    citizen.profile_facts = [unverified_income_fact]

    # Scheme requiring annual_income <= 100000
    scheme = SchemeMaster(
        scheme_id=uuid.uuid4(),
        scheme_name="Low Income Scholarship",
        group_combining_operator="AND",
    )
    group = SchemeRuleGroup(
        group_id=uuid.uuid4(),
        group_name="Income Criteria",
        intra_group_operator="AND",
    )
    rule = SchemeEligibilityRule(
        rule_id=uuid.uuid4(),
        parameter_name="annual_income",
        operator="<=",
        required_value="100000",
    )
    group.rules = [rule]
    scheme.rule_groups = [group]

    engine = EligibilityEngine()
    is_eligible, details, reason = engine.evaluate_scheme(citizen, scheme)

    # Must NOT be eligible because unverified document fact was ignored!
    assert is_eligible is False
    assert any(r["parameter"] == "annual_income" and r["is_missing"] is True for r in details["groups"][0]["rules"])

    # Now verify the fact
    unverified_income_fact.verified = True
    unverified_income_fact.verification_status = "VERIFIED"

    is_eligible_now, details_now, _ = engine.evaluate_scheme(citizen, scheme)
    # Now that it's verified, citizen is eligible!
    assert is_eligible_now is True


@pytest.mark.asyncio
async def test_load_all_active_facts_and_fast_path_exclude_unverified_doc_facts():
    """
    Both ProfileRepository.load_all_active_facts (facts_dict fast-path) and the
    ORM profile_facts fallback ignore unverified DOCUMENT/OCR facts while preserving
    tri-state UNKNOWN (is_missing=True) until the fact is verified.
    """
    from app.repositories.profile_repository import ProfileRepository

    citizen_id = uuid.uuid4()
    citizen = CitizenMaster(
        citizen_id=citizen_id,
        full_name="Fast Path Student",
        date_of_birth=date(2005, 5, 10),
        gender="MALE",
    )
    unverified_ocr_fact = ProfileFact(
        fact_id=uuid.uuid4(),
        citizen_id=citizen_id,
        fact_code="ANNUAL_INCOME",
        fact_value="45000",
        data_type="DECIMAL",
        source="OCR",
        verified=False,
        verification_status="DOCUMENT_EXTRACTED",
        effective_until=None,
    )
    citizen.profile_facts = [unverified_ocr_fact]

    scheme = SchemeMaster(
        scheme_id=uuid.uuid4(),
        scheme_name="Income Threshold Scholarship",
        group_combining_operator="AND",
    )
    group = SchemeRuleGroup(
        group_id=uuid.uuid4(),
        group_name="Income Criteria",
        intra_group_operator="AND",
    )
    rule = SchemeEligibilityRule(
        rule_id=uuid.uuid4(),
        parameter_name="annual_income",
        operator="<=",
        required_value="100000",
    )
    group.rules = [rule]
    scheme.rule_groups = [group]

    # Simulate SQL result of ProfileRepository.load_all_active_facts (unverified OCR filtered out in SQL)
    db_mock = AsyncMock()
    sql_res = MagicMock()
    sql_res.all.return_value = []
    db_mock.execute.return_value = sql_res

    repo = ProfileRepository(db_mock)
    with patch("app.repositories.profile_repository.cache.get", new=AsyncMock(return_value=None)), patch(
        "app.repositories.profile_repository.cache.set", new=AsyncMock()
    ):
        facts_dict = await repo.load_all_active_facts(citizen_id)

    # Confirm the SQL WHERE clause filters unverified DOCUMENT/OCR rows
    executed_stmt = db_mock.execute.call_args[0][0]
    compiled = str(executed_stmt)
    assert "source NOT IN" in compiled
    assert "verified IS true" in compiled

    engine = EligibilityEngine()
    fast_eligible, fast_details, _ = engine.evaluate_scheme(citizen, scheme, facts_dict=facts_dict)
    fallback_eligible, fallback_details, _ = engine.evaluate_scheme(citizen, scheme, facts_dict=None)

    assert fast_eligible is False
    assert fallback_eligible is False
    assert fast_details["groups"][0]["rules"][0]["is_missing"] is True
    assert fallback_details["groups"][0]["rules"][0]["is_missing"] is True

    # Once verified, facts_dict includes it and both paths match as eligible
    sql_res.all.return_value = [("ANNUAL_INCOME", "45000")]
    with patch("app.repositories.profile_repository.cache.get", new=AsyncMock(return_value=None)), patch(
        "app.repositories.profile_repository.cache.set", new=AsyncMock()
    ):
        verified_facts_dict = await repo.load_all_active_facts(citizen_id)
    unverified_ocr_fact.verified = True
    unverified_ocr_fact.verification_status = "VERIFIED"

    fast_ok, _, _ = engine.evaluate_scheme(citizen, scheme, facts_dict=verified_facts_dict)
    fallback_ok, _, _ = engine.evaluate_scheme(citizen, scheme, facts_dict=None)
    assert fast_ok is True
    assert fallback_ok is True


# ===========================================================================
# 9. Admin Verification Readiness (Phase 5 prep)
# ===========================================================================
@pytest.mark.asyncio
async def test_admin_verification_readiness():
    """Tests approval and rejection methods for Phase 5 verification readiness."""
    fact_id = uuid.uuid4()
    admin_id = uuid.uuid4()

    candidate_fact = ProfileFact(
        fact_id=fact_id,
        citizen_id=uuid.uuid4(),
        fact_code="MARKS_PERCENTAGE",
        fact_value="93.4",
        data_type="DECIMAL",
        source="DOCUMENT",
        verified=False,
        verification_status="DOCUMENT_EXTRACTED",
    )
    candidate_fact.provenance_records = []

    db = AsyncMock()
    db.add = MagicMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = candidate_fact
    db.execute.return_value = mock_result

    service = DocumentProvenanceService(db)

    # 1. Admin Approves Fact
    updated_fact = await service.admin_verify_fact(
        fact_id=fact_id,
        admin_user_id=admin_id,
        approved_value="93.4",
        reason="Marksheet verified against official board seal",
    )
    assert updated_fact.verified is True
    assert updated_fact.verification_status == "VERIFIED"
    assert updated_fact.source == "ADMIN_VERIFIED"

    added_prov = [call.args[0] for call in db.add.call_args_list if isinstance(call.args[0], ProfileFactProvenance)]
    assert any(
        p.action_performed == "ADMIN_VERIFIED"
        and p.acting_user_id == admin_id
        and p.verification_status == "VERIFIED"
        for p in added_prov
    )

    # 2. Admin Rejection
    candidate_fact.verified = False
    candidate_fact.verification_status = "DOCUMENT_EXTRACTED"
    db.add.reset_mock()

    rejected_fact = await service.admin_reject_fact(
        fact_id=fact_id,
        admin_user_id=admin_id,
        reason="Document illegible or forged",
    )
    assert rejected_fact.verified is False
    assert rejected_fact.verification_status == "REJECTED"

    added_prov_rej = [call.args[0] for call in db.add.call_args_list if isinstance(call.args[0], ProfileFactProvenance)]
    assert any(
        p.action_performed == "ADMIN_REJECTED"
        and p.acting_user_id == admin_id
        and p.verification_status == "REJECTED"
        for p in added_prov_rej
    )


# ===========================================================================
# 10. API Authorization: require_same_citizen Enforcement
# ===========================================================================
@pytest.mark.asyncio
async def test_facts_api_ownership_enforcement():
    """Ensures cross-citizen fact access is forbidden with 403."""
    user_citizen_id = uuid.uuid4()
    victim_citizen_id = uuid.uuid4()

    user = UserAccount(user_id=uuid.uuid4(), email="user@test.org")
    db = AsyncMock()

    # require_same_citizen raises 403 when citizen_id doesn't match
    with patch("app.api.v1.citizens.require_same_citizen") as mock_auth:
        mock_auth.side_effect = HTTPException(status_code=403, detail="Forbidden")

        with pytest.raises(HTTPException) as exc_info:
            await get_citizen_profile_facts(victim_citizen_id, db=db, user=user)
        assert exc_info.value.status_code == 403

        with pytest.raises(HTTPException) as exc_info:
            await get_citizen_conflicting_facts(victim_citizen_id, db=db, user=user)
        assert exc_info.value.status_code == 403

        with pytest.raises(HTTPException) as exc_info:
            await get_fact_provenance_history(victim_citizen_id, uuid.uuid4(), db=db, user=user)
        assert exc_info.value.status_code == 403


# ===========================================================================
# 11. API Endpoints: Facts, Conflicts & History Retrieval
# ===========================================================================
@pytest.mark.asyncio
async def test_facts_and_history_api_endpoints():
    """Validates responses for GET facts, GET conflicts, and GET fact history."""
    citizen_id = uuid.uuid4()
    fact_id = uuid.uuid4()
    user = UserAccount(user_id=uuid.uuid4(), email="user@test.org")
    db = AsyncMock()

    fact_obj = ProfileFact(
        fact_id=fact_id,
        citizen_id=citizen_id,
        fact_code="FULL_NAME",
        fact_value="Khushi S Ghumre",
        data_type="STRING",
        source="USER_INPUT",
        verification_status="PENDING_REVIEW",
    )
    prov = ProfileFactProvenance(
        provenance_id=uuid.uuid4(),
        fact_id=fact_id,
        source_type="DOCUMENT",
        source_reference="10th_marksheet.pdf",
        action_performed="CONFLICT_DETECTED",
        previous_value="Khushi S Ghumre",
        new_value="Khushi Ghumre",
        verification_status="PENDING_REVIEW",
    )
    fact_obj.provenance_records = [prov]

    mock_res = MagicMock()
    mock_res.scalars.return_value.all.return_value = [fact_obj]
    mock_res.all.return_value = []
    mock_res.scalar_one_or_none.return_value = fact_obj
    db.execute.return_value = mock_res

    with patch("app.api.v1.citizens.require_same_citizen", return_value=True):
        # 1. GET /citizens/{citizen_id}/facts
        facts = await get_citizen_profile_facts(citizen_id, db=db, user=user)
        assert len(facts) == 1
        assert facts[0]["fact_code"] == "FULL_NAME"
        assert facts[0]["has_conflict"] is True
        assert facts[0]["conflicting_value"] == "Khushi Ghumre"

        # 2. GET /citizens/{citizen_id}/facts/conflicts
        conflicts = await get_citizen_conflicting_facts(citizen_id, db=db, user=user)
        assert len(conflicts) == 1
        assert conflicts[0]["has_conflict"] is True

        # 3. GET /citizens/{citizen_id}/facts/{fact_id}/history
        history = await get_fact_provenance_history(citizen_id, fact_id, db=db, user=user)
        assert history["fact_id"] == str(fact_id)
        assert len(history["provenance_records"]) == 1
        assert history["provenance_records"][0]["action_performed"] == "CONFLICT_DETECTED"


@pytest.mark.asyncio
async def test_extracted_prefill_aggregator_and_compute_prefill_fallback():
    """build_extracted_prefill & compute_prefill prefill missing fields while preserving user values."""
    from types import SimpleNamespace
    from app.services.profile_sync_service import ProfileSyncService

    citizen_id = uuid.uuid4()
    docs = [
        CitizenDocument(
            document_id=uuid.uuid4(),
            citizen_id=citizen_id,
            requirement_type="INCOME_CERTIFICATE",
            detected_type="INCOME_CERTIFICATE",
            original_filename="income.pdf",
            content_type="application/pdf",
            file_size=100,
            validation_status="VALID",
            extraction_status="COMPLETED",
            extracted_data={
                "applicant_name": "शिवकुमार मारोतराव घुमरे",
                "annual_income": 80000.0,
                "district": "नागपूर",
                "taluka": "कामठी",
            },
        ),
        CitizenDocument(
            document_id=uuid.uuid4(),
            citizen_id=citizen_id,
            requirement_type="ADDRESS_PROOF",
            detected_type="DOMICILE_CERTIFICATE",
            original_filename="Domicile.pdf",
            content_type="application/pdf",
            file_size=100,
            validation_status="VALID",
            extraction_status="COMPLETED",
            extracted_data={
                "full_name": "Khushi Shivkumar Ghumre",
                "date_of_birth": "2007-01-31",
                "district": "Nagpur",
                "taluka": "Kamptee",
                "state": "Maharashtra",
            },
        ),
        CitizenDocument(
            document_id=uuid.uuid4(),
            citizen_id=citizen_id,
            requirement_type="12TH_MARKSHEET",
            detected_type="12TH_MARKSHEET",
            original_filename="12th.pdf",
            content_type="application/pdf",
            file_size=100,
            validation_status="VALID",
            extraction_status="COMPLETED",
            extracted_data={
                "student_name": "Ghumre Khushi Shivkumar",
                "institution_name": "NAGPUR DIVISIONAL BOARD",
                "examination_name": "HIGHER SECONDARY CERTIFICATE EXAMINATION",
                "examination_year": 2024,
                "percentage": 84.83,
            },
        ),
    ]

    db = AsyncMock()
    mock_res = MagicMock()
    mock_res.scalars.return_value.all.return_value = docs
    db.execute.return_value = mock_res

    prov = DocumentProvenanceService(db)
    bundle = await prov.build_extracted_prefill(citizen_id)

    # Income applicant name should NOT overwrite citizen's Domicile full_name
    assert bundle["profile"]["full_name"] == "Khushi Shivkumar Ghumre"
    assert bundle["profile"]["annual_income"] == 80000
    assert bundle["profile"]["district"] == "Nagpur"
    assert bundle["profile"]["village_city"] == "Kamptee"
    assert bundle["profile"]["state"] == "Maharashtra"
    assert bundle["form_fields"]["marks_percentage"] == 84.83
    assert bundle["form_fields"]["has_income_certificate"] is True
    assert bundle["form_fields"]["has_domicile_certificate"] is True
    assert len(bundle["education_records"]) == 1
    assert bundle["education_records"][0]["level"] == "12TH_HSC"
    assert bundle["education_records"][0]["details"]["board"] == "MAHARASHTRA_STATE_BOARD"

    # Verify ProfileSyncService.compute_prefill preserves saved profile values and fills missing ones
    sync = ProfileSyncService(db)
    fake_citizen = SimpleNamespace(
        citizen_id=citizen_id,
        full_name="Khushi Shivkumar Ghumre",
        date_of_birth="2007-01-31",
        gender="FEMALE",
        mobile_number="9999999999",
        email_id="k@test.com",
        citizen_type="GENERAL",
        demographic_profile=SimpleNamespace(social_category="OBC"),
        financial_profile=SimpleNamespace(annual_income=None),
        location_profile=SimpleNamespace(district="Pune", state=None, village_city=None, pincode=None),
        education_records=[],
    )
    sync._load_citizen_full = AsyncMock(return_value=fake_citizen)
    questions = [
        SimpleNamespace(question_code="DISTRICT", profile_field="district"),
        SimpleNamespace(question_code="ANNUAL_INCOME", profile_field="annual_income"),
        SimpleNamespace(question_code="STATE", profile_field="state"),
        SimpleNamespace(question_code="MARKS_PERCENTAGE", profile_field="marks_percentage"),
        SimpleNamespace(question_code="HAS_INCOME_CERTIFICATE", profile_field="has_income_certificate"),
    ]
    prefill = await sync.compute_prefill(citizen_id, questions)
    assert prefill["values"]["DISTRICT"] == "Pune"  # user profile value preserved
    assert prefill["values"]["ANNUAL_INCOME"] == 80000  # filled from extracted Income Certificate
    assert prefill["values"]["STATE"] == "Maharashtra"
    assert prefill["values"]["MARKS_PERCENTAGE"] == 84.83
    assert prefill["values"]["HAS_INCOME_CERTIFICATE"] is True
    assert "ANNUAL_INCOME" in prefill["extracted_prefilled_codes"]


@pytest.mark.asyncio
async def test_admin_verify_existing_value_resolves_conflict_preserving_history():
    """
    When an admin verifies the citizen's existing profile value after a conflicting
    document extraction, the conflict must be marked resolved (has_conflict=False),
    excluded from get_conflicting_facts(), and preserve complete audit provenance.
    """
    citizen_id = uuid.uuid4()
    fact_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    admin_id = uuid.uuid4()

    t1 = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 7, 10, 5, tzinfo=timezone.utc)

    fact = ProfileFact(
        fact_id=fact_id,
        citizen_id=citizen_id,
        fact_code="FULL_NAME",
        fact_value="Khushi S Ghumre",
        data_type="STRING",
        source="USER_INPUT",
        verified=False,
        verification_status="PENDING_REVIEW",
    )
    conflict_prov = ProfileFactProvenance(
        provenance_id=uuid.uuid4(),
        fact_id=fact_id,
        source_type="DOCUMENT",
        source_reference="10th_marksheet.pdf",
        document_id=doc_id,
        previous_value="Khushi S Ghumre",
        new_value="Khushi Ghumre",
        action_performed="CONFLICT_DETECTED",
        verification_status="PENDING_REVIEW",
        created_at=t1,
    )
    fact.provenance_records = [conflict_prov]

    db = AsyncMock()
    db.add = MagicMock()

    facts_result = MagicMock()
    facts_result.scalars.return_value.all.return_value = [fact]
    docs_result = MagicMock()
    docs_result.all.return_value = [(doc_id, "10th_marksheet.pdf")]
    single_result = MagicMock()
    single_result.scalar_one_or_none.return_value = fact

    service = DocumentProvenanceService(db)

    # 1. Before admin review: conflict is active
    db.execute.side_effect = [facts_result, docs_result, facts_result, docs_result]
    before_facts = await service.get_citizen_facts_with_provenance(citizen_id)
    assert len(before_facts) == 1
    assert before_facts[0]["has_conflict"] is True
    assert before_facts[0]["conflicting_value"] == "Khushi Ghumre"
    before_conflicts = await service.get_conflicting_facts(citizen_id)
    assert len(before_conflicts) == 1

    # 2. Admin approves existing profile value (leaving fact_value != conflict_prov.new_value)
    def _capture_add(obj):
        if isinstance(obj, ProfileFactProvenance):
            if obj.created_at is None:
                obj.created_at = t2
            fact.provenance_records.append(obj)

    db.add.side_effect = _capture_add
    db.execute.side_effect = [single_result]
    verified_fact = await service.admin_verify_fact(
        fact_id=fact_id,
        admin_user_id=admin_id,
        approved_value="Khushi S Ghumre",
        reason="Verified middle initial matches citizen ID",
    )
    assert verified_fact.verified is True
    assert verified_fact.verification_status == "VERIFIED"
    assert verified_fact.fact_value == "Khushi S Ghumre"

    # 3. After verification: active conflict cleared, history preserved
    db.execute.side_effect = [facts_result, docs_result, facts_result, docs_result, single_result, docs_result]
    after_facts = await service.get_citizen_facts_with_provenance(citizen_id)
    assert len(after_facts) == 1
    assert after_facts[0]["has_conflict"] is False
    assert after_facts[0]["conflicting_value"] is None
    assert after_facts[0]["verification_status"] == "VERIFIED"
    assert after_facts[0]["verified"] is True

    after_conflicts = await service.get_conflicting_facts(citizen_id)
    assert after_conflicts == []

    history = await service.get_fact_history(fact_id, citizen_id)
    assert [r["action_performed"] for r in history["provenance_records"]] == [
        "CONFLICT_DETECTED",
        "ADMIN_VERIFIED",
    ]


@pytest.mark.asyncio
async def test_subsequent_conflict_after_verification_still_surfaces():
    """
    If a new conflicting document arrives AFTER an earlier ADMIN_VERIFIED resolution,
    the newer conflict still surfaces while the authoritative verified value stays intact.
    """
    citizen_id = uuid.uuid4()
    fact_id = uuid.uuid4()
    old_doc_id = uuid.uuid4()
    new_doc_id = uuid.uuid4()

    t1 = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 7, 10, 5, tzinfo=timezone.utc)
    t3 = datetime(2026, 12, 7, 10, 10, tzinfo=timezone.utc)

    fact = ProfileFact(
        fact_id=fact_id,
        citizen_id=citizen_id,
        fact_code="ANNUAL_INCOME",
        fact_value="80000",
        data_type="DECIMAL",
        source="ADMIN_VERIFIED",
        verified=True,
        verification_status="VERIFIED",
    )
    fact.provenance_records = [
        ProfileFactProvenance(
            provenance_id=uuid.uuid4(),
            fact_id=fact_id,
            source_type="DOCUMENT",
            document_id=old_doc_id,
            previous_value="80000",
            new_value="95000",
            action_performed="CONFLICT_DETECTED",
            verification_status="PENDING_REVIEW",
            created_at=t1,
        ),
        ProfileFactProvenance(
            provenance_id=uuid.uuid4(),
            fact_id=fact_id,
            source_type="ADMIN_VERIFIED",
            source_reference="ADMIN_REVIEW",
            previous_value="80000",
            new_value="80000",
            action_performed="ADMIN_VERIFIED",
            verification_status="VERIFIED",
            created_at=t2,
        ),
        ProfileFactProvenance(
            provenance_id=uuid.uuid4(),
            fact_id=fact_id,
            source_type="DOCUMENT",
            source_reference="newer_income_cert.pdf",
            document_id=new_doc_id,
            previous_value="80000",
            new_value="120000",
            action_performed="CONFLICT_DETECTED",
            verification_status="PENDING_REVIEW",
            created_at=t3,
        ),
    ]

    db = AsyncMock()
    facts_result = MagicMock()
    facts_result.scalars.return_value.all.return_value = [fact]
    docs_result = MagicMock()
    docs_result.all.return_value = [(old_doc_id, "old.pdf"), (new_doc_id, "newer_income_cert.pdf")]
    db.execute.side_effect = [facts_result, docs_result]

    service = DocumentProvenanceService(db)
    facts = await service.get_citizen_facts_with_provenance(citizen_id)
    assert len(facts) == 1
    assert facts[0]["has_conflict"] is True
    assert facts[0]["conflicting_value"] == "120000"
    assert facts[0]["fact_value"] == "80000"


