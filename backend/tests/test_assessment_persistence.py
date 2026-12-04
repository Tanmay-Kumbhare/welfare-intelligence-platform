"""
Unit tests for Assessment Persistence, ORM Mappings, and Hardened AST Integration.

Phase 3 Deliverables:
1. Verification of SchemeRuleVersion, SchemeMaster, and EligibilityAssessment ORM mappings.
2. Verification of rule_version_id and scheme_version_number persistence logic.
3. Verification of hardened AST dispatch (unloaded/unpublished active versions never fall back or grant eligibility).
4. Verification of malformed AST prevention under nested AND/OR trees.
5. Verification of AssessmentResponse and RecommendationItem schema serialization.
"""

import uuid
from datetime import date, datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import insert

from app.models.assessment import EligibilityAssessment
from app.models.citizen import CitizenMaster, DemographicProfile, FinancialProfile
from app.models.scheme import SchemeMaster, SchemeRuleGroup, SchemeEligibilityRule, SchemeRuleVersion
from app.repositories.assessment_repository import AssessmentRepository
from app.repositories.scheme_repository import SchemeRepository
from app.schemas.assessment import AssessmentResponse, RecommendationItem
from app.schemas.scheme import SchemeResponse
from app.services.ast_evaluator import AstEvaluator, STATUS_MALFORMED
from app.services.eligibility_engine import EligibilityEngine


# ==============================================================================
# 1. ORM Model Mapping Tests
# ==============================================================================

def test_scheme_rule_version_orm_mapping():
    """Verify SchemeRuleVersion model structure and attributes."""
    ver_id = uuid.uuid4()
    sch_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    rule_ver = SchemeRuleVersion(
        version_id=ver_id,
        scheme_id=sch_id,
        version_number=2,
        status="PUBLISHED",
        rule_tree={"logical_operator": "AND", "children": []},
        tree_hash="abc123hash",
        change_summary="Updated income threshold",
        published_at=now,
    )

    assert rule_ver.version_id == ver_id
    assert rule_ver.scheme_id == sch_id
    assert rule_ver.version_number == 2
    assert rule_ver.status == "PUBLISHED"
    assert rule_ver.tree_hash == "abc123hash"
    assert rule_ver.rule_tree["logical_operator"] == "AND"
    assert "SchemeRuleVersion" in repr(rule_ver)


def test_scheme_master_active_rule_version_mapping():
    """Verify SchemeMaster has active_rule_version_id and relationship configured."""
    active_vid = uuid.uuid4()
    scheme = SchemeMaster(
        scheme_id=uuid.uuid4(),
        scheme_name="AST Welfare Scheme",
        status="ACTIVE",
        active_rule_version_id=active_vid,
        scheme_version=3,
    )

    assert scheme.active_rule_version_id == active_vid
    assert scheme.scheme_version == 3

    # Check mapped table columns
    columns = {c.name for c in SchemeMaster.__table__.columns}
    assert "active_rule_version_id" in columns
    assert "scheme_version" in columns


def test_eligibility_assessment_orm_mapping():
    """Verify EligibilityAssessment model maps rule_version_id, scheme_version_number, etc."""
    rv_id = uuid.uuid4()
    assessment = EligibilityAssessment(
        assessment_id=uuid.uuid4(),
        citizen_id=uuid.uuid4(),
        scheme_id=uuid.uuid4(),
        eligibility_result=True,
        eligibility_status="ELIGIBLE",
        rule_version_id=rv_id,
        scheme_version_number=2,
        missing_facts=[],
        evaluation_details={"evaluation_type": "AST"},
    )

    assert assessment.rule_version_id == rv_id
    assert assessment.scheme_version_number == 2
    assert assessment.eligibility_status == "ELIGIBLE"

    columns = {c.name for c in EligibilityAssessment.__table__.columns}
    assert "rule_version_id" in columns
    assert "scheme_version_number" in columns
    assert "eligibility_status" in columns
    assert "missing_facts" in columns


# ==============================================================================
# 2. Hardened Engine AST Integration Tests
# ==============================================================================

def test_active_rule_version_id_unloaded_cannot_fall_back_to_legacy():
    """
    CRITICAL SAFETY REQUIREMENT:
    When a scheme has an active_rule_version_id configured but the relationship is None (unloaded),
    it must NEVER silently fall back to legacy rules.
    It must return NOT_ELIGIBLE with an explicit diagnostic.
    """
    engine = EligibilityEngine()
    active_vid = uuid.uuid4()

    # Scheme has active_rule_version_id set, BUT active_rule_version relationship is None
    # and legacy rule groups exist that would otherwise pass!
    scheme = SchemeMaster(
        scheme_id=uuid.uuid4(),
        scheme_name="Unloaded AST Scheme",
        active_rule_version_id=active_vid,
        active_rule_version=None,  # Unloaded / missing
        group_combining_operator="AND",
        scheme_version=1,
    )
    group = SchemeRuleGroup(group_name="Legacy Group", intra_group_operator="AND")
    rule = SchemeEligibilityRule(
        parameter_name="age",
        operator=">=",
        required_value="18",
        rule_description="Age 18+",
    )
    group.rules = [rule]
    scheme.rule_groups = [group]

    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        date_of_birth=date(1999, 1, 1),
    )

    overall, details, reason = engine.evaluate_scheme(citizen, scheme)

    # Must be NOT_ELIGIBLE (no silent fallback to legacy!)
    assert overall is False
    assert details["eligibility_status"] == "NOT_ELIGIBLE"
    assert "could not be loaded" in reason or "could not be loaded" in str(details)
    assert details["rule_version_id"] == str(active_vid)


def test_unpublished_active_rule_version_cannot_evaluate_or_grant_eligibility():
    """
    CRITICAL SAFETY REQUIREMENT:
    Only ACTIVE active_rule_version records can be evaluated as the scheme's active version.
    A ROLLED_BACK or SUPERSEDED version must not evaluate or grant eligibility.
    """
    engine = EligibilityEngine()
    active_vid = uuid.uuid4()

    rule_ver = SchemeRuleVersion(
        version_id=active_vid,
        scheme_id=uuid.uuid4(),
        version_number=1,
        status="ROLLED_BACK",  # NOT ACTIVE!
        rule_tree={
            "operator": "AND",
            "rules": [
                {"parameter_name": "age", "operator_code": ">=", "threshold_value": "18"}
            ],
        },
        tree_hash="rolled_back_hash",
    )

    scheme = SchemeMaster(
        scheme_id=rule_ver.scheme_id,
        scheme_name="Rolled-Back Version Scheme",
        active_rule_version_id=active_vid,
        active_rule_version=rule_ver,
        scheme_version=1,
    )

    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        date_of_birth=date(1999, 1, 1),
    )

    overall, details, reason = engine.evaluate_scheme(citizen, scheme)

    assert overall is False
    assert details["eligibility_status"] == "NOT_ELIGIBLE"
    assert "not ACTIVE" in reason or "not ACTIVE" in str(details)


def test_published_active_rule_version_evaluates_ast_and_sets_versions():
    """A valid ACTIVE rule version evaluates AST and records correct rule and scheme version metadata."""
    engine = EligibilityEngine()
    active_vid = uuid.uuid4()
    sch_id = uuid.uuid4()

    rule_ver = SchemeRuleVersion(
        version_id=active_vid,
        scheme_id=sch_id,
        version_number=4,
        status="ACTIVE",
        rule_tree={
            "operator": "AND",
            "rules": [
                {"parameter_name": "age", "operator_code": ">=", "threshold_value": "18"},
                {"parameter_name": "annual_income", "operator_code": "<=", "threshold_value": "200000"},
            ],
        },
        tree_hash="active_v4_hash",
    )

    scheme = SchemeMaster(
        scheme_id=sch_id,
        scheme_name="AST Welfare Scholarship",
        active_rule_version_id=active_vid,
        active_rule_version=rule_ver,
        scheme_version=4,
    )

    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        date_of_birth=date(2004, 1, 1),
        financial_profile=FinancialProfile(annual_income=150000),
    )

    overall, details, reason = engine.evaluate_scheme(citizen, scheme)
    print("DETAILS:", details, "REASON:", reason)
    assert overall is True
    assert details["eligibility_status"] == "ELIGIBLE"
    assert details["rule_version_id"] == str(active_vid)
    assert details["scheme_version"] == 4


def test_nested_or_with_malformed_branch_cannot_grant_eligibility():
    """
    CRITICAL SAFETY REQUIREMENT:
    In an OR expression, if one branch is MALFORMED, it must NOT silently grant eligibility,
    even if another branch evaluated to PASS.
    """
    evaluator = AstEvaluator()
    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        date_of_birth=date(1999, 1, 1),
    )

    # An OR node where child 1 is valid PASS, but child 2 is completely MALFORMED
    malformed_or_tree = {
        "logical_operator": "OR",
        "children": [
            {
                "parameter_name": "age",
                "operator_code": ">=",
                "threshold_value": "18",
            },
            {
                # Completely invalid node structure
                "unknown_garbage_key": 12345
            },
        ],
    }

    overall, details, reason = evaluator.evaluate_tree(
        tree=malformed_or_tree,
        citizen=citizen,
        scheme_name="Malformed Branch Scheme",
    )

    assert overall is False
    assert details["eligibility_status"] == "NOT_ELIGIBLE"
    assert "malformed" in reason.lower() or "malformed" in str(details).lower()


# ==============================================================================
# 3. Assessment Repository Upsert Query Construction Tests
# ==============================================================================

@pytest.mark.asyncio
async def test_upsert_assessment_query_contains_version_columns():
    """Verify AssessmentRepository.upsert_assessment compiles SQL containing rule_version_id and scheme_version_number."""
    mock_session = AsyncMock()
    mock_result = MagicMock()

    expected_assessment = EligibilityAssessment(
        citizen_id=uuid.uuid4(),
        scheme_id=uuid.uuid4(),
        eligibility_result=True,
        eligibility_status="ELIGIBLE",
    )
    mock_result.scalar_one.return_value = expected_assessment
    mock_session.execute.return_value = mock_result

    repo = AssessmentRepository(mock_session)
    rule_v_id = uuid.uuid4()

    await repo.upsert_assessment(
        citizen_id=expected_assessment.citizen_id,
        scheme_id=expected_assessment.scheme_id,
        eligibility_result=True,
        reason="Meets criteria",
        evaluation_details={
            "eligibility_status": "ELIGIBLE",
            "rule_version_id": str(rule_v_id),
            "scheme_version": 2,
        },
        rule_version_id=rule_v_id,
        scheme_version_number=2,
    )

    # Inspect the executed statement
    mock_session.execute.assert_called_once()
    called_stmt = mock_session.execute.call_args[0][0]

    # Compile statement to PostgreSQL dialect
    compiled = str(called_stmt.compile(dialect=postgresql.dialect()))

    assert "rule_version_id" in compiled
    assert "scheme_version_number" in compiled
    assert "ON CONFLICT" in compiled and "DO UPDATE" in compiled
    assert "uq_citizen_scheme_assessment" in compiled
    assert "rule_version_id = excluded.rule_version_id" in compiled
    assert "scheme_version_number = excluded.scheme_version_number" in compiled


@pytest.mark.asyncio
async def test_upsert_assessments_batch_query_contains_version_columns():
    """Verify AssessmentRepository.upsert_assessments (batch) compiles SQL with version columns and conflict targets."""
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    repo = AssessmentRepository(mock_session)
    c_id = uuid.uuid4()
    s_id = uuid.uuid4()
    rv_id = uuid.uuid4()

    rows = [
        {
            "citizen_id": c_id,
            "scheme_id": s_id,
            "eligibility_result": True,
            "eligibility_status": "ELIGIBLE",
            "missing_facts": [],
            "missing_documents": [],
            "confidence_score": 1.0,
            "reason": "Passed",
            "evaluation_details": {"rule_version_id": str(rv_id), "scheme_version": 3},
            "rule_version_id": rv_id,
            "scheme_version_number": 3,
        }
    ]

    await repo.upsert_assessments(rows)

    mock_session.execute.assert_called_once()
    called_stmt = mock_session.execute.call_args[0][0]
    compiled = str(called_stmt.compile(dialect=postgresql.dialect()))

    assert "rule_version_id" in compiled
    assert "scheme_version_number" in compiled
    assert "ON CONFLICT" in compiled and "DO UPDATE" in compiled
    assert "uq_citizen_scheme_assessment" in compiled
    assert "rule_version_id = excluded.rule_version_id" in compiled
    assert "scheme_version_number = excluded.scheme_version_number" in compiled


# ==============================================================================
# 4. Schema Serialization Tests
# ==============================================================================

def test_assessment_response_schema_serialization():
    """Verify AssessmentResponse validates and serializes rule_version_id and scheme_version_number."""
    rv_id = uuid.uuid4()
    ass_id = uuid.uuid4()
    cit_id = uuid.uuid4()
    sch_id = uuid.uuid4()

    response = AssessmentResponse(
        assessment_id=ass_id,
        citizen_id=cit_id,
        scheme_id=sch_id,
        eligibility_result=True,
        eligibility_status="ELIGIBLE",
        rule_version_id=rv_id,
        scheme_version_number=2,
        missing_facts=[],
        missing_critical_facts=[],
        matched_rules=["Rule 1"],
        failed_rules=[],
        unknown_rules=[],
        failed_mandatory_rules=[],
        reason="Meets requirements",
        evaluation_details={"evaluation_type": "AST"},
        assessment_date=date(2026, 11, 29),
    )

    data = response.model_dump()
    assert data["rule_version_id"] == rv_id
    assert data["scheme_version_number"] == 2
    assert data["eligibility_status"] == "ELIGIBLE"


def test_recommendation_item_schema_serialization():
    """Verify RecommendationItem validates and serializes rule_version_id and scheme_version_number."""
    rv_id = uuid.uuid4()
    sch_id = uuid.uuid4()

    scheme_resp = SchemeResponse(
        scheme_id=sch_id,
        scheme_name="Scholarship Scheme",
        status="ACTIVE",
        group_combining_operator="AND",
    )

    item = RecommendationItem(
        scheme=scheme_resp,
        eligibility_result=False,
        eligibility_status="INSUFFICIENT_INFORMATION",
        rule_version_id=rv_id,
        scheme_version_number=1,
        missing_critical_facts=["annual_income"],
        assessment_date=date(2026, 11, 29),
    )

    data = item.model_dump()
    assert data["rule_version_id"] == rv_id
    assert data["scheme_version_number"] == 1
    assert data["eligibility_status"] == "INSUFFICIENT_INFORMATION"
    assert data["missing_critical_facts"] == ["annual_income"]
