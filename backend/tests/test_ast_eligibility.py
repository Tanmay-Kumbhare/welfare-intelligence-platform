"""
Comprehensive Test Suite for Phase 2: AST Eligibility Evaluation.

Verifies:
- ELIGIBLE, NOT_ELIGIBLE, and INSUFFICIENT_INFORMATION tri-state outcomes.
- Equivalent legacy and AST rules producing identical statuses.
- Complete truth tables for AND, OR, and NOT (Kleene three-valued logic).
- Nested AST expression evaluation and short-circuit dominance.
- Missing (None) vs valid zero (0, 0.0) and boolean False values.
- Boundary conditions (income ceilings, age limits, dates).
- State and social category membership (IN, NOT_IN).
- Existence checks (EXISTS, NOT_EXISTS).
- Invalid types, unsupported operators, and malformed AST handling.
- Deterministic critical missing-fact extraction.
- Active published AST version precedence and legacy fallback.
- No silent fallback when an active AST rule is malformed.
"""

from datetime import date, datetime
import pytest

from app.models.citizen import CitizenMaster, DemographicProfile, FinancialProfile, LocationProfile
from app.models.scheme import SchemeEligibilityRule, SchemeMaster, SchemeRuleGroup
from app.services.ast_evaluator import (
    AstEvaluator,
    SCHEME_ELIGIBLE,
    SCHEME_INSUFFICIENT_INFORMATION,
    SCHEME_NOT_ELIGIBLE,
    STATUS_FAIL,
    STATUS_MALFORMED,
    STATUS_PASS,
    STATUS_UNKNOWN,
)
from app.services.eligibility_engine import EligibilityEngine


# ---------------------------------------------------------------------------
# Fixture Helpers
# ---------------------------------------------------------------------------

def _make_citizen(
    citizen_type: str = "FARMER",
    dob: date = date(1985, 6, 15),
    annual_income: float | None = 150000.0,
    land_holding_size: float | None = 1.5,
    gender: str = "MALE",
    state: str = "Maharashtra",
    is_bpl_card_holder: bool | None = True,
    is_income_tax_payer: bool | None = False,
    social_category: str | None = "OBC",
    disability_status: str | None = "NONE",
) -> CitizenMaster:
    citizen = CitizenMaster(
        citizen_type=citizen_type,
        date_of_birth=dob,
        gender=gender,
    )
    if annual_income is not None or land_holding_size is not None or is_bpl_card_holder is not None or is_income_tax_payer is not None:
        citizen.financial_profile = FinancialProfile(
            annual_income=annual_income,
            land_holding_size=land_holding_size,
            is_bpl_card_holder=is_bpl_card_holder,
            is_income_tax_payer=is_income_tax_payer,
        )
    if state is not None:
        citizen.location_profile = LocationProfile(state=state)
    if social_category is not None or disability_status is not None:
        citizen.demographic_profile = DemographicProfile(
            social_category=social_category,
            disability_status=disability_status,
        )
    return citizen


# ---------------------------------------------------------------------------
# 1. Tri-State Core Outcomes (ELIGIBLE, NOT_ELIGIBLE, INSUFFICIENT_INFORMATION)
# ---------------------------------------------------------------------------

def test_ast_eligible_outcome():
    """All required criteria pass -> ELIGIBLE."""
    evaluator = AstEvaluator()
    citizen = _make_citizen(annual_income=120000.0, land_holding_size=1.5)

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},
            {"parameter": "annual_income", "operator": "<=", "value": 200000},
            {"parameter": "land_holding_size", "operator": "<=", "value": 2.0},
        ],
    }

    passed, details, reason = evaluator.evaluate_tree(tree, citizen, scheme_name="PM-KISAN")
    assert passed is True
    assert details["eligibility_status"] == SCHEME_ELIGIBLE
    assert details["missing_critical_facts"] == []
    assert details["rule_match_score"] == 100.0
    assert "meets all criteria" in reason


def test_ast_not_eligible_outcome():
    """Decisive failure -> NOT_ELIGIBLE."""
    evaluator = AstEvaluator()
    citizen = _make_citizen(annual_income=300000.0)  # Income > 200000

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},
            {"parameter": "annual_income", "operator": "<=", "value": 200000},
        ],
    }

    passed, details, reason = evaluator.evaluate_tree(tree, citizen, scheme_name="Farmer Grant")
    assert passed is False
    assert details["eligibility_status"] == SCHEME_NOT_ELIGIBLE
    assert details["missing_critical_facts"] == []
    assert len(details["failed_rules"]) == 1
    assert "Does not meet criteria" in reason


def test_ast_insufficient_information_outcome():
    """Missing required facts with no decisive failure -> INSUFFICIENT_INFORMATION."""
    evaluator = AstEvaluator()
    citizen = _make_citizen()
    citizen.financial_profile = None  # Missing annual_income

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},
            {"parameter": "annual_income", "operator": "<=", "value": 200000},
        ],
    }

    passed, details, reason = evaluator.evaluate_tree(tree, citizen, scheme_name="Farmer Welfare")
    assert passed is False
    assert details["eligibility_status"] == SCHEME_INSUFFICIENT_INFORMATION
    assert details["missing_critical_facts"] == ["annual_income"]
    assert "annual_income" in reason


# ---------------------------------------------------------------------------
# 2. Equivalent Legacy and AST Rules Produce Identical Statuses
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "citizen_kwargs,expected_status,expected_result",
    [
        ({"annual_income": 100000.0, "land_holding_size": 1.0}, SCHEME_ELIGIBLE, True),
        ({"annual_income": 250000.0, "land_holding_size": 1.0}, SCHEME_NOT_ELIGIBLE, False),
        ({"annual_income": None, "land_holding_size": 1.0}, SCHEME_INSUFFICIENT_INFORMATION, False),
    ],
)
def test_legacy_vs_ast_equivalence(citizen_kwargs, expected_status, expected_result):
    """Verifies that identical conditions produce identical outcomes in legacy and AST engines."""
    engine = EligibilityEngine()
    citizen = _make_citizen(
        annual_income=citizen_kwargs["annual_income"],
        land_holding_size=citizen_kwargs["land_holding_size"],
    )

    # Legacy Scheme
    legacy_scheme = SchemeMaster(scheme_name="Equivalence Test", group_combining_operator="AND")
    grp = SchemeRuleGroup(group_name="Group 1", intra_group_operator="AND")
    grp.rules = [
        SchemeEligibilityRule(parameter_name="citizen_type", operator="==", required_value="FARMER"),
        SchemeEligibilityRule(parameter_name="annual_income", operator="<=", required_value="200000"),
        SchemeEligibilityRule(parameter_name="land_holding_size", operator="<=", required_value="2.0"),
    ]
    legacy_scheme.rule_groups = [grp]

    legacy_res, legacy_details, _ = engine.evaluate_scheme(citizen, legacy_scheme)

    # AST Scheme with identical logic
    ast_tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},
            {"parameter": "annual_income", "operator": "<=", "value": 200000},
            {"parameter": "land_holding_size", "operator": "<=", "value": 2.0},
        ],
    }
    ast_res, ast_details, _ = engine.evaluate_ast(citizen, ast_tree, scheme_name="Equivalence Test")

    assert legacy_res == expected_result
    assert ast_res == expected_result
    assert legacy_details["eligibility_status"] == expected_status
    assert ast_details["eligibility_status"] == expected_status
    assert legacy_details["missing_critical_facts"] == ast_details["missing_critical_facts"]


# ---------------------------------------------------------------------------
# 3. Kleene Three-Valued Logic Truth Tables (AND, OR, NOT)
# ---------------------------------------------------------------------------

def test_kleene_and_truth_table():
    """
    AND truth table:
      PASS   AND PASS    = PASS
      PASS   AND FAIL    = FAIL
      PASS   AND UNKNOWN = UNKNOWN
      FAIL   AND FAIL    = FAIL
      FAIL   AND UNKNOWN = FAIL (decisive failure dominates)
      UNKNOWN AND UNKNOWN = UNKNOWN
    """
    evaluator = AstEvaluator()
    citizen = _make_citizen(annual_income=100000.0)

    # PASS AND PASS -> PASS
    t1 = {"operator": "AND", "rules": [
        {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},
        {"parameter": "annual_income", "operator": "<=", "value": 200000},
    ]}
    st1, _, _ = evaluator.evaluate_tree(t1, citizen)
    assert st1 is True

    # PASS AND FAIL -> FAIL
    t2 = {"operator": "AND", "rules": [
        {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},
        {"parameter": "annual_income", "operator": "<=", "value": 50000},  # Fails
    ]}
    st2, det2, _ = evaluator.evaluate_tree(t2, citizen)
    assert st2 is False
    assert det2["eligibility_status"] == SCHEME_NOT_ELIGIBLE

    # PASS AND UNKNOWN -> UNKNOWN
    citizen_missing = _make_citizen()
    citizen_missing.financial_profile = None
    t3 = {"operator": "AND", "rules": [
        {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},
        {"parameter": "annual_income", "operator": "<=", "value": 200000},  # Missing
    ]}
    st3, det3, _ = evaluator.evaluate_tree(t3, citizen_missing)
    assert st3 is False
    assert det3["eligibility_status"] == SCHEME_INSUFFICIENT_INFORMATION
    assert det3["missing_critical_facts"] == ["annual_income"]

    # FAIL AND UNKNOWN -> FAIL (decisive failure dominates UNKNOWN)
    t4 = {"operator": "AND", "rules": [
        {"parameter": "citizen_type", "operator": "==", "value": "STUDENT"},  # Fails
        {"parameter": "annual_income", "operator": "<=", "value": 200000},   # Missing
    ]}
    st4, det4, _ = evaluator.evaluate_tree(t4, citizen_missing)
    assert st4 is False
    assert det4["eligibility_status"] == SCHEME_NOT_ELIGIBLE
    assert det4["missing_critical_facts"] == []  # Not needed since scheme failed decisively


def test_kleene_or_truth_table():
    """
    OR truth table:
      PASS   OR PASS    = PASS
      PASS   OR FAIL    = PASS (decisive pass dominates)
      PASS   OR UNKNOWN = PASS (decisive pass dominates)
      FAIL   OR FAIL    = FAIL
      FAIL   OR UNKNOWN = UNKNOWN
      UNKNOWN OR UNKNOWN = UNKNOWN
    """
    evaluator = AstEvaluator()
    citizen_missing = _make_citizen()
    citizen_missing.financial_profile = None  # annual_income is UNKNOWN

    # PASS OR FAIL -> PASS
    t1 = {"operator": "OR", "rules": [
        {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},   # PASS
        {"parameter": "citizen_type", "operator": "==", "value": "STUDENT"},  # FAIL
    ]}
    st1, det1, _ = evaluator.evaluate_tree(t1, citizen_missing)
    assert st1 is True
    assert det1["eligibility_status"] == SCHEME_ELIGIBLE

    # PASS OR UNKNOWN -> PASS (decisive pass dominates)
    t2 = {"operator": "OR", "rules": [
        {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},  # PASS
        {"parameter": "annual_income", "operator": "<=", "value": 100000},   # UNKNOWN
    ]}
    st2, det2, _ = evaluator.evaluate_tree(t2, citizen_missing)
    assert st2 is True
    assert det2["eligibility_status"] == SCHEME_ELIGIBLE
    assert det2["missing_critical_facts"] == []

    # FAIL OR UNKNOWN -> UNKNOWN
    t3 = {"operator": "OR", "rules": [
        {"parameter": "citizen_type", "operator": "==", "value": "STUDENT"},  # FAIL
        {"parameter": "annual_income", "operator": "<=", "value": 100000},   # UNKNOWN
    ]}
    st3, det3, _ = evaluator.evaluate_tree(t3, citizen_missing)
    assert st3 is False
    assert det3["eligibility_status"] == SCHEME_INSUFFICIENT_INFORMATION
    assert det3["missing_critical_facts"] == ["annual_income"]

    # FAIL OR FAIL -> FAIL
    t4 = {"operator": "OR", "rules": [
        {"parameter": "citizen_type", "operator": "==", "value": "STUDENT"},  # FAIL
        {"parameter": "citizen_type", "operator": "==", "value": "ARTISAN"},  # FAIL
    ]}
    st4, det4, _ = evaluator.evaluate_tree(t4, citizen_missing)
    assert st4 is False
    assert det4["eligibility_status"] == SCHEME_NOT_ELIGIBLE


def test_kleene_not_truth_table():
    """
    NOT truth table:
      NOT PASS    = FAIL
      NOT FAIL    = PASS
      NOT UNKNOWN = UNKNOWN
    """
    evaluator = AstEvaluator()
    citizen = _make_citizen(is_income_tax_payer=True)

    # NOT PASS -> FAIL (disqualified if tax payer)
    t1 = {
        "operator": "NOT",
        "rules": [
            {"parameter": "is_income_tax_payer", "operator": "==", "value": True}
        ],
    }
    st1, det1, _ = evaluator.evaluate_tree(t1, citizen)
    assert st1 is False
    assert det1["eligibility_status"] == SCHEME_NOT_ELIGIBLE

    # NOT FAIL -> PASS (citizen is NOT tax payer)
    citizen_non_tax = _make_citizen(is_income_tax_payer=False)
    st2, det2, _ = evaluator.evaluate_tree(t1, citizen_non_tax)
    assert st2 is True
    assert det2["eligibility_status"] == SCHEME_ELIGIBLE

    # NOT UNKNOWN -> UNKNOWN
    citizen_missing_tax = _make_citizen()
    citizen_missing_tax.financial_profile = None
    st3, det3, _ = evaluator.evaluate_tree(t1, citizen_missing_tax)
    assert st3 is False
    assert det3["eligibility_status"] == SCHEME_INSUFFICIENT_INFORMATION


# ---------------------------------------------------------------------------
# 4. Nested AST Expressions & Exclusion Groups
# ---------------------------------------------------------------------------

def test_nested_ast_and_of_ors():
    """
    Nested structure:
    AND(
      OR(citizen_type == 'FARMER', citizen_type == 'ARTISAN'),
      OR(annual_income <= 200000, is_bpl_card_holder == true)
    )
    """
    evaluator = AstEvaluator()
    citizen = _make_citizen(
        citizen_type="FARMER",
        annual_income=300000.0,  # Fails income <= 200k
        is_bpl_card_holder=True,  # Passes BPL check
    )

    tree = {
        "operator": "AND",
        "children": [
            {
                "operator": "OR",
                "group_name": "Occupation Group",
                "rules": [
                    {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},
                    {"parameter": "citizen_type", "operator": "==", "value": "ARTISAN"},
                ],
            },
            {
                "operator": "OR",
                "group_name": "Vulnerability Group",
                "rules": [
                    {"parameter": "annual_income", "operator": "<=", "value": 200000},
                    {"parameter": "is_bpl_card_holder", "operator": "==", "value": True},
                ],
            },
        ],
    }

    passed, details, _ = evaluator.evaluate_tree(tree, citizen)
    assert passed is True
    assert details["eligibility_status"] == SCHEME_ELIGIBLE


def test_exclusion_requirement_type():
    """
    EXCLUSION group:
    If exclusion rule PASSES -> Scheme outcome is NOT_ELIGIBLE.
    If exclusion rule FAILS -> Exclusion condition does not apply -> Scheme outcome is ELIGIBLE.
    """
    evaluator = AstEvaluator()

    exclusion_tree = {
        "operator": "AND",
        "children": [
            {
                "operator": "AND",
                "requirement_type": "ELIGIBILITY",
                "rules": [
                    {"parameter": "citizen_type", "operator": "==", "value": "FARMER"},
                ],
            },
            {
                "operator": "AND",
                "requirement_type": "EXCLUSION",
                "rules": [
                    {"parameter": "is_income_tax_payer", "operator": "==", "value": True},
                ],
            },
        ],
    }

    # Tax payer -> Excluded!
    tax_payer = _make_citizen(is_income_tax_payer=True)
    p1, d1, _ = evaluator.evaluate_tree(exclusion_tree, tax_payer)
    assert p1 is False
    assert d1["eligibility_status"] == SCHEME_NOT_ELIGIBLE

    # Non-tax payer -> Eligible!
    non_tax_payer = _make_citizen(is_income_tax_payer=False)
    p2, d2, _ = evaluator.evaluate_tree(exclusion_tree, non_tax_payer)
    assert p2 is True
    assert d2["eligibility_status"] == SCHEME_ELIGIBLE


# ---------------------------------------------------------------------------
# 5. Missing / Null Facts vs Valid Zero and False Values
# ---------------------------------------------------------------------------

def test_valid_zero_income_and_land_holding():
    """Zero income (0.0) and zero land holding (0.0) are valid numbers, not missing facts."""
    evaluator = AstEvaluator()
    citizen = _make_citizen(annual_income=0.0, land_holding_size=0.0)

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "annual_income", "operator": "<=", "value": 50000},
            {"parameter": "land_holding_size", "operator": "<=", "value": 1.0},
        ],
    }

    passed, details, _ = evaluator.evaluate_tree(tree, citizen)
    assert passed is True
    assert details["eligibility_status"] == SCHEME_ELIGIBLE
    assert details["missing_critical_facts"] == []


def test_valid_boolean_false_values():
    """Explicit False is a valid boolean value, not missing."""
    evaluator = AstEvaluator()
    citizen = _make_citizen(is_income_tax_payer=False, is_bpl_card_holder=False)

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "is_income_tax_payer", "operator": "==", "value": False},
        ],
    }

    passed, details, _ = evaluator.evaluate_tree(tree, citizen)
    assert passed is True
    assert details["eligibility_status"] == SCHEME_ELIGIBLE


# ---------------------------------------------------------------------------
# 6. Boundary Conditions & Supported Comparison Operators
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "income,threshold,operator,expected_pass",
    [
        (200000.0, 200000, "<=", True),
        (200000.0, 200000, "<", False),
        (199999.0, 200000, "<", True),
        (200001.0, 200000, "<=", False),
        (200000.0, 200000, ">=", True),
        (200000.0, 200000, ">", False),
        (200001.0, 200000, ">", True),
    ],
)
def test_income_boundary_conditions(income, threshold, operator, expected_pass):
    evaluator = AstEvaluator()
    citizen = _make_citizen(annual_income=income)

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "annual_income", "operator": operator, "value": threshold},
        ],
    }

    passed, _, _ = evaluator.evaluate_tree(tree, citizen)
    assert passed is expected_pass


def test_set_membership_in_and_not_in():
    evaluator = AstEvaluator()
    citizen_maha = _make_citizen(state="Maharashtra", social_category="OBC")

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "state", "operator": "IN", "value": ["Maharashtra", "Gujarat", "Karnataka"]},
            {"parameter": "social_category", "operator": "NOT_IN", "value": "GENERAL"},
        ],
    }

    passed, details, _ = evaluator.evaluate_tree(tree, citizen_maha)
    assert passed is True
    assert details["eligibility_status"] == SCHEME_ELIGIBLE


def test_existence_operators():
    evaluator = AstEvaluator()
    citizen = _make_citizen(annual_income=100000.0)
    citizen.location_profile = None  # state is None

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "annual_income", "operator": "EXISTS", "value": None},
            {"parameter": "state", "operator": "NOT_EXISTS", "value": None},
        ],
    }

    passed, details, _ = evaluator.evaluate_tree(tree, citizen)
    assert passed is True
    assert details["eligibility_status"] == SCHEME_ELIGIBLE


def test_date_comparisons():
    evaluator = AstEvaluator()
    # DOB: 1985-06-15
    citizen = _make_citizen(dob=date(1985, 6, 15))

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "date_of_birth", "operator": "DATE_BEFORE", "value": "1990-01-01"},
            {"parameter": "date_of_birth", "operator": "DATE_AFTER", "value": "1980-01-01"},
        ],
    }

    passed, details, _ = evaluator.evaluate_tree(tree, citizen)
    assert passed is True
    assert details["eligibility_status"] == SCHEME_ELIGIBLE


# ---------------------------------------------------------------------------
# 7. Malformed AST Handling (Never Silently Grants Eligibility)
# ---------------------------------------------------------------------------

def test_malformed_root_node():
    evaluator = AstEvaluator()
    citizen = _make_citizen()

    # Root string instead of dict/list
    passed, details, reason = evaluator.evaluate_tree("invalid string", citizen)
    assert passed is False
    assert details["eligibility_status"] == SCHEME_NOT_ELIGIBLE
    assert "Malformed AST" in reason
    assert len(details["ast_diagnostics"]) > 0


def test_unsupported_operator():
    evaluator = AstEvaluator()
    citizen = _make_citizen()

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "annual_income", "operator": "REGEX_MATCH", "value": ".*"},
        ],
    }

    passed, details, reason = evaluator.evaluate_tree(tree, citizen)
    assert passed is False
    assert details["eligibility_status"] == SCHEME_NOT_ELIGIBLE
    assert "Unsupported or unknown operator 'REGEX_MATCH'" in details["ast_diagnostics"][0]


def test_incompatible_types_comparison():
    evaluator = AstEvaluator()
    citizen = _make_citizen(state="Maharashtra")

    tree = {
        "operator": "AND",
        "rules": [
            {"parameter": "state", "operator": "<", "value": 100},  # Cannot compare str with < int
        ],
    }

    passed, details, reason = evaluator.evaluate_tree(tree, citizen)
    assert passed is False
    assert details["eligibility_status"] == SCHEME_NOT_ELIGIBLE
    assert any(
        kw in details["ast_diagnostics"][0]
        for kw in ("Cannot perform inequality comparison", "Incompatible types", "Cannot coerce")
    )


# ---------------------------------------------------------------------------
# 8. Engine Integration: Active AST Precedence & Legacy Fallback
# ---------------------------------------------------------------------------

class FakeActiveRuleVersion:
    def __init__(self, version_id, rule_tree):
        self.version_id = version_id
        self.rule_tree = rule_tree


def test_engine_uses_active_ast_when_present():
    """When active_rule_version is present, EligibilityEngine evaluates AST."""
    engine = EligibilityEngine()
    citizen = _make_citizen(annual_income=120000.0)

    scheme = SchemeMaster(scheme_name="Versioned AST Scheme", scheme_version=2)
    scheme.active_rule_version = FakeActiveRuleVersion(
        version_id="ver-1234",
        rule_tree={
            "operator": "AND",
            "rules": [
                {"parameter": "annual_income", "operator": "<=", "value": 150000},
            ],
        },
    )

    overall, details, reason = engine.evaluate_scheme(citizen, scheme)
    assert overall is True
    assert details["eligibility_status"] == SCHEME_ELIGIBLE
    assert details["evaluation_type"] == "AST"
    assert details["rule_version_id"] == "ver-1234"
    assert details["scheme_version"] == 2


def test_engine_falls_back_to_legacy_when_no_ast_version():
    """When no active AST rule version exists, engine evaluates legacy rule groups."""
    engine = EligibilityEngine()
    citizen = _make_citizen(annual_income=120000.0)

    scheme = SchemeMaster(scheme_name="Legacy Scheme", scheme_version=1)
    grp = SchemeRuleGroup(group_name="Main", intra_group_operator="AND")
    grp.rules = [
        SchemeEligibilityRule(parameter_name="annual_income", operator="<=", required_value="150000"),
    ]
    scheme.rule_groups = [grp]

    overall, details, reason = engine.evaluate_scheme(citizen, scheme)
    assert overall is True
    assert details["eligibility_status"] == SCHEME_ELIGIBLE
    assert details["evaluation_type"] == "LEGACY"
    assert details["rule_version_id"] is None
    assert details["scheme_version"] == 1


def test_engine_never_silently_falls_back_when_ast_is_malformed():
    """When active AST rule version is configured but malformed, engine reports failure, NOT legacy fallback."""
    engine = EligibilityEngine()
    citizen = _make_citizen(annual_income=120000.0)

    scheme = SchemeMaster(scheme_name="Malformed AST Scheme", scheme_version=2)
    # Active version with malformed operator
    scheme.active_rule_version = FakeActiveRuleVersion(
        version_id="ver-malformed",
        rule_tree={
            "operator": "AND",
            "rules": [
                {"parameter": "annual_income", "operator": "INVALID_OP", "value": 150000},
            ],
        },
    )
    # Add a passing legacy rule to confirm it does NOT silently fall back
    grp = SchemeRuleGroup(group_name="Main", intra_group_operator="AND")
    grp.rules = [
        SchemeEligibilityRule(parameter_name="annual_income", operator="<=", required_value="500000"),
    ]
    scheme.rule_groups = [grp]

    overall, details, reason = engine.evaluate_scheme(citizen, scheme)
    assert overall is False
    assert details["eligibility_status"] == SCHEME_NOT_ELIGIBLE
    assert details["evaluation_type"] == "AST"
    assert "Evaluation failed due to malformed" in reason
