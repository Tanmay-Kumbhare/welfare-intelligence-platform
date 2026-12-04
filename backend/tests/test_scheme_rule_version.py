"""
Tests for SchemeRuleVersion and Additive Versioning Foundation (Phase 3D.1).

Covers:
1. Creating a SchemeRuleVersion instance.
2. JSONB rule_tree persistence (nested groups & conditions).
3. tree_hash persistence and integrity.
4. (scheme_id, version_number) uniqueness constraint.
5. FK integrity to scheme (foreign key enforcement).
6. Nullable candidate/publisher/approver relationships.
7. SchemeMaster.active_rule_version_id column and relationship.
8. EligibilityAssessment.rule_version_id & scheme_version_number column and relationship.
9. Existing legacy rule groups still work unchanged.
10. Controlled status check constraint ('ACTIVE', 'SUPERSEDED', 'ROLLED_BACK').
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.assessment import EligibilityAssessment
from app.models.auth import UserAccount
from app.models.citizen import CitizenMaster
from app.models.scheme import SchemeEligibilityRule, SchemeMaster, SchemeRuleGroup
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_rule_version import RULE_VERSION_STATUSES, SchemeRuleVersion
from app.models.scheme_source import SchemeSource, SchemeSourceDocument


def _hash_tree(tree: dict) -> str:
    """Deterministic SHA-256 hash of JSON-serialized rule tree."""
    canonical_json = json.dumps(tree, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


@pytest.mark.asyncio
async def test_create_scheme_rule_version_basic(db: AsyncSession):
    """SchemeRuleVersion can be persisted with valid fields and retrieved."""
    # 1. Create a test scheme
    scheme = SchemeMaster(
        scheme_name="Test Pension Scheme for Versioning",
        group_combining_operator="AND",
    )
    db.add(scheme)
    await db.flush()

    rule_tree = {
        "type": "group",
        "node_id": str(uuid.uuid4()),
        "group_name": "Root Group",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "node_id": str(uuid.uuid4()),
                "parameter_name": "age",
                "operator": ">=",
                "required_value": "60",
                "rule_description": "Age must be at least 60",
            }
        ],
    }
    tree_hash = _hash_tree(rule_tree)

    version = SchemeRuleVersion(
        scheme_id=scheme.scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree=rule_tree,
        tree_hash=tree_hash,
        change_summary="Initial version release",
    )
    db.add(version)
    await db.flush()

    # Verify retrieval
    saved = await db.get(SchemeRuleVersion, version.version_id)
    assert saved is not None
    assert saved.scheme_id == scheme.scheme_id
    assert saved.version_number == 1
    assert saved.status == "ACTIVE"
    assert saved.rule_tree["operator"] == "AND"
    assert len(saved.rule_tree["children"]) == 1
    assert saved.tree_hash == tree_hash
    assert saved.change_summary == "Initial version release"
    assert saved.published_at is not None
    assert saved.created_at is not None


@pytest.mark.asyncio
async def test_rule_tree_nested_jsonb_persistence(db: AsyncSession):
    """Deeply nested arbitrary AND/OR AST is faithfully stored and retrieved from JSONB."""
    scheme = SchemeMaster(
        scheme_name="Test Deeply Nested Scheme",
        group_combining_operator="AND",
    )
    db.add(scheme)
    await db.flush()

    # Arbitrary depth 3 tree: A AND (B OR (C AND D))
    rule_tree = {
        "type": "group",
        "node_id": "root-1",
        "operator": "AND",
        "children": [
            {
                "type": "condition",
                "node_id": "cond-A",
                "parameter_name": "annual_income",
                "operator": "<=",
                "required_value": "250000",
            },
            {
                "type": "group",
                "node_id": "group-OR",
                "operator": "OR",
                "children": [
                    {
                        "type": "condition",
                        "node_id": "cond-B",
                        "parameter_name": "state",
                        "operator": "==",
                        "required_value": "Maharashtra",
                    },
                    {
                        "type": "group",
                        "node_id": "group-inner-AND",
                        "operator": "AND",
                        "children": [
                            {
                                "type": "condition",
                                "node_id": "cond-C",
                                "parameter_name": "is_bpl_card_holder",
                                "operator": "==",
                                "required_value": "true",
                            },
                            {
                                "type": "condition",
                                "node_id": "cond-D",
                                "parameter_name": "land_holding_size",
                                "operator": "<=",
                                "required_value": "2.0",
                            },
                        ],
                    },
                ],
            },
        ],
    }

    version = SchemeRuleVersion(
        scheme_id=scheme.scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree=rule_tree,
        tree_hash=_hash_tree(rule_tree),
    )
    db.add(version)
    await db.flush()

    retrieved = await db.get(SchemeRuleVersion, version.version_id)
    assert retrieved is not None
    assert retrieved.rule_tree["children"][1]["children"][1]["children"][0]["parameter_name"] == "is_bpl_card_holder"
    assert retrieved.rule_tree["children"][1]["children"][1]["children"][1]["required_value"] == "2.0"


@pytest.mark.asyncio
async def test_version_number_uniqueness_per_scheme(db: AsyncSession):
    """Unique constraint uq_scheme_rule_version_number prevents duplicate version numbers per scheme."""
    scheme = SchemeMaster(
        scheme_name="Test Unique Version Scheme",
        group_combining_operator="AND",
    )
    db.add(scheme)
    await db.flush()

    v1 = SchemeRuleVersion(
        scheme_id=scheme.scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-1",
    )
    db.add(v1)
    await db.flush()

    # Attempt to insert another row with same scheme_id and version_number=1
    v1_dup = SchemeRuleVersion(
        scheme_id=scheme.scheme_id,
        version_number=1,
        status="SUPERSEDED",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-2",
    )
    db.add(v1_dup)

    with pytest.raises(IntegrityError):
        await db.flush()


@pytest.mark.asyncio
async def test_version_different_schemes_can_share_version_number(db: AsyncSession):
    """Two different schemes can both have version_number=1 without collision."""
    scheme1 = SchemeMaster(scheme_name="Scheme 1", group_combining_operator="AND")
    scheme2 = SchemeMaster(scheme_name="Scheme 2", group_combining_operator="AND")
    db.add_all([scheme1, scheme2])
    await db.flush()

    v1_s1 = SchemeRuleVersion(
        scheme_id=scheme1.scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-s1",
    )
    v1_s2 = SchemeRuleVersion(
        scheme_id=scheme2.scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-s2",
    )
    db.add_all([v1_s1, v1_s2])
    await db.flush()

    assert v1_s1.version_id != v1_s2.version_id


@pytest.mark.asyncio
async def test_foreign_key_scheme_enforcement(db: AsyncSession):
    """SchemeRuleVersion cannot reference a nonexistent scheme_id."""
    fake_scheme_id = uuid.uuid4()
    version = SchemeRuleVersion(
        scheme_id=fake_scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-fake",
    )
    db.add(version)

    with pytest.raises(IntegrityError):
        await db.flush()


@pytest.mark.asyncio
async def test_status_check_constraint(db: AsyncSession):
    """Status must be one of 'ACTIVE', 'SUPERSEDED', 'ROLLED_BACK'."""
    scheme = SchemeMaster(scheme_name="Test Status Scheme", group_combining_operator="AND")
    db.add(scheme)
    await db.flush()

    invalid_version = SchemeRuleVersion(
        scheme_id=scheme.scheme_id,
        version_number=1,
        status="INVALID_STATUS",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-inv",
    )
    db.add(invalid_version)

    with pytest.raises(IntegrityError):
        await db.flush()


@pytest.mark.asyncio
async def test_nullable_governance_and_candidate_relationships(db: AsyncSession):
    """Candidate, published_by, and approved_by can be linked or left null."""
    # 1. Nullable test
    scheme = SchemeMaster(scheme_name="Test Nullable Scheme", group_combining_operator="AND")
    db.add(scheme)
    await db.flush()

    v_null = SchemeRuleVersion(
        scheme_id=scheme.scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-null",
        candidate_id=None,
        published_by_user_id=None,
        approved_by_user_id=None,
    )
    db.add(v_null)
    await db.flush()
    assert v_null.candidate is None
    assert v_null.published_by is None
    assert v_null.approved_by is None

    # 2. Populated test with UserAccount
    user = UserAccount(
        email=f"admin_{uuid.uuid4().hex[:6]}@example.com",
        full_name="Admin Officer",
    )
    db.add(user)
    await db.flush()

    v_user = SchemeRuleVersion(
        scheme_id=scheme.scheme_id,
        version_number=2,
        status="SUPERSEDED",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-user",
        published_by_user_id=user.user_id,
        approved_by_user_id=user.user_id,
    )
    db.add(v_user)
    await db.flush()

    res = await db.execute(
        select(SchemeRuleVersion)
        .options(
            selectinload(SchemeRuleVersion.published_by),
            selectinload(SchemeRuleVersion.approved_by),
        )
        .where(SchemeRuleVersion.version_id == v_user.version_id)
    )
    loaded_v = res.scalar_one()
    assert loaded_v.published_by.email == user.email
    assert loaded_v.approved_by.email == user.email


@pytest.mark.asyncio
async def test_scheme_active_rule_version_relationship(db: AsyncSession):
    """SchemeMaster.active_rule_version_id correctly points to active SchemeRuleVersion."""
    scheme = SchemeMaster(scheme_name="Test Active Version Scheme", group_combining_operator="AND")
    db.add(scheme)
    await db.flush()

    v1 = SchemeRuleVersion(
        scheme_id=scheme.scheme_id,
        version_number=1,
        status="SUPERSEDED",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-v1",
    )
    v2 = SchemeRuleVersion(
        scheme_id=scheme.scheme_id,
        version_number=2,
        status="ACTIVE",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-v2",
    )
    db.add_all([v1, v2])
    await db.flush()

    # Link active version on scheme
    scheme.active_rule_version_id = v2.version_id
    scheme.scheme_version = 2
    await db.flush()

    # Re-fetch scheme with eager-loaded relationships
    res = await db.execute(
        select(SchemeMaster)
        .options(
            selectinload(SchemeMaster.active_rule_version),
            selectinload(SchemeMaster.rule_versions),
        )
        .where(SchemeMaster.scheme_id == scheme.scheme_id)
    )
    refetched = res.scalar_one()
    assert refetched.active_rule_version_id == v2.version_id
    assert refetched.active_rule_version is not None
    assert refetched.active_rule_version.version_number == 2
    assert len(refetched.rule_versions) == 2
    assert [v.version_number for v in refetched.rule_versions] == [1, 2]


@pytest.mark.asyncio
async def test_assessment_rule_version_pinning_columns(db: AsyncSession):
    """EligibilityAssessment can store and retrieve rule_version_id and scheme_version_number."""
    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="Assessment Test Citizen",
        date_of_birth=date(1990, 1, 1),
        gender="MALE",
        citizen_type="GENERAL",
    )
    scheme = SchemeMaster(scheme_name="Assessment Test Scheme", group_combining_operator="AND")
    db.add_all([citizen, scheme])
    await db.flush()

    version = SchemeRuleVersion(
        scheme_id=scheme.scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree={"type": "group", "operator": "AND", "children": []},
        tree_hash="hash-assess",
    )
    db.add(version)
    await db.flush()

    assessment = EligibilityAssessment(
        citizen_id=citizen.citizen_id,
        scheme_id=scheme.scheme_id,
        eligibility_result=True,
        eligibility_status="ELIGIBLE",
        assessment_version="v1.deterministic",
        rule_version_id=version.version_id,
        scheme_version_number=1,
    )
    db.add(assessment)
    await db.flush()

    res = await db.execute(
        select(EligibilityAssessment)
        .options(selectinload(EligibilityAssessment.rule_version))
        .where(EligibilityAssessment.assessment_id == assessment.assessment_id)
    )
    saved_assess = res.scalar_one()
    assert saved_assess.rule_version_id == version.version_id
    assert saved_assess.scheme_version_number == 1
    assert saved_assess.rule_version is not None
    assert saved_assess.rule_version.version_number == 1


@pytest.mark.asyncio
async def test_legacy_rule_groups_remain_fully_functional(db: AsyncSession):
    """Existing tbl_scheme_rule_group and tbl_scheme_eligibility_rule work unchanged alongside versioning columns."""
    scheme = SchemeMaster(
        scheme_name="Legacy Rule Coexistence Scheme",
        group_combining_operator="AND",
        active_rule_version_id=None,  # Legacy scheme has null active_rule_version_id
    )
    db.add(scheme)
    await db.flush()

    group = SchemeRuleGroup(
        scheme_id=scheme.scheme_id,
        group_name="Demographic Eligibility",
        intra_group_operator="AND",
        group_priority=1,
    )
    db.add(group)
    await db.flush()

    rule = SchemeEligibilityRule(
        scheme_id=scheme.scheme_id,
        group_id=group.group_id,
        parameter_name="age",
        operator=">=",
        required_value="18",
        rule_description="Age must be at least 18",
    )
    db.add(rule)
    await db.flush()

    # Re-fetch scheme with eager-loaded rule groups and rules
    res = await db.execute(
        select(SchemeMaster)
        .options(
            selectinload(SchemeMaster.rule_groups).selectinload(SchemeRuleGroup.rules)
        )
        .where(SchemeMaster.scheme_id == scheme.scheme_id)
    )
    refetched = res.scalar_one()
    assert refetched.active_rule_version_id is None
    assert len(refetched.rule_groups) == 1
    assert len(refetched.rule_groups[0].rules) == 1
    assert refetched.rule_groups[0].rules[0].parameter_name == "age"

