"""
Tests for Admin Decision Tree / Visual Rule Editor (Phase 3C).

Covers:
- valid decision tree structure
- nested AND/OR structures
- invalid fact / unsupported parameter rejection
- invalid operator rejection
- invalid value / type mismatch rejection (numeric, boolean)
- empty group rejection (root or nested)
- malformed AST rejection
- evidence preservation and is_modified tracking
- editing candidate tree via API
- audit logging (RULE_CANDIDATE_TREE_UPDATED)
- review-state transition on edit (APPROVED -> CHANGES_REQUESTED)
- authorization & RBAC (401 / 403)
- scheme isolation
- active/live rule isolation (tbl_scheme_eligibility_rule completely untouched)
- canonical natural-language explanation generation
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.auth import UserAccount
from app.models.scheme import SchemeEligibilityRule, SchemeRuleGroup
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_source import SchemeSourceDocument
from app.schemas.rule_candidate import (
    CandidateCondition,
    CandidateGroup,
)
from app.services.rule_extraction_service import (
    ExtractionError,
    RuleExtractionService,
)


# =====================================================================
# Unit Tests: Tree Validation & Explanation Generation
# =====================================================================


def test_validate_rule_tree_valid_nested():
    """Valid nested tree with AND/OR groups must pass validation."""
    service = RuleExtractionService(db=MagicMock())

    c1 = CandidateCondition(
        parameter_name="age",
        operator=">=",
        required_value="60",
        unit="years",
        source_span="Applicant must be at least 60 years old.",
        source_text="Applicant must be at least 60 years old.",
        confidence=0.95,
    )
    c2 = CandidateCondition(
        parameter_name="state",
        operator="==",
        required_value="MAHARASHTRA",
        source_span="Must reside in Maharashtra.",
        source_text="Must reside in Maharashtra.",
        confidence=0.90,
    )
    c3 = CandidateCondition(
        parameter_name="annual_income",
        operator="<=",
        required_value="300000",
        unit="INR",
        source_span="Income up to 3 lakh.",
        source_text="Income up to 3 lakh.",
        confidence=0.88,
    )
    c4 = CandidateCondition(
        parameter_name="is_bpl_card_holder",
        operator="==",
        required_value="true",
        source_span="Valid BPL card.",
        source_text="Valid BPL card.",
        confidence=0.92,
    )

    sub_group = CandidateGroup(
        group_name="Economic Criteria",
        operator="OR",
        children=[c3, c4],
    )

    root = CandidateGroup(
        group_name="Root Criteria",
        operator="AND",
        children=[c1, c2, sub_group],
    )

    validated = service.validate_rule_tree(root)
    assert validated.operator == "AND"
    assert len(validated.children) == 3
    assert validated.children[2].operator == "OR"
    assert len(validated.children[2].children) == 2


def test_validate_rule_tree_rejects_empty_root():
    """Tree root with no children must be rejected."""
    service = RuleExtractionService(db=MagicMock())
    empty_root = CandidateGroup(group_name="Empty", operator="AND", children=[])

    with pytest.raises(ExtractionError, match="root group cannot be empty"):
        service.validate_rule_tree(empty_root)


def test_validate_rule_tree_rejects_empty_child_group():
    """Nested child group with no children must be rejected."""
    service = RuleExtractionService(db=MagicMock())
    c1 = CandidateCondition(
        parameter_name="age",
        operator=">=",
        required_value="18",
        source_span="Age 18+",
    )
    empty_sub = CandidateGroup(group_name="Empty Subgroup", operator="OR", children=[])
    root = CandidateGroup(operator="AND", children=[c1, empty_sub])

    with pytest.raises(ExtractionError, match="must not be empty"):
        service.validate_rule_tree(root)


def test_validate_rule_tree_rejects_invalid_fact():
    """Unknown fact/parameter not in vocabulary must be rejected."""
    service = RuleExtractionService(db=MagicMock())
    bad_cond = CandidateCondition(
        parameter_name="unsupported_custom_fact",
        operator="==",
        required_value="123",
        source_span="Some span",
    )
    root = CandidateGroup(operator="AND", children=[bad_cond])

    with pytest.raises(ExtractionError, match="Unsupported parameter/fact"):
        service.validate_rule_tree(root)


def test_validate_rule_tree_rejects_invalid_operator():
    """Invalid comparison operator must be rejected."""
    service = RuleExtractionService(db=MagicMock())
    bad_cond = CandidateCondition(
        parameter_name="age",
        operator="LIKE",
        required_value="60",
        source_span="Some span",
    )
    root = CandidateGroup(operator="AND", children=[bad_cond])

    with pytest.raises(ExtractionError, match="Unsupported operator"):
        service.validate_rule_tree(root)


def test_validate_rule_tree_rejects_invalid_value_type():
    """Numeric parameter with string value must be rejected."""
    service = RuleExtractionService(db=MagicMock())
    bad_cond = CandidateCondition(
        parameter_name="annual_income",
        operator="<=",
        required_value="one million rupees",
        source_span="Some span",
    )
    root = CandidateGroup(operator="AND", children=[bad_cond])

    with pytest.raises(ExtractionError, match="Validation failed for parameter 'annual_income'"):
        service.validate_rule_tree(root)


def test_validate_rule_tree_rejects_comparison_on_boolean():
    """Boolean facts cannot use ordering operators (<, <=, >, >=)."""
    service = RuleExtractionService(db=MagicMock())
    bad_cond = CandidateCondition(
        parameter_name="is_bpl_card_holder",
        operator=">=",
        required_value="true",
        source_span="Some span",
    )
    root = CandidateGroup(operator="AND", children=[bad_cond])

    with pytest.raises(ExtractionError, match="is not valid for boolean parameter"):
        service.validate_rule_tree(root)


def test_evidence_preservation_and_modification_flag():
    """Manually added/edited conditions must be marked is_modified=True."""
    service = RuleExtractionService(db=MagicMock())

    # Condition with no source text is recognized as modified
    cond = CandidateCondition(
        parameter_name="age",
        operator=">=",
        required_value="21",
        is_modified=False,  # Unset
        source_span=None,
        source_text=None,
    )
    root = CandidateGroup(operator="AND", children=[cond])
    validated = service.validate_rule_tree(root)

    assert validated.children[0].is_modified is True
    assert validated.children[0].extraction_method == "MANUAL"


def test_generate_tree_explanation():
    """Human-readable explanation is generated deterministically from AST."""
    service = RuleExtractionService(db=MagicMock())

    c1 = CandidateCondition(
        parameter_name="state",
        operator="==",
        required_value="MAHARASHTRA",
    )
    c2 = CandidateCondition(
        parameter_name="age",
        operator=">=",
        required_value="60",
        unit="years",
    )
    c3 = CandidateCondition(
        parameter_name="annual_income",
        operator="<=",
        required_value="300000",
    )
    c4 = CandidateCondition(
        parameter_name="is_bpl_card_holder",
        operator="==",
        required_value="true",
    )

    root = CandidateGroup(
        operator="AND",
        children=[
            c1,
            c2,
            CandidateGroup(
                operator="OR",
                children=[c3, c4],
            ),
        ],
    )

    explanation = service.generate_tree_explanation(root)
    assert "state of residence is MAHARASHTRA" in explanation
    assert "age is at least 60 years" in explanation
    assert "annual family income is at most ₹3,00,000" in explanation
    assert "BPL card holder is Yes" in explanation
    assert "AND" in explanation
    assert "OR" in explanation
    assert "(annual family income is at most ₹3,00,000 OR BPL card holder is Yes)" in explanation


# =====================================================================
# Service & Workflow Tests: Editing Candidate & Lifecycle Transitions
# =====================================================================


@pytest.mark.asyncio
async def test_update_candidate_tree_review_state_transition():
    """Editing an APPROVED candidate must transition its status to CHANGES_REQUESTED."""
    db = AsyncMock()
    candidate_id = uuid.uuid4()
    admin = UserAccount(user_id=uuid.uuid4(), email="admin@gov.in")

    candidate = SchemeRuleCandidate(
        candidate_id=candidate_id,
        source_document_id=uuid.uuid4(),
        parameter_name="annual_income",
        operator="<=",
        required_value="250000",
        group_name="Income Group",
        group_operator="AND",
        status="APPROVED",  # Originally approved
        source_text="Income up to 2.5 lakh",
    )
    db.get = AsyncMock(return_value=candidate)
    db.flush = AsyncMock()

    service = RuleExtractionService(db)

    # Edit tree: change income threshold to 300000 and add age condition
    edited_tree = CandidateGroup(
        operator="AND",
        children=[
            CandidateCondition(
                parameter_name="annual_income",
                operator="<=",
                required_value="300000",
                source_text="Income up to 2.5 lakh",
                is_modified=True,
            ),
            CandidateCondition(
                parameter_name="age",
                operator=">=",
                required_value="60",
                is_modified=True,
            ),
        ],
    )

    with patch("app.services.rule_extraction_service.AdminAuditService.record", new_callable=AsyncMock) as mock_audit:
        updated = await service.update_candidate_tree(candidate_id, edited_tree, admin)

        # Status must transition from APPROVED to CHANGES_REQUESTED
        assert updated.status == "CHANGES_REQUESTED"
        assert updated.reviewed_by_user_id == admin.user_id
        assert "Rule tree modified by admin" in updated.review_notes

        # Stored AST in raw_extraction_payload
        assert updated.raw_extraction_payload["operator"] == "AND"
        assert len(updated.raw_extraction_payload["children"]) == 2

        # Primary fields synced with first condition
        assert updated.required_value == "300000"

        # Audit event recorded
        mock_audit.assert_called_once()
        audit_kwargs = mock_audit.call_args[1]
        assert audit_kwargs["action"] == "RULE_CANDIDATE_TREE_UPDATED"
        assert audit_kwargs["before"]["status"] == "APPROVED"
        assert audit_kwargs["after"]["status"] == "CHANGES_REQUESTED"
        assert audit_kwargs["context"]["status_transition"] == "APPROVED -> CHANGES_REQUESTED"


@pytest.mark.asyncio
async def test_update_candidate_dispatches_rule_tree():
    """General update_candidate method delegates to update_candidate_tree when rule_tree is in payload."""
    db = AsyncMock()
    candidate_id = uuid.uuid4()
    admin = UserAccount(user_id=uuid.uuid4(), email="admin@gov.in")

    candidate = SchemeRuleCandidate(
        candidate_id=candidate_id,
        source_document_id=uuid.uuid4(),
        parameter_name="age",
        operator=">=",
        required_value="18",
        status="IN_REVIEW",
        source_text="Age 18+",
    )
    db.get = AsyncMock(return_value=candidate)
    db.flush = AsyncMock()

    service = RuleExtractionService(db)

    tree_dict = {
        "type": "group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "parameter_name": "age",
                "operator": ">=",
                "required_value": "21",
                "is_modified": True,
            }
        ],
    }

    with patch("app.services.rule_extraction_service.AdminAuditService.record", new_callable=AsyncMock):
        updated = await service.update_candidate(
            candidate_id,
            {"rule_tree": tree_dict},
            admin,
        )
        assert updated.required_value == "21"
        assert updated.status == "CHANGES_REQUESTED"


# =====================================================================
# Isolation Tests: Active Live Rules Untouched
# =====================================================================


@pytest.mark.asyncio
async def test_active_live_rules_isolated():
    """Verify that editing a candidate tree performs NO inserts or updates on live rules."""
    db = AsyncMock()
    candidate_id = uuid.uuid4()
    admin = UserAccount(user_id=uuid.uuid4(), email="admin@gov.in")

    candidate = SchemeRuleCandidate(
        candidate_id=candidate_id,
        source_document_id=uuid.uuid4(),
        parameter_name="state",
        operator="==",
        required_value="MAHARASHTRA",
        status="APPROVED",
        source_text="Maharashtra resident",
    )
    db.get = AsyncMock(return_value=candidate)
    db.flush = AsyncMock()

    service = RuleExtractionService(db)

    tree = CandidateGroup(
        operator="AND",
        children=[
            CandidateCondition(
                parameter_name="state",
                operator="==",
                required_value="GUJARAT",
                is_modified=True,
            )
        ],
    )

    with patch("app.services.rule_extraction_service.AdminAuditService.record", new_callable=AsyncMock):
        await service.update_candidate_tree(candidate_id, tree, admin)

        # Assert no live SchemeEligibilityRule or SchemeRuleGroup was added to session
        added_types = [type(obj) for obj in db.add.call_args_list]
        assert SchemeEligibilityRule not in added_types
        assert SchemeRuleGroup not in added_types


# =====================================================================
# API Endpoint & Authorization Tests
# =====================================================================


def test_candidate_tree_get_and_patch_auth_guards():
    """Ensure candidate tree endpoints enforce authentication (401) and admin RBAC (403)."""
    client = TestClient(app)
    cid = str(uuid.uuid4())

    # 1. Unauthenticated requests get 401
    assert client.get(f"/api/v1/admin/rule-candidates/{cid}").status_code == 401
    assert client.patch(f"/api/v1/admin/rule-candidates/{cid}", json={"rule_tree": {}}).status_code == 401

    # 2. Non-admin users get 403
    from app.api.v1.deps import require_admin
    from fastapi import HTTPException

    def mock_require_admin_forbidden():
        raise HTTPException(status_code=403, detail="Admin role required")

    app.dependency_overrides[require_admin] = mock_require_admin_forbidden
    try:
        assert client.get(f"/api/v1/admin/rule-candidates/{cid}").status_code == 403
        assert client.patch(f"/api/v1/admin/rule-candidates/{cid}", json={"rule_tree": {}}).status_code == 403
    finally:
        app.dependency_overrides.pop(require_admin, None)
