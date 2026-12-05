"""
Tests for RuleDiffService and deterministic AST diff computation (Phase 3D.3 Part 1 & Part 2).

Covers:
1. Added condition (e.g. A AND B -> A AND B AND C).
2. Removed condition (e.g. A AND B AND C -> A AND B).
3. Modified operator (e.g. >= to >).
4. Modified value (e.g. 200000 to 250000).
5. Logic operator change (root AND -> OR).
6. Nested logic change (e.g. child group OR -> AND).
7. Initial publication / no active version (is_initial_version=True, has_changes=True).
8. Exact no-op (has_changes=False, candidate_hash == current_hash).
9. Deterministic hash across repeated invocations and key orderings.
10. Child-order hash behavior (order is preserved; different orders produce different hashes).
"""

from __future__ import annotations

import json
import pytest

from app.services.rule_diff_service import RuleDiffService
from app.utils.rule_hash import hash_rule_tree


def _make_condition(param: str, op: str, val: str, unit: str | None = None, desc: str | None = None) -> dict:
    return {
        "type": "condition",
        "parameter_name": param,
        "operator": op,
        "required_value": val,
        "unit": unit,
        "rule_description": desc or f"{param} {op} {val}",
    }


def _make_group(operator: str, children: list, name: str = "Root Group") -> dict:
    return {
        "type": "group",
        "operator": operator,
        "group_name": name,
        "children": children,
    }


@pytest.fixture
def diff_service():
    # compute_tree_diff does not require an active DB session
    return RuleDiffService(db=None)  # type: ignore[arg-type]


def test_diff_added_condition(diff_service):
    """Adding a condition reports ADDED and has_changes=True."""
    cond_a = _make_condition("age", ">=", "18")
    cond_b = _make_condition("annual_income", "<=", "200000", unit="INR")
    cond_c = _make_condition("citizen_type", "==", "FARMER")

    old_tree = _make_group("AND", [cond_a, cond_b])
    new_tree = _make_group("AND", [cond_a, cond_b, cond_c])

    res = diff_service.compute_tree_diff(old_tree, new_tree)
    assert res["has_changes"] is True
    assert res["is_initial_version"] is False

    added_items = [c for c in res["condition_changes"] if c.change_type == "ADDED"]
    assert len(added_items) == 1
    assert added_items[0].parameter_name == "citizen_type"
    assert added_items[0].new_value == "FARMER"


def test_diff_removed_condition(diff_service):
    """Removing a condition reports REMOVED and has_changes=True."""
    cond_a = _make_condition("age", ">=", "18")
    cond_b = _make_condition("annual_income", "<=", "200000")
    cond_c = _make_condition("gender", "==", "FEMALE")

    old_tree = _make_group("AND", [cond_a, cond_b, cond_c])
    new_tree = _make_group("AND", [cond_a, cond_b])

    res = diff_service.compute_tree_diff(old_tree, new_tree)
    assert res["has_changes"] is True
    removed_items = [c for c in res["condition_changes"] if c.change_type == "REMOVED"]
    assert len(removed_items) == 1
    assert removed_items[0].parameter_name == "gender"
    assert removed_items[0].old_value == "FEMALE"


def test_diff_modified_operator(diff_service):
    """Changing condition operator (>= to >) reports MODIFIED."""
    old_tree = _make_group("AND", [_make_condition("age", ">=", "60")])
    new_tree = _make_group("AND", [_make_condition("age", ">", "60")])

    res = diff_service.compute_tree_diff(old_tree, new_tree)
    assert res["has_changes"] is True
    modified_items = [c for c in res["condition_changes"] if c.change_type == "MODIFIED"]
    assert len(modified_items) == 1
    assert modified_items[0].parameter_name == "age"
    assert modified_items[0].old_operator == ">="
    assert modified_items[0].new_operator == ">"


def test_diff_modified_value(diff_service):
    """Changing condition threshold value reports MODIFIED with before and after."""
    old_tree = _make_group("AND", [_make_condition("annual_income", "<=", "200000", unit="INR")])
    new_tree = _make_group("AND", [_make_condition("annual_income", "<=", "250000", unit="INR")])

    res = diff_service.compute_tree_diff(old_tree, new_tree)
    assert res["has_changes"] is True
    modified_items = [c for c in res["condition_changes"] if c.change_type == "MODIFIED"]
    assert len(modified_items) == 1
    assert modified_items[0].parameter_name == "annual_income"
    assert modified_items[0].old_value == "200000"
    assert modified_items[0].new_value == "250000"


def test_diff_logic_operator_change(diff_service):
    """Changing root operator from AND to OR reports logic change."""
    cond_a = _make_condition("is_bpl_card_holder", "==", "true")
    cond_b = _make_condition("annual_income", "<=", "100000")

    old_tree = _make_group("AND", [cond_a, cond_b])
    new_tree = _make_group("OR", [cond_a, cond_b])

    res = diff_service.compute_tree_diff(old_tree, new_tree)
    assert res["has_changes"] is True
    assert len(res["logic_changes"]) == 1
    assert "Root group logic combining changed from AND to OR" in res["logic_changes"][0]


def test_diff_nested_logic_change(diff_service):
    """Changing nested child group operator from OR to AND reports sub-group logic change."""
    cond_a = _make_condition("state", "==", "Maharashtra")
    cond_b = _make_condition("social_category", "==", "SC")
    cond_c = _make_condition("social_category", "==", "ST")

    # A AND (B OR C)
    old_tree = _make_group("AND", [
        cond_a,
        _make_group("OR", [cond_b, cond_c], name="Category Group"),
    ])
    # A AND (B AND C)
    new_tree = _make_group("AND", [
        cond_a,
        _make_group("AND", [cond_b, cond_c], name="Category Group"),
    ])

    res = diff_service.compute_tree_diff(old_tree, new_tree)
    assert res["has_changes"] is True
    assert any("Category Group" in lc and "OR to AND" in lc for lc in res["logic_changes"])


def test_diff_initial_publication_no_active_version(diff_service):
    """When current_tree is None, diff reports initial publication and all conditions ADDED."""
    cond_a = _make_condition("age", ">=", "18")
    cond_b = _make_condition("annual_income", "<=", "200000")
    candidate_tree = _make_group("AND", [cond_a, cond_b])

    res = diff_service.compute_tree_diff(None, candidate_tree)
    assert res["is_initial_version"] is True
    assert res["has_changes"] is True
    assert res["current_hash"] is None
    assert len(res["condition_changes"]) == 2
    assert all(c.change_type == "ADDED" for c in res["condition_changes"])
    assert "Initial rule version publication" in res["summary"]


def test_diff_exact_noop(diff_service):
    """Identical candidate and active trees report has_changes=False."""
    cond_a = _make_condition("age", ">=", "18")
    cond_b = _make_condition("annual_income", "<=", "200000")
    tree_1 = _make_group("AND", [cond_a, cond_b])
    tree_2 = _make_group("AND", [cond_a, cond_b])

    res = diff_service.compute_tree_diff(tree_1, tree_2)
    assert res["has_changes"] is False
    assert res["candidate_hash"] == res["current_hash"]
    assert all(c.change_type == "UNCHANGED" for c in res["condition_changes"])
    assert "No changes detected" in res["summary"]


def test_deterministic_tree_hash():
    """Hash remains identical regardless of key order in dictionary."""
    tree_a = {
        "type": "group",
        "operator": "AND",
        "children": [
            {"type": "condition", "parameter_name": "age", "operator": ">=", "required_value": "18"}
        ],
    }
    tree_b = {
        "children": [
            {"required_value": "18", "operator": ">=", "parameter_name": "age", "type": "condition"}
        ],
        "operator": "AND",
        "type": "group",
    }
    assert hash_rule_tree(tree_a) == hash_rule_tree(tree_b)


def test_child_order_hash_behavior():
    """Child order in reviewed trees is preserved (different orders yield different hashes)."""
    cond_1 = {"type": "condition", "parameter_name": "age", "operator": ">=", "required_value": "18"}
    cond_2 = {"type": "condition", "parameter_name": "gender", "operator": "==", "required_value": "FEMALE"}

    tree_order_1 = {"type": "group", "operator": "AND", "children": [cond_1, cond_2]}
    tree_order_2 = {"type": "group", "operator": "AND", "children": [cond_2, cond_1]}

    hash_1 = hash_rule_tree(tree_order_1)
    hash_2 = hash_rule_tree(tree_order_2)

    assert hash_1 != hash_2, "Reviewed order must be preserved: different child orders must produce different hashes"
