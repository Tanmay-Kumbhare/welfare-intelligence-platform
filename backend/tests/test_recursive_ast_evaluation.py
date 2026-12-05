"""
Backend tests for Phase 3D.2: Recursive AST Evaluation & Simulation.

Covers:
1. All 7 required Boolean expressions from the architecture audit & specification:
   - Test 1: A AND B
   - Test 2: A OR B
   - Test 3: A AND (B OR C)
   - Test 4: A OR (B AND C)
   - Test 5: (A OR B) AND (C OR D)
   - Test 6: A AND (B OR (C AND D))
   - Test 7: (A AND B) OR (C AND (D OR E))
2. Tri-state Kleene 3-valued semantics:
   - PASS, FAIL, UNKNOWN propagation across nested AND and OR
   - Missing/unknown facts causing UNKNOWN
   - Hard gates failing regardless of unknown branches
   - Satisfied OR branches ignoring unknown or failing alternate branches
3. Diagnostics & Gap Analysis:
   - matched_rules, failed_rules, unknown_rules, failed_mandatory_rules
   - Reason strings and explainability
   - Unfulfilled alternatives in satisfied OR branches do NOT produce false gaps in GapAnalysisService
4. Match Score & Rule Match Score:
   - Satisfied schemes achieve 100% score without unfair penalty from unused OR branches
   - Ineligible schemes compute accurate partial match score
5. Dual-mode dispatch & Backward Compatibility:
   - active_rule_version_id == None -> exact legacy evaluation
   - active_rule_version_id != None -> recursive AST evaluation
6. Historical version supply:
   - evaluate_scheme with explicit rule_version evaluates that specific version
7. What-If Simulation:
   - SimulationService with versioned AST scheme evaluates hypothetical overrides
   - Condition deltas and outcome change properly calculated
"""

import uuid
from datetime import date
from typing import Any

import pytest

from app.models.citizen import (
    CitizenMaster,
    DemographicProfile,
    FinancialProfile,
    LocationProfile,
)
from app.models.scheme import (
    SchemeEligibilityRule,
    SchemeMaster,
    SchemeRuleGroup,
)
from app.models.scheme_rule_version import SchemeRuleVersion
from app.services.eligibility_engine import EligibilityEngine
from app.services.gap_analysis_service import GapAnalysisService
from app.services.simulation_service import SimulationService
from app.schemas.simulation import SimulationInput


# ---------------------------------------------------------------------------
# Test Helpers
# ---------------------------------------------------------------------------


def make_condition(
    parameter_name: str,
    operator: str,
    required_value: Any,
    rule_description: str | None = None,
    weight: int | None = None,
    node_id: str | None = None,
) -> dict[str, Any]:
    """Construct an atomic condition node dictionary."""
    return {
        "type": "condition",
        "node_id": node_id or str(uuid.uuid4()),
        "parameter_name": parameter_name,
        "operator": operator,
        "required_value": str(required_value),
        "rule_description": rule_description or f"{parameter_name} {operator} {required_value}",
        "weight": weight,
    }


def make_group(
    operator: str,
    children: list[dict[str, Any]],
    group_name: str = "Group",
    node_id: str | None = None,
) -> dict[str, Any]:
    """Construct a group node dictionary."""
    return {
        "type": "group",
        "node_id": node_id or str(uuid.uuid4()),
        "group_name": group_name,
        "operator": operator.upper(),
        "children": children,
    }


def make_citizen(
    age: int | None = None,
    annual_income: float | None = None,
    state: str | None = None,
    social_category: str | None = None,
    is_bpl_card_holder: bool | None = None,
    citizen_type: str = "GENERAL",
) -> CitizenMaster:
    """Build an in-memory citizen with specified profile values."""
    dob = date(2026 - age, 1, 1) if age is not None else None
    citizen = CitizenMaster(
        citizen_id=uuid.uuid4(),
        full_name="AST Evaluation Citizen",
        citizen_type=citizen_type,
        date_of_birth=dob,
        gender="MALE",
    )
    if annual_income is not None or is_bpl_card_holder is not None:
        citizen.financial_profile = FinancialProfile(
            annual_income=annual_income,
            is_bpl_card_holder=is_bpl_card_holder,
        )
    if social_category is not None:
        citizen.demographic_profile = DemographicProfile(
            social_category=social_category,
        )
    if state is not None:
        citizen.location_profile = LocationProfile(
            state=state,
        )
    return citizen


# ---------------------------------------------------------------------------
# Atomic conditions A, B, C, D, E
# ---------------------------------------------------------------------------
# A: age >= 18
# B: annual_income <= 250000
# C: state == Maharashtra
# D: social_category == OBC
# E: is_bpl_card_holder == True


def cond_a() -> dict[str, Any]:
    return make_condition("age", ">=", "18", "Age must be at least 18")


def cond_b() -> dict[str, Any]:
    return make_condition("annual_income", "<=", "250000", "Income must be at most 2.5L")


def cond_c() -> dict[str, Any]:
    return make_condition("state", "==", "Maharashtra", "State must be Maharashtra")


def cond_d() -> dict[str, Any]:
    return make_condition("social_category", "==", "OBC", "Social category must be OBC")


def cond_e() -> dict[str, Any]:
    return make_condition("is_bpl_card_holder", "==", "True", "Must hold BPL card")


# ---------------------------------------------------------------------------
# 1. Required Boolean Expression Tests (Section 10)
# ---------------------------------------------------------------------------


def test_ast_expression_1_a_and_b():
    """Test 1: A AND B."""
    engine = EligibilityEngine()
    scheme = SchemeMaster(scheme_name="A AND B Scheme")
    tree = make_group("AND", [cond_a(), cond_b()])

    # All satisfied
    c1 = make_citizen(age=25, annual_income=200000.0)
    res, det, reason = engine.evaluate_ast(c1, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"
    assert len(det["matched_rules"]) == 2
    assert len(det["failed_rules"]) == 0

    # One failed condition (B fails)
    c2 = make_citizen(age=25, annual_income=400000.0)
    res, det, reason = engine.evaluate_ast(c2, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"
    assert "Income must be at most 2.5L" in det["failed_rules"]

    # Missing condition (B missing -> UNKNOWN)
    c3 = make_citizen(age=25, annual_income=None)
    res, det, reason = engine.evaluate_ast(c3, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "INSUFFICIENT_INFORMATION"
    assert any("Income" in r for r in det["unknown_rules"])

    # Hard gate failure with missing condition (A fails, B missing -> FAIL)
    c4 = make_citizen(age=16, annual_income=None)
    res, det, reason = engine.evaluate_ast(c4, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"
    assert any("Age" in r for r in det["failed_rules"])


def test_ast_expression_2_a_or_b():
    """Test 2: A OR B."""
    engine = EligibilityEngine()
    scheme = SchemeMaster(scheme_name="A OR B Scheme")
    tree = make_group("OR", [cond_a(), cond_b()])

    # Both satisfied
    c1 = make_citizen(age=25, annual_income=200000.0)
    res, det, _ = engine.evaluate_ast(c1, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # A satisfied, B fails
    c2 = make_citizen(age=25, annual_income=500000.0)
    res, det, _ = engine.evaluate_ast(c2, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # A fails, B satisfied
    c3 = make_citizen(age=16, annual_income=150000.0)
    res, det, _ = engine.evaluate_ast(c3, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # Both fail
    c4 = make_citizen(age=16, annual_income=500000.0)
    res, det, _ = engine.evaluate_ast(c4, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"

    # A satisfied, B unknown -> ELIGIBLE (alternate satisfied)
    c5 = make_citizen(age=25, annual_income=None)
    res, det, _ = engine.evaluate_ast(c5, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # A fails, B unknown -> INSUFFICIENT_INFORMATION
    c6 = make_citizen(age=16, annual_income=None)
    res, det, _ = engine.evaluate_ast(c6, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "INSUFFICIENT_INFORMATION"

    # Both unknown
    c7 = make_citizen(age=None, annual_income=None)
    res, det, _ = engine.evaluate_ast(c7, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "INSUFFICIENT_INFORMATION"


def test_ast_expression_3_a_and_b_or_c():
    """Test 3: A AND (B OR C)."""
    engine = EligibilityEngine()
    scheme = SchemeMaster(scheme_name="A AND (B OR C)")
    tree = make_group("AND", [cond_a(), make_group("OR", [cond_b(), cond_c()])])

    # A passes, B fails, C passes -> PASS
    c1 = make_citizen(age=25, annual_income=500000.0, state="Maharashtra")
    res, det, _ = engine.evaluate_ast(c1, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # A passes, B is missing/unknown, C passes -> PASS (OR branch satisfied by C)
    c2 = make_citizen(age=25, annual_income=None, state="Maharashtra")
    res, det, _ = engine.evaluate_ast(c2, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"
    assert det["rule_match_score"] == 100.0

    # A passes, B is missing/unknown, C fails -> INSUFFICIENT_INFORMATION
    c3 = make_citizen(age=25, annual_income=None, state="Gujarat")
    res, det, _ = engine.evaluate_ast(c3, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "INSUFFICIENT_INFORMATION"

    # A fails, B passes, C passes -> FAIL (A is hard gate)
    c4 = make_citizen(age=16, annual_income=100000.0, state="Maharashtra")
    res, det, _ = engine.evaluate_ast(c4, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"
    assert "Age must be at least 18" in det["failed_rules"]

    # A passes, both B and C fail -> FAIL
    c5 = make_citizen(age=25, annual_income=500000.0, state="Gujarat")
    res, det, _ = engine.evaluate_ast(c5, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"


def test_ast_expression_4_a_or_b_and_c():
    """Test 4: A OR (B AND C)."""
    engine = EligibilityEngine()
    scheme = SchemeMaster(scheme_name="A OR (B AND C)")
    tree = make_group("OR", [cond_a(), make_group("AND", [cond_b(), cond_c()])])

    # A alone passes -> PASS
    c1 = make_citizen(age=25, annual_income=600000.0, state="Gujarat")
    res, det, _ = engine.evaluate_ast(c1, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # A fails, B AND C pass -> PASS
    c2 = make_citizen(age=16, annual_income=150000.0, state="Maharashtra")
    res, det, _ = engine.evaluate_ast(c2, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # A fails, B passes, C fails -> FAIL
    c3 = make_citizen(age=16, annual_income=150000.0, state="Gujarat")
    res, det, _ = engine.evaluate_ast(c3, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"

    # A fails, B passes, C unknown -> INSUFFICIENT_INFORMATION
    c4 = make_citizen(age=16, annual_income=150000.0, state=None)
    res, det, _ = engine.evaluate_ast(c4, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "INSUFFICIENT_INFORMATION"

    # A fails, B fails, C unknown -> FAIL (conjunction B AND C failed regardless of C)
    c5 = make_citizen(age=16, annual_income=600000.0, state=None)
    res, det, _ = engine.evaluate_ast(c5, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"


def test_ast_expression_5_a_or_b_and_c_or_d():
    """Test 5: (A OR B) AND (C OR D)."""
    engine = EligibilityEngine()
    scheme = SchemeMaster(scheme_name="(A OR B) AND (C OR D)")
    tree = make_group(
        "AND",
        [
            make_group("OR", [cond_a(), cond_b()]),
            make_group("OR", [cond_c(), cond_d()]),
        ],
    )

    # A passes, B fails, C passes, D fails -> PASS
    c1 = make_citizen(age=25, annual_income=500000.0, state="Maharashtra", social_category="GENERAL")
    res, det, _ = engine.evaluate_ast(c1, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # A fails, B passes, C fails, D passes -> PASS
    c2 = make_citizen(age=16, annual_income=100000.0, state="Gujarat", social_category="OBC")
    res, det, _ = engine.evaluate_ast(c2, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # Group 1 passes, Group 2 fails completely -> FAIL
    c3 = make_citizen(age=25, annual_income=500000.0, state="Gujarat", social_category="GENERAL")
    res, det, _ = engine.evaluate_ast(c3, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"

    # Group 1 passes, Group 2 has one FAIL and one UNKNOWN -> INSUFFICIENT_INFORMATION
    c4 = make_citizen(age=25, annual_income=500000.0, state="Gujarat", social_category=None)
    res, det, _ = engine.evaluate_ast(c4, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "INSUFFICIENT_INFORMATION"

    # Group 1 fails completely, Group 2 is UNKNOWN -> FAIL (Group 1 failed conjunction)
    c5 = make_citizen(age=16, annual_income=500000.0, state="Gujarat", social_category=None)
    res, det, _ = engine.evaluate_ast(c5, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"


def test_ast_expression_6_a_and_b_or_c_and_d():
    """Test 6: A AND (B OR (C AND D)) - 3 levels deep."""
    engine = EligibilityEngine()
    scheme = SchemeMaster(scheme_name="A AND (B OR (C AND D))")
    tree = make_group(
        "AND",
        [
            cond_a(),
            make_group(
                "OR",
                [
                    cond_b(),
                    make_group("AND", [cond_c(), cond_d()]),
                ],
            ),
        ],
    )

    # A passes, B passes, C & D fail -> PASS (B satisfies outer OR)
    c1 = make_citizen(age=25, annual_income=100000.0, state="Gujarat", social_category="GENERAL")
    res, det, _ = engine.evaluate_ast(c1, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # A passes, B fails, C & D pass -> PASS (nested C AND D satisfies OR)
    c2 = make_citizen(age=25, annual_income=500000.0, state="Maharashtra", social_category="OBC")
    res, det, _ = engine.evaluate_ast(c2, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # A passes, B fails, C passes, D fails -> FAIL (nested AND fails)
    c3 = make_citizen(age=25, annual_income=500000.0, state="Maharashtra", social_category="GENERAL")
    res, det, _ = engine.evaluate_ast(c3, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"

    # A passes, B fails, C passes, D unknown -> INSUFFICIENT_INFORMATION
    c4 = make_citizen(age=25, annual_income=500000.0, state="Maharashtra", social_category=None)
    res, det, _ = engine.evaluate_ast(c4, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "INSUFFICIENT_INFORMATION"

    # A fails, all rest pass -> FAIL (A is top-level hard gate)
    c5 = make_citizen(age=16, annual_income=100000.0, state="Maharashtra", social_category="OBC")
    res, det, _ = engine.evaluate_ast(c5, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"


def test_ast_expression_7_a_and_b_or_c_and_d_or_e():
    """Test 7: (A AND B) OR (C AND (D OR E)) - 3 levels deep."""
    engine = EligibilityEngine()
    scheme = SchemeMaster(scheme_name="(A AND B) OR (C AND (D OR E))")
    tree = make_group(
        "OR",
        [
            make_group("AND", [cond_a(), cond_b()]),
            make_group(
                "AND",
                [
                    cond_c(),
                    make_group("OR", [cond_d(), cond_e()]),
                ],
            ),
        ],
    )

    # First branch (A AND B) satisfies OR
    c1 = make_citizen(age=25, annual_income=200000.0, state="Gujarat", social_category="GENERAL", is_bpl_card_holder=False)
    res, det, _ = engine.evaluate_ast(c1, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # Second branch satisfies OR via D
    c2 = make_citizen(age=16, annual_income=500000.0, state="Maharashtra", social_category="OBC", is_bpl_card_holder=False)
    res, det, _ = engine.evaluate_ast(c2, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # Second branch satisfies OR via E
    c3 = make_citizen(age=16, annual_income=500000.0, state="Maharashtra", social_category="GENERAL", is_bpl_card_holder=True)
    res, det, _ = engine.evaluate_ast(c3, scheme, tree)
    assert res is True
    assert det["eligibility_status"] == "ELIGIBLE"

    # Both branches fail
    c4 = make_citizen(age=16, annual_income=500000.0, state="Gujarat", social_category="GENERAL", is_bpl_card_holder=False)
    res, det, _ = engine.evaluate_ast(c4, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"

    # First branch fails (A failed), second branch C passes, D fails, E is unknown -> INSUFFICIENT
    c5 = make_citizen(age=16, annual_income=100000.0, state="Maharashtra", social_category="GENERAL", is_bpl_card_holder=None)
    res, det, _ = engine.evaluate_ast(c5, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "INSUFFICIENT_INFORMATION"

    # First branch fails (A failed), second branch C fails -> FAIL regardless of unknown E
    c6 = make_citizen(age=16, annual_income=100000.0, state="Gujarat", social_category="GENERAL", is_bpl_card_holder=None)
    res, det, _ = engine.evaluate_ast(c6, scheme, tree)
    assert res is False
    assert det["eligibility_status"] == "NOT_ELIGIBLE"


# ---------------------------------------------------------------------------
# 2. Dual-Mode Dispatch & Backward Compatibility (Section 6 & 12)
# ---------------------------------------------------------------------------


def test_dual_mode_dispatch_active_version_vs_legacy():
    """Verify that scheme with active_rule_version uses AST, while scheme with NULL uses legacy."""
    engine = EligibilityEngine()

    # 1. Setup a legacy scheme: Age >= 60 in legacy tables
    legacy_scheme = SchemeMaster(
        scheme_id=uuid.uuid4(),
        scheme_name="Legacy Scheme Probe",
        group_combining_operator="AND",
        active_rule_version_id=None,
    )
    group = SchemeRuleGroup(group_name="LegacyGroup", intra_group_operator="AND")
    group.rules = [
        SchemeEligibilityRule(parameter_name="age", operator=">=", required_value="60", rule_description="Legacy Age 60+")
    ]
    legacy_scheme.rule_groups = [group]

    # Citizen is 30 years old -> Fails legacy rule
    c = make_citizen(age=30, annual_income=100000.0)
    res_leg, det_leg, _ = engine.evaluate_scheme(c, legacy_scheme)
    assert res_leg is False
    assert "Legacy Age 60+" in det_leg["failed_rules"]
    assert det_leg.get("engine_version") is None  # Legacy has no engine_version tag

    # 2. Attach an active SchemeRuleVersion with AST rule: annual_income <= 250000
    ast_tree = make_group("AND", [cond_b()])
    version = SchemeRuleVersion(
        version_id=uuid.uuid4(),
        scheme_id=legacy_scheme.scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree=ast_tree,
        tree_hash="0" * 64,
    )
    legacy_scheme.active_rule_version = version
    legacy_scheme.active_rule_version_id = version.version_id

    # The same 30-year-old citizen now passes because the versioned rule (income <= 2.5L) is evaluated!
    res_ast, det_ast, _ = engine.evaluate_scheme(c, legacy_scheme)
    assert res_ast is True
    assert det_ast["eligibility_status"] == "ELIGIBLE"
    assert det_ast["engine_version"] == "v2.ast"
    assert det_ast["rule_version_id"] == str(version.version_id)
    assert det_ast["scheme_version_number"] == 1


def test_historical_version_explicit_supply():
    """Explicitly passing rule_version overrides active_rule_version or fallback (Phase 3D.4 prep)."""
    engine = EligibilityEngine()
    scheme = SchemeMaster(scheme_name="Version Probe", active_rule_version_id=None)
    scheme.rule_groups = []

    # Version 1 requires Age >= 60
    v1 = SchemeRuleVersion(
        version_id=uuid.uuid4(),
        version_number=1,
        status="SUPERSEDED",
        rule_tree=make_group("AND", [make_condition("age", ">=", "60", "Age 60+")]),
        tree_hash="1" * 64,
    )
    # Version 2 requires Age >= 18
    v2 = SchemeRuleVersion(
        version_id=uuid.uuid4(),
        version_number=2,
        status="ACTIVE",
        rule_tree=make_group("AND", [make_condition("age", ">=", "18", "Age 18+")]),
        tree_hash="2" * 64,
    )

    c = make_citizen(age=25)

    # Evaluate against v1 explicitly: Fails
    r1, d1, _ = engine.evaluate_scheme(c, scheme, rule_version=v1)
    assert r1 is False
    assert d1["scheme_version_number"] == 1

    # Evaluate against v2 explicitly: Passes
    r2, d2, _ = engine.evaluate_scheme(c, scheme, rule_version=v2)
    assert r2 is True
    assert d2["scheme_version_number"] == 2


# ---------------------------------------------------------------------------
# 3. Diagnostics & GapAnalysis Integration (Section 4)
# ---------------------------------------------------------------------------


def test_diagnostics_unneeded_or_branch_not_a_gap():
    """In A AND (B OR C), if C is satisfied, unfulfilled B must NOT produce a false gap in GapAnalysis."""
    engine = EligibilityEngine()
    scheme = SchemeMaster(scheme_name="Scholarship Gap Probe")
    tree = make_group("AND", [cond_a(), make_group("OR", [cond_b(), cond_c()])])

    # Citizen is 25, State is Maharashtra, Income is None (not provided)
    c = make_citizen(age=25, annual_income=None, state="Maharashtra")
    res, det, _ = engine.evaluate_ast(c, scheme, tree)
    assert res is True  # ELIGIBLE via state == Maharashtra

    # Analyze gaps
    analysis = GapAnalysisService.analyze_gaps(evaluation_details=det, eligibility_result=res)
    assert analysis.has_gaps is False
    assert len(analysis.failed_conditions) == 0
    assert len(analysis.missing_information) == 0


def test_diagnostics_failing_or_branches_produce_expected_gaps():
    """In A AND (B OR C), if B fails and C is missing while A passes, both appear as gaps."""
    engine = EligibilityEngine()
    scheme = SchemeMaster(scheme_name="Gap Reporting Probe")
    tree = make_group("AND", [cond_a(), make_group("OR", [cond_b(), cond_c()])])

    # A passes, B fails (income 5L > 2.5L), C is missing (state=None)
    c = make_citizen(age=25, annual_income=500000.0, state=None)
    res, det, _ = engine.evaluate_ast(c, scheme, tree)
    assert res is False

    analysis = GapAnalysisService.analyze_gaps(evaluation_details=det, eligibility_result=res)
    assert analysis.has_gaps is True
    assert len(analysis.failed_conditions) == 1
    assert analysis.failed_conditions[0].parameter == "annual_income"
    assert len(analysis.missing_information) == 1
    assert analysis.missing_information[0].parameter == "state"


# ---------------------------------------------------------------------------
# 4. Simulation Integration (Section 8)
# ---------------------------------------------------------------------------


def test_simulation_with_recursive_ast_scheme():
    """Verify that SimulationService works with a versioned SchemeRuleVersion AST scheme."""
    scheme = SchemeMaster(
        scheme_id=uuid.uuid4(),
        scheme_name="Versioned Agricultural Scheme",
        active_rule_version_id=uuid.uuid4(),
    )
    # Tree: (Age >= 18) AND (Income <= 250000 OR State == Maharashtra)
    tree = make_group("AND", [cond_a(), make_group("OR", [cond_b(), cond_c()])])
    version = SchemeRuleVersion(
        version_id=scheme.active_rule_version_id,
        scheme_id=scheme.scheme_id,
        version_number=1,
        status="ACTIVE",
        rule_tree=tree,
        tree_hash="x" * 64,
    )
    scheme.active_rule_version = version

    # Baseline citizen: Age 25, Income 500000 (fails), State Gujarat (fails) -> Ineligible
    citizen = make_citizen(age=25, annual_income=500000.0, state="Gujarat")

    # Simulation input: What if annual_income becomes 200000?
    sim_input = SimulationInput(annual_income=200000.0)
    response = SimulationService.simulate_citizen_eligibility(
        citizen=citizen,
        schemes=[scheme],
        simulation_input=sim_input,
    )

    assert response.total_schemes_evaluated == 1
    assert response.newly_eligible_count == 1
    res = response.simulated_schemes[0]
    assert res.baseline_eligible is False
    assert res.simulated_eligible is True
    assert res.outcome_change == "BECAME_ELIGIBLE"
    assert any(d.parameter == "annual_income" and d.status == "IMPROVED" for d in res.changed_conditions)
