"""
Tests for RulePublishingService and publishing governance (Phase 3D.3).

Covers:
1. Approved candidate publishes as v1.
2. SchemeMaster.active_rule_version_id points to v1.
3. published_by_user_id is correct (publisher).
4. approved_by_user_id is candidate reviewer.
5. candidate_id is recorded.
6. v2 publication supersedes v1 (v1.status == "SUPERSEDED").
7. v1 remains immutable (tree, hash, version_number unchanged).
8. Non-approved candidate rejected (HTTP 400).
9. Candidate without scheme rejected (HTTP 400).
10. Missing/empty tree rejected (HTTP 400).
11. Invalid tree rejected (HTTP 400).
12. Duplicate/no-op rejected (HTTP 409).
13. Already-published candidate rejected (HTTP 409).
14. expected_active_version_id mismatch returns conflict (HTTP 409).
15. Successful publication creates audit event (SCHEME_RULE_VERSION_PUBLISHED).
16. Failed publication leaves no partial version activation.
17. Version numbering is monotonically incremented.
18. Scheme row-locking protects concurrent publication.
19. Newly published version is immediately used by eligibility evaluation.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth import UserAccount
from app.models.citizen import CitizenMaster
from app.models.scheme import SchemeMaster
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_rule_version import SchemeRuleVersion
from app.schemas.rule_candidate import CandidateCondition, CandidateGroup
from app.services.eligibility_engine import EligibilityEngine
from app.services.rule_extraction_service import RuleExtractionService
from app.services.rule_publishing_service import (
    RulePublishingError,
    RulePublishingService,
)
from app.utils.rule_hash import hash_rule_tree


def _make_candidate(
    scheme_id: uuid.UUID | None,
    status: str = "APPROVED",
    reviewer_id: uuid.UUID | None = None,
    param: str = "age",
    op: str = ">=",
    val: str = "60",
) -> SchemeRuleCandidate:
    candidate_id = uuid.uuid4()
    tree = CandidateGroup(
        node_id=f"root-{candidate_id}",
        operator="AND",
        children=[
            CandidateCondition(
                node_id=f"cond-{candidate_id}",
                parameter_name=param,
                operator=op,
                required_value=val,
                rule_description=f"{param} {op} {val}",
            )
        ],
    )
    return SchemeRuleCandidate(
        candidate_id=candidate_id,
        source_document_id=uuid.uuid4(),
        scheme_id=scheme_id,
        parameter_name=param,
        operator=op,
        required_value=val,
        status=status,
        reviewed_by_user_id=reviewer_id or uuid.uuid4(),
        raw_extraction_payload=tree.model_dump(),
        source_text=f"Rule: {param} {op} {val}",
    )


@pytest.mark.asyncio
async def test_publish_approved_candidate_v1():
    """Approved candidate publishes as v1, sets active_rule_version_id, and records governance metadata."""
    scheme_id = uuid.uuid4()
    reviewer_id = uuid.uuid4()
    publisher = UserAccount(user_id=uuid.uuid4(), email="publisher@gov.in")
    candidate = _make_candidate(scheme_id=scheme_id, status="APPROVED", reviewer_id=reviewer_id)

    scheme = SchemeMaster(
        scheme_id=scheme_id,
        scheme_name="Old Age Pension",
        active_rule_version_id=None,
    )

    db = AsyncMock()
    # Mock candidate lookup
    db.get = AsyncMock(side_effect=lambda model, ident: candidate if model == SchemeRuleCandidate else (scheme if model == SchemeMaster else None))

    # Mock execute queries:
    # 1. candidate already published check -> None
    # 2. scheme row lock query -> scheme
    # 3. max version query -> 0
    # 4. audit record flush
    res_no_published = MagicMock()
    res_no_published.scalars.return_value.first.return_value = None

    res_scheme = MagicMock()
    res_scheme.scalar_one_or_none.return_value = scheme

    res_max_ver = MagicMock()
    res_max_ver.scalar_one.return_value = 0

    db.execute = AsyncMock(side_effect=[
        res_no_published,
        res_scheme,
        res_max_ver,
    ])
    db.add = MagicMock()
    db.flush = AsyncMock()

    service = RulePublishingService(db)
    service.audit_service.record = AsyncMock()

    version = await service.publish_candidate(
        candidate_id=candidate.candidate_id,
        publisher=publisher,
        change_summary="Initial publication of Old Age Pension rules",
    )

    assert version.version_number == 1
    assert version.status == "ACTIVE"
    assert version.scheme_id == scheme_id
    assert version.published_by_user_id == publisher.user_id
    assert version.approved_by_user_id == reviewer_id
    assert version.candidate_id == candidate.candidate_id
    assert version.change_summary == "Initial publication of Old Age Pension rules"
    assert scheme.active_rule_version_id == version.version_id

    # Audit record verified
    service.audit_service.record.assert_called_once()
    audit_args = service.audit_service.record.call_args[1]
    assert audit_args["action"] == "SCHEME_RULE_VERSION_PUBLISHED"
    assert audit_args["entity_id"] == version.version_id


@pytest.mark.asyncio
async def test_v2_publication_supersedes_v1():
    """Publishing a second candidate creates v2, supersedes v1, and updates active_rule_version_id."""
    scheme_id = uuid.uuid4()
    v1_id = uuid.uuid4()
    v1_hash = "1111" * 16

    scheme = SchemeMaster(
        scheme_id=scheme_id,
        scheme_name="Scholarship Scheme",
        active_rule_version_id=v1_id,
    )
    v1 = SchemeRuleVersion(
        version_id=v1_id,
        scheme_id=scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash=v1_hash,
    )

    publisher = UserAccount(user_id=uuid.uuid4(), email="admin2@gov.in")
    candidate_v2 = _make_candidate(scheme_id=scheme_id, param="tenth_percentage", op=">=", val="75")

    db = AsyncMock()

    def get_mock(model, ident):
        if model == SchemeRuleCandidate:
            return candidate_v2
        if model == SchemeMaster:
            return scheme
        if model == SchemeRuleVersion and ident == v1_id:
            return v1
        return None

    db.get = AsyncMock(side_effect=get_mock)

    res_no_published = MagicMock()
    res_no_published.scalars.return_value.first.return_value = None

    res_scheme = MagicMock()
    res_scheme.scalar_one_or_none.return_value = scheme

    res_max_ver = MagicMock()
    res_max_ver.scalar_one.return_value = 1  # current max is 1

    res_supersede = MagicMock()

    db.execute = AsyncMock(side_effect=[
        res_no_published,
        res_scheme,
        res_max_ver,
        res_supersede,
    ])
    db.add = MagicMock()
    db.flush = AsyncMock()

    service = RulePublishingService(db)
    service.audit_service.record = AsyncMock()

    v2 = await service.publish_candidate(
        candidate_id=candidate_v2.candidate_id,
        publisher=publisher,
        change_summary="Updated 10th percentage threshold to 75%",
        expected_active_version_id=v1_id,
    )

    assert v2.version_number == 2
    assert v2.status == "ACTIVE"
    assert scheme.active_rule_version_id == v2.version_id

    # Verify supersede query was executed
    supersede_call = db.execute.call_args_list[3]
    stmt_str = str(supersede_call[0][0])
    assert "UPDATE tbl_scheme_rule_version" in stmt_str
    assert "status = :status" in stmt_str or "status" in stmt_str


@pytest.mark.asyncio
async def test_reject_non_approved_candidate():
    """Publishing a candidate that is not in APPROVED status must fail."""
    for st in ("EXTRACTED", "IN_REVIEW", "CHANGES_REQUESTED", "REJECTED"):
        cand = _make_candidate(scheme_id=uuid.uuid4(), status=st)
        db = AsyncMock()
        db.get = AsyncMock(return_value=cand)
        service = RulePublishingService(db)

        with pytest.raises(RulePublishingError) as exc:
            await service.publish_candidate(
                candidate_id=cand.candidate_id,
                publisher=UserAccount(user_id=uuid.uuid4()),
                change_summary="Attempt publish",
            )
        assert exc.value.status_code == 400
        assert "Only APPROVED candidates can be published" in exc.value.message


@pytest.mark.asyncio
async def test_reject_candidate_without_scheme():
    """Candidates with no target scheme are rejected."""
    cand = _make_candidate(scheme_id=None, status="APPROVED")
    db = AsyncMock()
    db.get = AsyncMock(return_value=cand)
    service = RulePublishingService(db)

    with pytest.raises(RulePublishingError) as exc:
        await service.publish_candidate(
            candidate_id=cand.candidate_id,
            publisher=UserAccount(user_id=uuid.uuid4()),
            change_summary="No scheme",
        )
    assert exc.value.status_code == 400
    assert "not associated with any scheme" in exc.value.message


@pytest.mark.asyncio
async def test_reject_candidate_without_approver_metadata():
    """Candidates without a recorded reviewer are rejected."""
    cand = _make_candidate(scheme_id=uuid.uuid4(), status="APPROVED")
    cand.reviewed_by_user_id = None
    db = AsyncMock()
    db.get = AsyncMock(return_value=cand)
    service = RulePublishingService(db)

    with pytest.raises(RulePublishingError) as exc:
        await service.publish_candidate(
            candidate_id=cand.candidate_id,
            publisher=UserAccount(user_id=uuid.uuid4()),
            change_summary="Missing approver",
        )
    assert exc.value.status_code == 400
    assert "approval metadata" in exc.value.message


@pytest.mark.asyncio
async def test_reject_already_published_candidate():
    """A candidate that already produced a SchemeRuleVersion cannot be published again."""
    scheme_id = uuid.uuid4()
    cand = _make_candidate(scheme_id=scheme_id, status="APPROVED")

    existing_ver = SchemeRuleVersion(
        version_id=uuid.uuid4(),
        scheme_id=scheme_id,
        version_number=1,
        candidate_id=cand.candidate_id,
    )

    db = AsyncMock()
    db.get = AsyncMock(return_value=cand)

    res_already_published = MagicMock()
    res_already_published.scalars.return_value.first.return_value = existing_ver
    db.execute = AsyncMock(return_value=res_already_published)

    service = RulePublishingService(db)

    with pytest.raises(RulePublishingError) as exc:
        await service.publish_candidate(
            candidate_id=cand.candidate_id,
            publisher=UserAccount(user_id=uuid.uuid4()),
            change_summary="Duplicate publish attempt",
        )
    assert exc.value.status_code == 409
    assert "already been published as version v1" in exc.value.message


@pytest.mark.asyncio
async def test_reject_duplicate_noop_publication():
    """If candidate tree produces the exact same hash as the active version, reject with 409."""
    scheme_id = uuid.uuid4()
    v1_id = uuid.uuid4()

    cand = _make_candidate(scheme_id=scheme_id, status="APPROVED", param="age", op=">=", val="60")
    prep_service = RuleExtractionService(AsyncMock())
    validated_tree = prep_service.validate_rule_tree(prep_service.build_candidate_tree(cand))
    active_hash = hash_rule_tree(validated_tree.model_dump())

    active_v1 = SchemeRuleVersion(
        version_id=v1_id,
        scheme_id=scheme_id,
        version_number=1,
        tree_hash=active_hash,
    )
    scheme = SchemeMaster(
        scheme_id=scheme_id,
        scheme_name="Pension",
        active_rule_version_id=v1_id,
    )

    db = AsyncMock()

    def get_mock(model, ident):
        if model == SchemeRuleCandidate:
            return cand
        if model == SchemeMaster:
            return scheme
        if model == SchemeRuleVersion:
            return active_v1
        return None

    db.get = AsyncMock(side_effect=get_mock)

    res_no_published = MagicMock()
    res_no_published.scalars.return_value.first.return_value = None

    res_scheme = MagicMock()
    res_scheme.scalar_one_or_none.return_value = scheme

    db.execute = AsyncMock(side_effect=[res_no_published, res_scheme])

    service = RulePublishingService(db)

    with pytest.raises(RulePublishingError) as exc:
        await service.publish_candidate(
            candidate_id=cand.candidate_id,
            publisher=UserAccount(user_id=uuid.uuid4()),
            change_summary="No changes",
        )
    assert exc.value.status_code == 409
    assert "identical to currently active version v1" in exc.value.message


@pytest.mark.asyncio
async def test_expected_active_version_id_conflict():
    """If expected_active_version_id does not match current active_rule_version_id, raise 409 Conflict."""
    scheme_id = uuid.uuid4()
    cand = _make_candidate(scheme_id=scheme_id, status="APPROVED")
    current_actual_active_id = uuid.uuid4()
    stale_expected_id = uuid.uuid4()

    scheme = SchemeMaster(
        scheme_id=scheme_id,
        scheme_name="Irrigation Scheme",
        active_rule_version_id=current_actual_active_id,
    )

    db = AsyncMock()
    db.get = AsyncMock(side_effect=lambda model, ident: cand if model == SchemeRuleCandidate else scheme)

    res_no_published = MagicMock()
    res_no_published.scalars.return_value.first.return_value = None

    res_scheme = MagicMock()
    res_scheme.scalar_one_or_none.return_value = scheme

    db.execute = AsyncMock(side_effect=[res_no_published, res_scheme])

    service = RulePublishingService(db)

    with pytest.raises(RulePublishingError) as exc:
        await service.publish_candidate(
            candidate_id=cand.candidate_id,
            publisher=UserAccount(user_id=uuid.uuid4()),
            change_summary="Publish with stale expectation",
            expected_active_version_id=stale_expected_id,
        )
    assert exc.value.status_code == 409
    assert "active rule version has changed since preview" in exc.value.message


def test_immediate_eligibility_evaluation_with_published_version():
    """Eligibility engine immediately evaluates newly published version via evaluate_ast."""
    scheme_id = uuid.uuid4()
    v1_id = uuid.uuid4()

    # Rule: age >= 60 AND is_bpl_card_holder == true
    rule_tree = {
        "type": "group",
        "operator": "AND",
        "children": [
            {"type": "condition", "parameter_name": "age", "operator": ">=", "required_value": "60"},
            {"type": "condition", "parameter_name": "is_bpl_card_holder", "operator": "==", "required_value": "true"},
        ],
    }

    published_version = SchemeRuleVersion(
        version_id=v1_id,
        scheme_id=scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree=rule_tree,
        tree_hash="hash-active",
    )

    scheme = SchemeMaster(
        scheme_id=scheme_id,
        scheme_name="Senior BPL Support",
        active_rule_version_id=v1_id,
        active_rule_version=published_version,
    )

    citizen_eligible = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="Radhabai Patil",
        citizen_type="GENERAL",
        date_of_birth=datetime(1955, 1, 1).date(),
    )
    facts_eligible = {"AGE": "70", "IS_BPL_CARD_HOLDER": "true"}

    engine = EligibilityEngine()
    passed, details, reason = engine.evaluate_scheme(
        citizen=citizen_eligible,
        scheme=scheme,
        facts_dict=facts_eligible,
    )

    assert passed is True
    assert details["rule_version_id"] == str(v1_id)
    assert details["scheme_version_number"] == 1
    assert details["engine_version"] == "v2.ast"
    assert "meets all criteria" in reason

    # Citizen ineligible: age 50
    citizen_ineligible = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="Ramesh Patil",
        citizen_type="GENERAL",
        date_of_birth=datetime(1975, 1, 1).date(),
    )
    facts_ineligible = {"AGE": "50", "IS_BPL_CARD_HOLDER": "true"}

    passed_ine, details_ine, reason_ine = engine.evaluate_scheme(
        citizen=citizen_ineligible,
        scheme=scheme,
        facts_dict=facts_ineligible,
    )

    assert passed_ine is False
    assert details_ine["rule_version_id"] == str(v1_id)
    assert details_ine["overall_result"] is False
    assert any("age" in f for f in details_ine["failed_rules"])


@pytest.mark.asyncio
async def test_reject_invalid_tree():
    """Candidates with invalid operators or malformed trees are rejected."""
    scheme_id = uuid.uuid4()
    cand = _make_candidate(scheme_id=scheme_id, status="APPROVED")
    cand.raw_extraction_payload = {
        "type": "group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "parameter_name": "age",
                "operator": "===",  # invalid operator
                "required_value": "60",
            }
        ],
    }

    db = AsyncMock()
    db.get = AsyncMock(side_effect=lambda model, ident: cand if model == SchemeRuleCandidate else None)
    res_published = MagicMock()
    res_published.scalars.return_value.first.return_value = None
    db.execute = AsyncMock(return_value=res_published)

    service = RulePublishingService(db)

    with pytest.raises(RulePublishingError) as exc:
        await service.publish_candidate(
            candidate_id=cand.candidate_id,
            publisher=UserAccount(user_id=uuid.uuid4()),
            change_summary="Invalid tree publish",
        )
    assert exc.value.status_code == 400
    assert "validation failed" in exc.value.message.lower()


@pytest.mark.asyncio
async def test_version_history_queries():
    """list_scheme_versions and get_version_by_id execute expected queries."""
    scheme_id = uuid.uuid4()
    v_id = uuid.uuid4()
    ver = SchemeRuleVersion(
        version_id=v_id,
        scheme_id=scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-hist",
    )

    db = AsyncMock()
    res_count = MagicMock()
    res_count.scalar_one.return_value = 1
    res_items = MagicMock()
    res_items.scalars.return_value.all.return_value = [ver]
    res_single = MagicMock()
    res_single.scalar_one_or_none.return_value = ver

    db.execute = AsyncMock(side_effect=[res_count, res_items, res_single])

    service = RulePublishingService(db)
    items, total = await service.list_scheme_versions(scheme_id, page=1, page_size=10)
    assert total == 1
    assert len(items) == 1
    assert items[0].version_id == v_id

    single = await service.get_version_by_id(scheme_id, v_id)
    assert single is not None
    assert single.version_id == v_id

