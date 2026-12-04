"""
Unit & Integration tests for Explore Schemes Filtering Engine (Phase 4).

Tests:
1. Unfiltered active schemes retrieval.
2. Individual filters: persona, annual income, state, age, category.
3. Search by name and keywords.
4. Combined multi-criteria filters.
5. Boundary conditions (age = 0, age = min_age, income = max_income, income = 0).
6. Nationwide vs state-specific schemes (nationwide included for all states).
7. Missing/unrestricted criteria handling (schemes with no age/income caps remain open).
8. Complex AST trees with disjunction (OR) nodes never falsely excluded.
9. Invalid query parameters rejection (FastAPI validation).
10. Empty results handling.
11. Backward compatibility for /schemes/ and /schemes/explore.
12. Cache key differentiation across filter combinations.
"""

import uuid
from datetime import date
from typing import List
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.scheme import SchemeMaster, SchemeRuleGroup, SchemeEligibilityRule, SchemeRuleVersion
from app.repositories.scheme_repository import SchemeRepository
from app.services.cache_service import schemes_all_key, schemes_filter_key
from app.services.scheme_filter_service import SchemeFilterService, normalize_persona, normalize_state
from app.services.scheme_service import SchemeService


# ==============================================================================
# Test Fixtures & Helpers
# ==============================================================================

def make_test_scheme(
    name: str,
    category: str = "AGRICULTURE",
    persona: str = "GENERAL",
    rules: List[dict] = None,
    rule_tree: dict = None,
    group_op: str = "AND",
) -> SchemeMaster:
    """Helper to construct SchemeMaster test objects with rules."""
    sch_id = uuid.uuid4()
    scheme = SchemeMaster(
        scheme_id=sch_id,
        scheme_name=name,
        department_name="Test Ministry",
        scheme_category=category,
        target_persona=persona,
        description=f"Description of {name}",
        benefit_description=f"Benefits of {name}",
        status="ACTIVE",
        group_combining_operator=group_op,
        scheme_version=1,
    )

    if rules:
        group = SchemeRuleGroup(
            group_id=uuid.uuid4(),
            scheme_id=sch_id,
            group_name="Main Criteria",
            intra_group_operator="AND",
            group_priority=1,
        )
        group_rules = []
        for r in rules:
            group_rules.append(
                SchemeEligibilityRule(
                    rule_id=uuid.uuid4(),
                    scheme_id=sch_id,
                    parameter_name=r["parameter"],
                    operator=r["operator"],
                    required_value=str(r["value"]),
                    rule_description=r.get("description", "Rule desc"),
                )
            )
        group.rules = group_rules
        scheme.rule_groups = [group]
    else:
        scheme.rule_groups = []

    if rule_tree:
        ver = SchemeRuleVersion(
            version_id=uuid.uuid4(),
            scheme_id=sch_id,
            version_number=1,
            status="PUBLISHED",
            rule_tree=rule_tree,
            tree_hash="hash123",
        )
        scheme.active_rule_version = ver
        scheme.active_rule_version_id = ver.version_id

    return scheme


# ==============================================================================
# 1. SchemeFilterService Unit Tests
# ==============================================================================

def test_unfiltered_schemes():
    """When no filters are provided, all schemes match."""
    s1 = make_test_scheme("PM-KISAN", category="AGRICULTURE", persona="FARMER")
    s2 = make_test_scheme("NSP Scholarship", category="EDUCATION", persona="STUDENT")

    filtered = SchemeFilterService.filter_schemes([s1, s2])
    assert len(filtered) == 2


def test_filter_by_category():
    """Category filter returns only schemes with exact category match."""
    s1 = make_test_scheme("PM-KISAN", category="AGRICULTURE")
    s2 = make_test_scheme("NSP Scholarship", category="EDUCATION")
    s3 = make_test_scheme("Ayushman Bharat", category="HEALTHCARE")

    filtered = SchemeFilterService.filter_schemes([s1, s2, s3], category="AGRICULTURE")
    assert len(filtered) == 1
    assert filtered[0].scheme_name == "PM-KISAN"

    # Case insensitivity
    filtered_lower = SchemeFilterService.filter_schemes([s1, s2, s3], category="education")
    assert len(filtered_lower) == 1
    assert filtered_lower[0].scheme_name == "NSP Scholarship"


def test_filter_by_persona_and_general_schemes():
    """
    Persona filter matches target_persona, citizen_type rules, and general schemes
    unless the general scheme has a mandatory restriction to another persona.
    """
    s_farmer = make_test_scheme("PM-KISAN", persona="FARMER")
    s_student = make_test_scheme("NSP Scholarship", persona="STUDENT")
    s_general = make_test_scheme("Ayushman Bharat", persona="GENERAL")

    # Filter for FARMER
    farmer_schemes = SchemeFilterService.filter_schemes([s_farmer, s_student, s_general], persona="FARMER")
    names = {s.scheme_name for s in farmer_schemes}
    assert "PM-KISAN" in names
    assert "Ayushman Bharat" in names  # General scheme applies broadly
    assert "NSP Scholarship" not in names  # Student-specific scheme excluded

    # Filter for STUDENT
    student_schemes = SchemeFilterService.filter_schemes([s_farmer, s_student, s_general], persona="STUDENT")
    names = {s.scheme_name for s in student_schemes}
    assert "NSP Scholarship" in names
    assert "Ayushman Bharat" in names
    assert "PM-KISAN" not in names


def test_filter_by_income_threshold():
    """
    Income filter:
    - Schemes with no income cap match all income levels.
    - Schemes with max income cap (annual_income <= X) exclude citizens earning > X.
    """
    s_no_cap = make_test_scheme("Open Scheme", rules=[])
    s_cap_200k = make_test_scheme("Microcredit Scheme", rules=[{"parameter": "annual_income", "operator": "<=", "value": "200000"}])
    s_cap_500k = make_test_scheme("Middle Income Scheme", rules=[{"parameter": "annual_income", "operator": "<=", "value": "500000"}])

    all_schemes = [s_no_cap, s_cap_200k, s_cap_500k]

    # Citizen earns 150,000 (below both caps)
    res_150k = SchemeFilterService.filter_schemes(all_schemes, income=150000)
    assert len(res_150k) == 3

    # Citizen earns 200,000 (exact boundary)
    res_200k = SchemeFilterService.filter_schemes(all_schemes, income=200000)
    assert len(res_200k) == 3

    # Citizen earns 250,000 (exceeds 200k cap)
    res_250k = SchemeFilterService.filter_schemes(all_schemes, income=250000)
    assert len(res_250k) == 2
    names_250k = {s.scheme_name for s in res_250k}
    assert "Microcredit Scheme" not in names_250k
    assert "Open Scheme" in names_250k
    assert "Middle Income Scheme" in names_250k

    # Citizen earns 600,000 (exceeds both caps)
    res_600k = SchemeFilterService.filter_schemes(all_schemes, income=600000)
    assert len(res_600k) == 1
    assert res_600k[0].scheme_name == "Open Scheme"


def test_filter_by_age_boundaries():
    """
    Age filter:
    - Schemes requiring age >= 60 exclude young applicants.
    - Schemes requiring age <= 35 exclude older applicants.
    - Unrestricted schemes match all ages.
    """
    s_senior = make_test_scheme("Old Age Pension", rules=[{"parameter": "age", "operator": ">=", "value": "60"}])
    s_youth = make_test_scheme("Youth Fellowship", rules=[{"parameter": "age", "operator": "<=", "value": "35"}])
    s_adult = make_test_scheme("Adult Work Scheme", rules=[
        {"parameter": "age", "operator": ">=", "value": "18"},
        {"parameter": "age", "operator": "<=", "value": "60"},
    ])
    s_open = make_test_scheme("Universal Health", rules=[])

    schemes = [s_senior, s_youth, s_adult, s_open]

    # Age 25
    res_25 = SchemeFilterService.filter_schemes(schemes, age=25)
    names_25 = {s.scheme_name for s in res_25}
    assert "Old Age Pension" not in names_25
    assert "Youth Fellowship" in names_25
    assert "Adult Work Scheme" in names_25
    assert "Universal Health" in names_25

    # Age 65
    res_65 = SchemeFilterService.filter_schemes(schemes, age=65)
    names_65 = {s.scheme_name for s in res_65}
    assert "Old Age Pension" in names_65
    assert "Youth Fellowship" not in names_65
    assert "Adult Work Scheme" not in names_65
    assert "Universal Health" in names_65

    # Age 17 (minor)
    res_17 = SchemeFilterService.filter_schemes(schemes, age=17)
    names_17 = {s.scheme_name for s in res_17}
    assert "Adult Work Scheme" not in names_17
    assert "Old Age Pension" not in names_17
    assert "Youth Fellowship" in names_17
    assert "Universal Health" in names_17


def test_filter_by_state_nationwide_and_state_specific():
    """
    POLICY SEMANTICS:
    Nationwide schemes (no state restriction) MUST be included when any state is selected.
    State-specific schemes only match the selected state.
    """
    s_nationwide = make_test_scheme("PM-KISAN (Nationwide)", rules=[])
    s_mh_only = make_test_scheme("Maharashtra Krishi Yojana", rules=[{"parameter": "state", "operator": "==", "value": "MAHARASHTRA"}])
    s_up_only = make_test_scheme("UP Kisan Rahat", rules=[{"parameter": "state", "operator": "==", "value": "UTTAR PRADESH"}])

    all_schemes = [s_nationwide, s_mh_only, s_up_only]

    # Filter for MAHARASHTRA
    mh_results = SchemeFilterService.filter_schemes(all_schemes, state="MAHARASHTRA")
    mh_names = {s.scheme_name for s in mh_results}
    assert "PM-KISAN (Nationwide)" in mh_names  # Nationwide must be included
    assert "Maharashtra Krishi Yojana" in mh_names  # State-specific matches
    assert "UP Kisan Rahat" not in mh_names  # Other state excluded

    # Filter for UTTAR PRADESH
    up_results = SchemeFilterService.filter_schemes(all_schemes, state="UTTAR PRADESH")
    up_names = {s.scheme_name for s in up_results}
    assert "PM-KISAN (Nationwide)" in up_names
    assert "UP Kisan Rahat" in up_names
    assert "Maharashtra Krishi Yojana" not in up_names


def test_search_by_name_and_keywords():
    """Search matches query against scheme name, description, benefits, department, category."""
    s1 = make_test_scheme("PM Ujjwala Yojana", category="ENERGY")
    s1.description = "Deposit-free LPG connections to poor women"
    s1.benefit_description = "Free cylinder and gas stove"

    s2 = make_test_scheme("PM Awas Yojana", category="HOUSING")
    s2.description = "Pucca house construction subsidy"

    # Search by cylinder keyword (found in benefit_description)
    res_cylinder = SchemeFilterService.filter_schemes([s1, s2], q="cylinder")
    assert len(res_cylinder) == 1
    assert res_cylinder[0].scheme_name == "PM Ujjwala Yojana"

    # Search by house keyword (found in description)
    res_house = SchemeFilterService.filter_schemes([s1, s2], q="house")
    assert len(res_house) == 1
    assert res_house[0].scheme_name == "PM Awas Yojana"

    # Multi-word search
    res_lpg = SchemeFilterService.filter_schemes([s1, s2], q="free lpg")
    assert len(res_lpg) == 1
    assert res_lpg[0].scheme_name == "PM Ujjwala Yojana"


def test_combined_filters():
    """Verify combined filters (persona + income + state + age + category + search)."""
    s1 = make_test_scheme(
        "PM-KISAN",
        category="AGRICULTURE",
        persona="FARMER",
        rules=[{"parameter": "annual_income", "operator": "<=", "value": "300000"}],
    )
    s2 = make_test_scheme(
        "NSP Scholarship",
        category="EDUCATION",
        persona="STUDENT",
        rules=[{"parameter": "annual_income", "operator": "<=", "value": "250000"}],
    )
    s3 = make_test_scheme(
        "Maharashtra Farmer Solar Subsidy",
        category="AGRICULTURE",
        persona="FARMER",
        rules=[
            {"parameter": "annual_income", "operator": "<=", "value": "300000"},
            {"parameter": "state", "operator": "==", "value": "MAHARASHTRA"},
        ],
    )

    schemes = [s1, s2, s3]

    # Combine: AGRICULTURE + FARMER + income 200,000 + MAHARASHTRA
    match = SchemeFilterService.filter_schemes(
        schemes,
        category="AGRICULTURE",
        persona="FARMER",
        income=200000,
        state="MAHARASHTRA",
    )
    names = {s.scheme_name for s in match}
    assert "PM-KISAN" in names  # Nationwide agriculture scheme
    assert "Maharashtra Farmer Solar Subsidy" in names  # Local agriculture scheme
    assert "NSP Scholarship" not in names  # Wrong category & persona


def test_ast_disjunction_never_falsely_excludes():
    """
    CRITICAL AST SAFETY REQUIREMENT:
    In an AST rule tree with an OR node (e.g. age >= 60 OR is_disabled == true),
    a young disabled person (age=25) must NOT be excluded by the age filter,
    because satisfying the alternative OR branch grants eligibility!
    """
    ast_tree = {
        "operator": "AND",
        "rules": [
            {
                "operator": "OR",
                "rules": [
                    {"parameter_name": "age", "operator_code": ">=", "threshold_value": "60"},
                    {"parameter_name": "disability_status", "operator_code": "==", "threshold_value": "true"},
                ],
            }
        ],
    }

    ast_scheme = make_test_scheme("Special Assistance Scheme", category="PENSION", rule_tree=ast_tree)

    # Filtering with age=25 must NOT exclude this scheme because disability could satisfy it!
    res = SchemeFilterService.filter_schemes([ast_scheme], age=25)
    assert len(res) == 1
    assert res[0].scheme_name == "Special Assistance Scheme"


# ==============================================================================
# 2. Cache Key & Service Tests
# ==============================================================================

def test_cache_keys_differentiate_by_filters():
    """Cache keys must incorporate filter parameters so filtered and unfiltered lists don't collide."""
    key_all = schemes_all_key()
    key_farmer = schemes_filter_key(persona="FARMER")
    key_student = schemes_filter_key(persona="STUDENT")
    key_age_25 = schemes_filter_key(age=25)
    key_combined = schemes_filter_key(persona="FARMER", state="MAHARASHTRA", income=200000)

    assert key_all != key_farmer
    assert key_farmer != key_student
    assert key_farmer != key_age_25
    assert key_farmer != key_combined


# ==============================================================================
# 3. API Query Parameter & Validation Tests
# ==============================================================================

def test_api_list_schemes_unfiltered_and_backward_compatible():
    """Existing GET /schemes/ without query parameters returns 200 with SchemeResponse array."""
    from app.database import get_db

    mock_scheme = make_test_scheme("PM-KISAN", category="AGRICULTURE", persona="FARMER")
    mock_db = AsyncMock()

    async def override_get_db():
        yield mock_db

    app.dependency_overrides[get_db] = override_get_db

    # Also mock SchemeRepository.get_all_active
    from app.repositories.scheme_repository import SchemeRepository
    from app.services.cache_service import cache_service

    orig_get_all = SchemeRepository.get_all_active
    orig_cache_get = cache_service.get

    async def mock_get_all_active(self, as_of=None):
        return [mock_scheme]

    async def mock_cache_get(*args, **kwargs):
        return None

    SchemeRepository.get_all_active = mock_get_all_active
    cache_service.get = mock_cache_get

    try:
        client = TestClient(app)
        res = client.get("/api/v1/schemes/")
        assert res.status_code == 200
        data = res.json()
        assert isinstance(data, list)
        assert len(data) >= 1
        assert data[0]["scheme_name"] == "PM-KISAN"
    finally:
        SchemeRepository.get_all_active = orig_get_all
        cache_service.get = orig_cache_get
        app.dependency_overrides.pop(get_db, None)


def test_api_explore_alias_route_exists():
    """GET /schemes/explore is available and accepts filter query parameters."""
    from app.database import get_db

    mock_scheme = make_test_scheme("PM-KISAN", category="AGRICULTURE", persona="FARMER")
    mock_db = AsyncMock()

    async def override_get_db():
        yield mock_db

    app.dependency_overrides[get_db] = override_get_db

    from app.repositories.scheme_repository import SchemeRepository
    orig_get_all = SchemeRepository.get_all_active

    async def mock_get_all_active(self, as_of=None):
        return [mock_scheme]

    SchemeRepository.get_all_active = mock_get_all_active

    try:
        client = TestClient(app)
        res = client.get("/api/v1/schemes/explore?persona=FARMER&category=AGRICULTURE&age=30&income=150000&state=MAHARASHTRA&q=kisan")
        assert res.status_code == 200
        data = res.json()
        assert isinstance(data, list)
        assert len(data) == 1
        assert data[0]["scheme_name"] == "PM-KISAN"
    finally:
        SchemeRepository.get_all_active = orig_get_all
        app.dependency_overrides.pop(get_db, None)


def test_api_query_validation_rejects_negative_age_or_income():
    """FastAPI validation rejects invalid age or income parameters with 422 Unprocessable Entity."""
    client = TestClient(app)

    # Negative age
    res_neg_age = client.get("/api/v1/schemes/?age=-5")
    assert res_neg_age.status_code == 422

    # Absurd age > 130
    res_high_age = client.get("/api/v1/schemes/?age=150")
    assert res_high_age.status_code == 422

    # Negative income
    res_neg_income = client.get("/api/v1/schemes/?income=-1000")
    assert res_neg_income.status_code == 422


def test_search_alias_parameter_and_nonexistent_search():
    """Both ?q= and ?search= work as search aliases, and nonexistent query returns empty array."""
    from app.database import get_db
    from app.repositories.scheme_repository import SchemeRepository
    from app.services.cache_service import cache_service

    kisan_scheme = make_test_scheme("PM-KISAN", category="AGRICULTURE", persona="FARMER")
    other_scheme = make_test_scheme("National Old Age Pension", category="PENSION", persona="SENIOR")

    mock_db = AsyncMock()
    async def override_get_db():
        yield mock_db

    app.dependency_overrides[get_db] = override_get_db
    orig_get_all = SchemeRepository.get_all_active
    orig_cache_get = cache_service.get

    async def mock_get_all_active(self, as_of=None):
        return [kisan_scheme, other_scheme]

    async def mock_cache_get(*args, **kwargs):
        return None

    SchemeRepository.get_all_active = mock_get_all_active
    cache_service.get = mock_cache_get

    try:
        client = TestClient(app)

        # Test 1: ?q=kisan returns only PM-KISAN
        r1 = client.get("/api/v1/schemes/explore?q=kisan")
        assert r1.status_code == 200
        data1 = r1.json()
        assert len(data1) == 1
        assert data1[0]["scheme_name"] == "PM-KISAN"

        # Test 2: ?search=kisan (alias) also returns only PM-KISAN
        r2 = client.get("/api/v1/schemes/explore?search=kisan")
        assert r2.status_code == 200
        data2 = r2.json()
        assert len(data2) == 1
        assert data2[0]["scheme_name"] == "PM-KISAN"

        # Test 3: ?q=nonexistent returns zero schemes
        r3 = client.get("/api/v1/schemes/explore?q=nonexistentxyz123")
        assert r3.status_code == 200
        assert r3.json() == []
    finally:
        SchemeRepository.get_all_active = orig_get_all
        cache_service.get = orig_cache_get
        app.dependency_overrides.pop(get_db, None)


def test_state_specific_vs_nationwide_filtering():
    """State-specific schemes are excluded by other states; nationwide schemes match all states."""
    from app.services.scheme_filter_service import SchemeFilterService

    # Maharashtra state scholarship
    mh_scheme = make_test_scheme(
        "Maharashtra Post-Matric",
        category="EDUCATION",
        rules=[{"parameter": "state", "operator": "==", "value": "Maharashtra"}],
    )
    # Central nationwide scheme (no state rule)
    central_scheme = make_test_scheme(
        "Central Merit Scholarship",
        category="EDUCATION",
        rules=[{"parameter": "annual_income", "operator": "<=", "value": 250000}],
    )

    # Filtering with state=Maharashtra: both match
    assert SchemeFilterService.matches_scheme(mh_scheme, state="Maharashtra") is True
    assert SchemeFilterService.matches_scheme(central_scheme, state="Maharashtra") is True

    # Filtering with state=Kerala: Maharashtra scheme is excluded, Central scheme still matches
    assert SchemeFilterService.matches_scheme(mh_scheme, state="Kerala") is False
    assert SchemeFilterService.matches_scheme(central_scheme, state="Kerala") is True


def test_restrictive_income_and_age_boundaries():
    """Income ceiling and age boundary rules strictly filter out non-qualifying applicants."""
    from app.services.scheme_filter_service import SchemeFilterService

    scheme = make_test_scheme(
        "Youth Income-Capped Grant",
        rules=[
            {"parameter": "annual_income", "operator": "<=", "value": 100000},
            {"parameter": "age", "operator": ">=", "value": 18},
            {"parameter": "age", "operator": "<=", "value": 25},
        ],
    )

    # Within boundaries
    assert SchemeFilterService.matches_scheme(scheme, income=50000, age=20) is True
    assert SchemeFilterService.matches_scheme(scheme, income=100000, age=25) is True

    # Income exceeds ceiling (disqualified)
    assert SchemeFilterService.matches_scheme(scheme, income=100001, age=20) is False
    assert SchemeFilterService.matches_scheme(scheme, income=250000, age=20) is False

    # Age below minimum (disqualified)
    assert SchemeFilterService.matches_scheme(scheme, income=50000, age=17) is False

    # Age above maximum (disqualified)
    assert SchemeFilterService.matches_scheme(scheme, income=50000, age=26) is False


def test_pagination_beyond_100_schemes():
    """Pagination parameters skip and limit correctly slice in-memory filtered records."""
    from app.services.scheme_filter_service import SchemeFilterService

    # Generate 150 mock schemes
    schemes = [
        make_test_scheme(f"Mock Scheme {i:03d}", category="AGRICULTURE", persona="FARMER")
        for i in range(150)
    ]

    filtered = SchemeFilterService.filter_schemes(schemes, persona="FARMER")
    assert len(filtered) == 150

    page_1 = SchemeFilterService.filter_schemes(schemes, persona="FARMER", skip=0, limit=100)
    assert len(page_1) == 100
    assert page_1[0].scheme_name == "Mock Scheme 000"
    assert page_1[99].scheme_name == "Mock Scheme 099"

    page_2 = SchemeFilterService.filter_schemes(schemes, persona="FARMER", skip=100, limit=100)
    assert len(page_2) == 50
    assert page_2[0].scheme_name == "Mock Scheme 100"
    assert page_2[49].scheme_name == "Mock Scheme 149"
