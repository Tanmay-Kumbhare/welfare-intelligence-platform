"""
AST Eligibility Evaluator — Phase 2 Modular Engine.

Evaluates versioned AST (Abstract Syntax Tree) rule trees against citizen profiles.
Produces explainable, deterministic three-valued (Kleene) eligibility outcomes:
  - ELIGIBLE
  - NOT_ELIGIBLE
  - INSUFFICIENT_INFORMATION

Supported Logical Nodes:
  - AND: Any FAIL -> FAIL; All PASS -> PASS; Otherwise UNKNOWN.
  - OR:  Any PASS -> PASS; All FAIL -> FAIL; Otherwise UNKNOWN.
  - NOT: PASS -> FAIL; FAIL -> PASS; UNKNOWN -> UNKNOWN.

Requirement Modes:
  - ELIGIBILITY (default): standard eligibility group.
  - EXCLUSION: disqualification condition (PASS -> NOT_ELIGIBLE; FAIL -> PASS; UNKNOWN -> UNKNOWN).

Supported Comparison Operators:
  - EQ, ==, =
  - NEQ, !=
  - LT, <
  - LTE, <=
  - GT, >
  - GTE, >=
  - IN, NOT_IN
  - EXISTS, NOT_EXISTS
  - DATE_BEFORE, DATE_ON_OR_BEFORE, DATE_AFTER, DATE_ON_OR_AFTER
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from app.models.citizen import CitizenMaster

logger = logging.getLogger(__name__)

# Node Statuses
STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_MALFORMED = "MALFORMED"

# Scheme Statuses
SCHEME_ELIGIBLE = "ELIGIBLE"
SCHEME_NOT_ELIGIBLE = "NOT_ELIGIBLE"
SCHEME_INSUFFICIENT_INFORMATION = "INSUFFICIENT_INFORMATION"

MAX_AST_DEPTH = 30


class AstEvaluationError(Exception):
    """Raised when an AST structure is invalid or malformed."""
    pass


class AstEvaluator:
    """Evaluates hierarchical AST rule expressions with Kleene three-valued logic."""

    def __init__(self, parameter_resolver=None) -> None:
        """
        parameter_resolver: callable(citizen, parameter_name, facts_dict=None) -> Any.
        If omitted, defaults to EligibilityEngine()._resolve_parameter.
        """
        if parameter_resolver is not None:
            self._resolve_parameter = parameter_resolver
        else:
            from app.services.eligibility_engine import EligibilityEngine
            self._resolve_parameter = EligibilityEngine()._resolve_parameter

    def evaluate_tree(
        self,
        tree: Any,
        citizen: CitizenMaster,
        facts_dict: Optional[Dict[str, Any]] = None,
        scheme_name: str = "Welfare Scheme",
        group_combining_operator: str = "AND",
        rule_version: Any | None = None,
    ) -> Tuple[bool, Dict[str, Any], str]:
        """
        Evaluate an AST rule tree for a citizen.
        Supports both CandidateGroup/CandidateCondition schemas and extended AST rule trees.
        Returns:
            (overall_result: bool, evaluation_details: dict, reason: str)
        """
        diagnostics: List[str] = []
        leaf_results: List[Dict[str, Any]] = []

        if hasattr(tree, "model_dump"):
            tree = tree.model_dump(mode="json")
        elif hasattr(tree, "dict"):
            tree = tree.dict()

        if not isinstance(tree, (dict, list)):
            diag = f"Malformed AST: Root must be a dictionary or list, got {type(tree).__name__}."
            diagnostics.append(diag)
            return self._build_malformed_response(scheme_name, diagnostics)

        # Normalize root:
        # 1. List of rules/groups -> implicit AND group
        # 2. Dict with "groups" list (e.g. RuleExtractionAST) -> wrap into Root group
        if isinstance(tree, list):
            tree = {
                "type": "group",
                "group_name": "Root",
                "operator": "AND",
                "logical_operator": "AND",
                "requirement_type": "ELIGIBILITY",
                "rules": tree,
            }
        elif (
            "groups" in tree
            and "type" not in tree
            and "operator" not in tree
            and "logical_operator" not in tree
            and "combining_operator" not in tree
        ):
            tree = {
                "type": "group",
                "group_name": "Root",
                "operator": group_combining_operator or "AND",
                "children": tree["groups"],
            }

        try:
            node_status, evaluated_node = self._evaluate_node(
                tree, citizen, facts_dict, depth=0, diagnostics=diagnostics, leaf_results=leaf_results
            )
        except AstEvaluationError as err:
            diagnostics.append(str(err))
            return self._build_malformed_response(scheme_name, diagnostics)

        # Determine overall scheme status from the root node
        if node_status == STATUS_MALFORMED:
            scheme_status = SCHEME_NOT_ELIGIBLE
            overall_result = False
        elif node_status == STATUS_PASS:
            scheme_status = SCHEME_ELIGIBLE
            overall_result = True
        elif node_status == STATUS_FAIL:
            scheme_status = SCHEME_NOT_ELIGIBLE
            overall_result = False
        else:  # STATUS_UNKNOWN
            scheme_status = SCHEME_INSUFFICIENT_INFORMATION
            overall_result = False

        # Partition leaf counts & weights
        total_rules = len(leaf_results)
        passed_rules_count = sum(1 for r in leaf_results if r["status"] == STATUS_PASS)
        failed_rules_count = sum(1 for r in leaf_results if r["status"] == STATUS_FAIL)
        missing_rules_count = sum(1 for r in leaf_results if r["status"] == STATUS_UNKNOWN)
        total_weight = sum(r.get("weight", 5) for r in leaf_results)
        passed_weight = sum(r.get("weight", 5) for r in leaf_results if r["status"] == STATUS_PASS)

        matched_rules: List[str] = [
            r.get("description") or r.get("parameter") or "Criterion"
            for r in leaf_results
            if r["status"] == STATUS_PASS
        ]

        # Collect active blockers for failed/unknown diagnostics (preserves OR short-circuit)
        failed_rules: List[str] = []
        unknown_rules: List[str] = []
        failed_mandatory_rules: List[str] = []
        if not overall_result:
            blockers = self._collect_ast_blockers(evaluated_node)
            seen_failed: Set[str] = set()
            seen_unknown: Set[str] = set()
            for b in blockers:
                desc = b.get("description") or b.get("parameter") or "Criterion"
                if b.get("status") == STATUS_UNKNOWN or b.get("is_missing"):
                    desc_unknown = f"{desc} (Not provided)"
                    if desc_unknown not in seen_unknown:
                        seen_unknown.add(desc_unknown)
                        unknown_rules.append(desc_unknown)
                else:
                    if desc not in seen_failed:
                        seen_failed.add(desc)
                        failed_rules.append(desc)
                        failed_mandatory_rules.append(desc)

        # Extract deterministic missing critical facts when INSUFFICIENT_INFORMATION
        missing_critical_facts: List[str] = []
        if scheme_status == SCHEME_INSUFFICIENT_INFORMATION:
            seen_facts: Set[str] = set()
            self._collect_critical_missing_facts(evaluated_node, seen_facts, missing_critical_facts)

        # Rule match score & weighted match score (eligible citizens aren't penalized for unused OR branches)
        if scheme_status == SCHEME_ELIGIBLE:
            rule_match_score = 100.0 if total_rules > 0 else 0.0
            match_score = 100
        else:
            rule_match_score = (
                round((passed_rules_count / total_rules) * 100.0, 1)
                if total_rules > 0
                else 0.0
            )
            match_score = (
                round((passed_weight / total_weight) * 100)
                if total_weight > 0
                else 0
            )

        # Construct human-readable reason
        if diagnostics:
            reason = f"Evaluation failed due to malformed rule specification: {'; '.join(diagnostics)}"
        elif scheme_status == SCHEME_ELIGIBLE:
            reason = f"Citizen meets all criteria for {scheme_name}."
        elif scheme_status == SCHEME_INSUFFICIENT_INFORMATION:
            if missing_critical_facts:
                facts_display = ", ".join(missing_critical_facts)
                reason = f"Eligibility cannot be determined: missing information for {facts_display}."
            else:
                reason = "Eligibility cannot be determined due to missing profile information."
        else:
            if failed_rules:
                reason = f"Does not meet criteria: {', '.join(failed_rules)}"
            elif total_rules == 0:
                reason = f"No valid eligibility criteria defined for {scheme_name}."
            else:
                reason = f"Does not meet criteria for {scheme_name}."

        groups_compat = self._build_legacy_compatible_groups(evaluated_node)

        version_id_str = None
        version_num = None
        if rule_version is not None:
            raw_vid = getattr(rule_version, "version_id", None)
            version_id_str = str(raw_vid) if raw_vid is not None else None
            version_num = getattr(rule_version, "version_number", None)

        evaluation_details = {
            "overall_result": overall_result,
            "eligibility_status": scheme_status,
            "missing_critical_facts": missing_critical_facts,
            "match_score": match_score,
            "rule_match_score": rule_match_score,
            "total_rules": total_rules,
            "passed_rules": passed_rules_count,
            "passed_rules_count": passed_rules_count,
            "failed_rules_count": failed_rules_count,
            "missing_rules_count": missing_rules_count,
            "total_weight": total_weight,
            "passed_weight": passed_weight,
            "matched_rules": matched_rules,
            "failed_rules": failed_rules,
            "unknown_rules": unknown_rules,
            "failed_mandatory_rules": failed_mandatory_rules,
            "group_combining_operator": group_combining_operator,
            "groups": groups_compat,
            "ast_evaluation": evaluated_node,
            "rule_tree_outcome": evaluated_node,
            "evaluation_type": "AST",
            "engine_version": "v2.ast",
            "rule_version_id": version_id_str,
            "scheme_version_number": version_num,
            "ast_diagnostics": diagnostics,
        }

        return overall_result, evaluation_details, reason

    def _evaluate_node(
        self,
        node: Any,
        citizen: CitizenMaster,
        facts_dict: Optional[Dict[str, Any]],
        depth: int,
        diagnostics: List[str],
        leaf_results: List[Dict[str, Any]],
    ) -> Tuple[str, Dict[str, Any]]:
        """Recursively evaluates a logical group node or leaf comparison node."""
        if depth > MAX_AST_DEPTH:
            raise AstEvaluationError(f"Maximum AST depth exceeded ({MAX_AST_DEPTH}). Potential cycle detected.")

        if hasattr(node, "model_dump"):
            node = node.model_dump(mode="json")
        elif hasattr(node, "dict"):
            node = node.dict()

        if not isinstance(node, dict):
            diag = f"Invalid node type: expected dict, got {type(node).__name__}."
            diagnostics.append(diag)
            return STATUS_MALFORMED, {"status": STATUS_MALFORMED, "error": diag}

        # Check if node is explicitly typed as a group or specifies a logical operator
        node_type = str(node.get("type", "")).lower()
        log_op = (
            node.get("logical_operator")
            or node.get("operator")
            or node.get("combining_operator")
            or (node.get("type") if str(node.get("type", "")).upper() in ("AND", "OR", "NOT") else None)
        )
        if node_type == "group" or (
            isinstance(log_op, str) and log_op.upper() in ("AND", "OR", "NOT")
        ):
            op_upper = str(log_op or "").upper()
            if op_upper not in ("AND", "OR", "NOT"):
                diag = f"Malformed logical node: unsupported logical operator '{log_op}'."
                diagnostics.append(diag)
                return STATUS_MALFORMED, {"status": STATUS_MALFORMED, "node": node, "error": diag}
            return self._evaluate_logical_node(
                node, op_upper, citizen, facts_dict, depth, diagnostics, leaf_results
            )

        # Check if node is a leaf comparison rule
        param = (
            node.get("parameter_name")
            or node.get("fact_code")
            or node.get("parameter")
        )
        comp_op = (
            node.get("operator_code")
            or node.get("operator")
            or node.get("op")
        )

        if param is not None and comp_op is not None:
            return self._evaluate_leaf_rule(
                node, str(param), str(comp_op), citizen, facts_dict, diagnostics, leaf_results
            )

        # Neither a recognized logical node nor a valid leaf rule
        diag = f"Malformed AST node: neither a valid logical group nor a recognized comparison rule: {node}"
        diagnostics.append(diag)
        return STATUS_MALFORMED, {"status": STATUS_MALFORMED, "node": node, "error": diag}

    def _evaluate_logical_node(
        self,
        node: Dict[str, Any],
        log_op: str,
        citizen: CitizenMaster,
        facts_dict: Optional[Dict[str, Any]],
        depth: int,
        diagnostics: List[str],
        leaf_results: List[Dict[str, Any]],
    ) -> Tuple[str, Dict[str, Any]]:
        """Evaluates AND / OR / NOT logical groups with Kleene three-valued logic."""
        req_type = str(node.get("requirement_type", "ELIGIBILITY")).upper()
        group_name = node.get("group_name") or node.get("name") or f"{log_op} Group"

        raw_children = (
            node.get("children")
            or node.get("rules")
            or node.get("conditions")
            or []
        )
        if not isinstance(raw_children, list):
            # Special case for NOT where child might be a single dictionary
            if log_op == "NOT" and isinstance(raw_children, dict):
                raw_children = [raw_children]
            else:
                diag = f"Malformed logical node: children must be a list, got {type(raw_children).__name__}."
                diagnostics.append(diag)
                return STATUS_MALFORMED, {
                    "group_name": group_name,
                    "logical_operator": log_op,
                    "status": STATUS_MALFORMED,
                    "error": diag,
                }

        evaluated_children = []
        child_statuses = []

        for child in raw_children:
            child_st, child_eval = self._evaluate_node(
                child, citizen, facts_dict, depth + 1, diagnostics, leaf_results
            )
            child_statuses.append(child_st)
            evaluated_children.append(child_eval)

        # Kleene Three-Valued Logic
        if log_op == "AND":
            if not child_statuses:
                # An empty AND group cannot grant eligibility
                group_status = STATUS_FAIL
            elif STATUS_FAIL in child_statuses:
                # Decisive failure
                group_status = STATUS_FAIL
            elif STATUS_MALFORMED in child_statuses:
                group_status = STATUS_MALFORMED
            elif all(st == STATUS_PASS for st in child_statuses):
                group_status = STATUS_PASS
            else:
                group_status = STATUS_UNKNOWN

        elif log_op == "OR":
            if not child_statuses:
                group_status = STATUS_FAIL
            elif STATUS_MALFORMED in child_statuses:
                # Malformed AST branches cannot silently grant eligibility
                group_status = STATUS_MALFORMED
            elif STATUS_PASS in child_statuses:
                # Decisive pass
                group_status = STATUS_PASS
            elif all(st == STATUS_FAIL for st in child_statuses):
                group_status = STATUS_FAIL
            else:
                group_status = STATUS_UNKNOWN

        elif log_op == "NOT":
            if not child_statuses:
                diag = "Unary NOT node must contain exactly one child condition."
                diagnostics.append(diag)
                group_status = STATUS_MALFORMED
            elif len(child_statuses) > 1:
                diag = f"Unary NOT node contains {len(child_statuses)} children; expected exactly 1."
                diagnostics.append(diag)
                group_status = STATUS_MALFORMED
            else:
                st = child_statuses[0]
                if st == STATUS_PASS:
                    group_status = STATUS_FAIL
                elif st == STATUS_FAIL:
                    group_status = STATUS_PASS
                elif st == STATUS_UNKNOWN:
                    group_status = STATUS_UNKNOWN
                else:
                    group_status = STATUS_MALFORMED
        else:
            group_status = STATUS_MALFORMED

        # Requirement Type Interpretation:
        # EXCLUSION group:
        # If exclusion condition PASSES -> Disqualified (outcome is FAIL).
        # If exclusion condition FAILS -> Not disqualified (outcome is PASS).
        # If exclusion condition is UNKNOWN -> UNKNOWN.
        effective_status = group_status
        if req_type == "EXCLUSION":
            if group_status == STATUS_PASS:
                effective_status = STATUS_FAIL
            elif group_status == STATUS_FAIL:
                effective_status = STATUS_PASS
            elif group_status == STATUS_UNKNOWN:
                effective_status = STATUS_UNKNOWN

        group_passed = (effective_status == STATUS_PASS)

        evaluated_node = {
            "type": "group",
            "node_id": node.get("node_id"),
            "group_name": group_name,
            "operator": log_op,
            "logical_operator": log_op,
            "requirement_type": req_type,
            "raw_status": group_status,
            "status": effective_status,
            "group_status": effective_status,
            "passed": group_passed,
            "group_passed": group_passed,
            "children": evaluated_children,
        }
        return effective_status, evaluated_node

    def _evaluate_leaf_rule(
        self,
        node: Dict[str, Any],
        param: str,
        comp_op: str,
        citizen: CitizenMaster,
        facts_dict: Optional[Dict[str, Any]],
        diagnostics: List[str],
        leaf_results: List[Dict[str, Any]],
    ) -> Tuple[str, Dict[str, Any]]:
        """Evaluates a leaf parameter comparison rule against citizen facts."""
        req_val = None
        for k in ("required_value", "threshold_value", "value", "value_json", "target_value"):
            if k in node and node[k] is not None:
                req_val = node[k]
                break

        desc = node.get("rule_description") or node.get("description") or f"{param} {comp_op} {req_val}"
        raw_weight = node.get("weight")
        if raw_weight is not None and isinstance(raw_weight, (int, float)) and raw_weight > 0:
            weight = int(raw_weight)
        else:
            from app.services.eligibility_engine import DEFAULT_PARAMETER_WEIGHTS
            weight = DEFAULT_PARAMETER_WEIGHTS.get(param.lower(), 5)

        # 1. Resolve actual parameter value
        try:
            actual_value = self._resolve_parameter(citizen, param, facts_dict=facts_dict)
        except TypeError:
            actual_value = self._resolve_parameter(citizen, param)
        except Exception as e:
            logger.error(f"Error resolving parameter {param}: {e}")
            actual_value = None

        # 2. Check for missing fact (None) vs valid falsy/zero value
        is_missing = (actual_value is None)

        # 3. Apply comparison operator
        status, error_msg = self._apply_ast_operator(actual_value, comp_op, req_val, node.get("data_type"))

        if error_msg:
            diagnostics.append(f"Rule [{desc}]: {error_msg}")

        leaf_record = {
            "type": "condition",
            "node_id": node.get("node_id"),
            "parameter": param,
            "parameter_name": param,
            "actual": actual_value,
            "operator": comp_op,
            "required": req_val,
            "required_value": str(req_val) if req_val is not None else "",
            "passed": (status == STATUS_PASS),
            "is_missing": is_missing,
            "status": status,
            "description": desc,
            "rule_description": desc,
            "weight": weight,
            "error": error_msg,
        }
        leaf_results.append(leaf_record)

        return status, leaf_record

    def _apply_ast_operator(
        self,
        actual: Any,
        operator: str,
        required: Any,
        data_type: Optional[str] = None,
    ) -> Tuple[str, Optional[str]]:
        """
        Applies comparison operator with strict type handling and three-valued logic.
        Returns: (STATUS_PASS | STATUS_FAIL | STATUS_UNKNOWN | STATUS_MALFORMED, error_msg or None)
        """
        op = operator.strip().upper()

        # Handle existence operators (these can evaluate even when actual is None)
        if op in ("EXISTS",):
            return (STATUS_PASS, None) if actual is not None else (STATUS_FAIL, None)
        if op in ("NOT_EXISTS",):
            return (STATUS_PASS, None) if actual is None else (STATUS_FAIL, None)

        # If actual value is None, the rule is UNKNOWN (missing fact)
        if actual is None:
            return STATUS_UNKNOWN, None

        # Normalize operator synonyms
        if op in ("==", "EQ", "="):
            norm_op = "EQ"
        elif op in ("!=", "NEQ"):
            norm_op = "NEQ"
        elif op in ("<", "LT"):
            norm_op = "LT"
        elif op in ("<=", "LTE"):
            norm_op = "LTE"
        elif op in (">", "GT"):
            norm_op = "GT"
        elif op in (">=", "GTE"):
            norm_op = "GTE"
        elif op in ("IN",):
            norm_op = "IN"
        elif op in ("NOT_IN",):
            norm_op = "NOT_IN"
        elif op in ("DATE_BEFORE",):
            norm_op = "DATE_BEFORE"
        elif op in ("DATE_ON_OR_BEFORE",):
            norm_op = "DATE_ON_OR_BEFORE"
        elif op in ("DATE_AFTER",):
            norm_op = "DATE_AFTER"
        elif op in ("DATE_ON_OR_AFTER",):
            norm_op = "DATE_ON_OR_AFTER"
        else:
            return STATUS_MALFORMED, f"Unsupported or unknown operator '{operator}'."

        # Date Comparisons
        if norm_op in ("DATE_BEFORE", "DATE_ON_OR_BEFORE", "DATE_AFTER", "DATE_ON_OR_AFTER"):
            return self._compare_dates(actual, norm_op, required)

        # Set Membership Comparisons (IN, NOT_IN)
        if norm_op in ("IN", "NOT_IN"):
            return self._compare_membership(actual, norm_op, required)

        # Numeric / Boolean / String comparisons
        return self._compare_standard(actual, norm_op, required)

    @staticmethod
    def _compare_standard(actual: Any, op: str, required: Any) -> Tuple[str, Optional[str]]:
        """Handles EQ, NEQ, LT, LTE, GT, GTE comparisons with safe coercion."""
        # For inequality comparisons (LT, LTE, GT, GTE), reject non-numeric strings compared to numbers
        if op in ("LT", "LTE", "GT", "GTE"):
            if isinstance(actual, str):
                try:
                    actual = float(actual)
                except ValueError:
                    return STATUS_MALFORMED, f"Cannot perform inequality comparison '{op}' on non-numeric string '{actual}' with '{required}'."
            elif isinstance(actual, bool):
                return STATUS_MALFORMED, f"Cannot perform inequality comparison '{op}' on boolean value '{actual}'."

        coerced_req = required

        # Safe coercion matching actual type
        try:
            if isinstance(actual, bool):
                if isinstance(required, str):
                    coerced_req = required.strip().upper() in ("TRUE", "1", "YES")
                else:
                    coerced_req = bool(required)
            elif isinstance(actual, int) and not isinstance(actual, bool):
                coerced_req = int(float(required))
            elif isinstance(actual, float):
                coerced_req = float(required)
            elif isinstance(actual, (str, date, datetime)):
                coerced_req = str(required).strip()
            else:
                coerced_req = required
        except (ValueError, TypeError) as err:
            return STATUS_MALFORMED, f"Cannot coerce required value '{required}' to type {type(actual).__name__}: {err}"

        actual_cmp = actual if not isinstance(actual, str) else actual.strip().upper()
        if isinstance(actual, str) and isinstance(coerced_req, str):
            coerced_req = coerced_req.strip().upper()

        try:
            if op == "EQ":
                return (STATUS_PASS, None) if actual_cmp == coerced_req else (STATUS_FAIL, None)
            elif op == "NEQ":
                return (STATUS_PASS, None) if actual_cmp != coerced_req else (STATUS_FAIL, None)
            elif op == "LT":
                return (STATUS_PASS, None) if actual_cmp < coerced_req else (STATUS_FAIL, None)
            elif op == "LTE":
                return (STATUS_PASS, None) if actual_cmp <= coerced_req else (STATUS_FAIL, None)
            elif op == "GT":
                return (STATUS_PASS, None) if actual_cmp > coerced_req else (STATUS_FAIL, None)
            elif op == "GTE":
                return (STATUS_PASS, None) if actual_cmp >= coerced_req else (STATUS_FAIL, None)
        except TypeError as err:
            return STATUS_MALFORMED, f"Incompatible types for comparison {actual} {op} {required}: {err}"

        return STATUS_MALFORMED, f"Unexpected comparison path for {op}"

    @staticmethod
    def _compare_membership(actual: Any, op: str, required: Any) -> Tuple[str, Optional[str]]:
        """Handles IN and NOT_IN with list or comma-separated strings."""
        if isinstance(required, list):
            target_list = [str(x).strip().upper() for x in required]
        elif isinstance(required, str):
            target_list = [x.strip().upper() for x in required.split(",") if x.strip()]
        else:
            return STATUS_MALFORMED, f"Membership required value must be list or string, got {type(required).__name__}"

        actual_str = str(actual).strip().upper()
        is_member = actual_str in target_list

        if op == "IN":
            return (STATUS_PASS, None) if is_member else (STATUS_FAIL, None)
        else:  # NOT_IN
            return (STATUS_PASS, None) if not is_member else (STATUS_FAIL, None)

    @staticmethod
    def _compare_dates(actual: Any, op: str, required: Any) -> Tuple[str, Optional[str]]:
        """Safely parses and compares dates."""
        def parse_date(val: Any) -> Optional[date]:
            if isinstance(val, datetime):
                return val.date()
            if isinstance(val, date):
                return val
            if isinstance(val, str):
                try:
                    return datetime.fromisoformat(val.strip()).date()
                except ValueError:
                    try:
                        return datetime.strptime(val.strip(), "%Y-%m-%d").date()
                    except ValueError:
                        return None
            return None

        act_d = parse_date(actual)
        req_d = parse_date(required)

        if act_d is None or req_d is None:
            return STATUS_MALFORMED, f"Cannot parse date values: actual={actual}, required={required}"

        if op in ("DATE_BEFORE", "<"):
            return (STATUS_PASS, None) if act_d < req_d else (STATUS_FAIL, None)
        elif op in ("DATE_ON_OR_BEFORE", "<="):
            return (STATUS_PASS, None) if act_d <= req_d else (STATUS_FAIL, None)
        elif op in ("DATE_AFTER", ">"):
            return (STATUS_PASS, None) if act_d > req_d else (STATUS_FAIL, None)
        elif op in ("DATE_ON_OR_AFTER", ">="):
            return (STATUS_PASS, None) if act_d >= req_d else (STATUS_FAIL, None)

        return STATUS_MALFORMED, f"Unknown date operator {op}"

    def _collect_ast_blockers(self, node: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Recursively identify leaf rules that actively blocked eligibility.
        Satisfied groups contribute zero blockers so unused OR alternatives are ignored.
        """
        if not isinstance(node, dict) or node.get("passed", False):
            return []

        if node.get("type") == "condition":
            return [node]

        log_op = node.get("logical_operator", "AND")
        req_type = node.get("requirement_type", "ELIGIBILITY")
        eff_status = node.get("status")

        # When NOT or EXCLUSION fails because inner criteria PASSED, the passing inner leaves disqualified it
        if (log_op == "NOT" or req_type == "EXCLUSION") and eff_status == STATUS_FAIL:
            disqualifiers: List[Dict[str, Any]] = []
            for child in node.get("children", []):
                if child.get("type") == "condition" and child.get("status") == STATUS_PASS:
                    disqualifiers.append({**child, "status": STATUS_FAIL, "passed": False})
                elif child.get("status") == STATUS_PASS:
                    disqualifiers.extend(self._collect_passing_leaves(child))
            return disqualifiers

        blockers: List[Dict[str, Any]] = []
        for child in node.get("children", []):
            if not child.get("passed", False):
                blockers.extend(self._collect_ast_blockers(child))
        return blockers

    def _collect_passing_leaves(self, node: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Collect passing leaf nodes under a subtree (used to explain NOT/EXCLUSION disqualifications)."""
        if node.get("type") == "condition":
            return [{**node, "status": STATUS_FAIL, "passed": False}] if node.get("status") == STATUS_PASS else []
        acc: List[Dict[str, Any]] = []
        for child in node.get("children", []):
            acc.extend(self._collect_passing_leaves(child))
        return acc

    def _build_legacy_compatible_groups(self, ast_result: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Synthesize flat groups representation expected by GapAnalysisService and SimulationService.
        For non-exclusion OR groups that evaluated to PASS, unfulfilled alternatives are marked
        passed=True so GapAnalysisService does not report false gaps.
        """
        groups: List[Dict[str, Any]] = []

        def traverse_group(g_node: Dict[str, Any]) -> None:
            if not isinstance(g_node, dict) or g_node.get("type") != "group":
                return

            op = g_node.get("logical_operator") or g_node.get("operator", "AND")
            req_type = g_node.get("requirement_type", "ELIGIBILITY")
            g_passed = g_node.get("passed", False)
            rules = []

            for child in g_node.get("children", []):
                if child.get("type") == "condition":
                    r_copy = dict(child)
                    if op == "OR" and req_type != "EXCLUSION" and g_passed and not r_copy.get("passed"):
                        r_copy["passed"] = True
                        r_copy["status"] = STATUS_PASS
                    rules.append(r_copy)

            if rules:
                groups.append({
                    "group_name": g_node.get("group_name", "Group"),
                    "intra_group_operator": op,
                    "group_passed": g_passed,
                    "rules": rules,
                })

            for child in g_node.get("children", []):
                if isinstance(child, dict) and child.get("type") == "group":
                    traverse_group(child)

        traverse_group(ast_result)
        if not groups and ast_result.get("type") == "condition":
            groups.append({
                "group_name": "Root",
                "intra_group_operator": "AND",
                "group_passed": ast_result.get("passed", False),
                "rules": [dict(ast_result)],
            })
        return groups

    def _collect_critical_missing_facts(
        self,
        node: Dict[str, Any],
        seen_facts: Set[str],
        missing_facts: List[str],
    ) -> None:
        """Recursively extracts missing facts that contributed to INSUFFICIENT_INFORMATION."""
        if not isinstance(node, dict):
            return

        # Leaf node
        if "parameter" in node and node.get("status") == STATUS_UNKNOWN:
            param = node["parameter"]
            if param not in seen_facts:
                seen_facts.add(param)
                missing_facts.append(param)
            return

        # Logical group
        status = node.get("status")
        if status == STATUS_UNKNOWN:
            children = node.get("children", [])
            for child in children:
                if child.get("status") == STATUS_UNKNOWN:
                    self._collect_critical_missing_facts(child, seen_facts, missing_facts)

    def _build_malformed_response(
        self,
        scheme_name: str,
        diagnostics: List[str],
        rule_version: Any | None = None,
    ) -> Tuple[bool, Dict[str, Any], str]:
        """Constructs safe failure response when an AST rule tree is malformed."""
        reason = f"Evaluation failed due to malformed AST rule specification: {'; '.join(diagnostics)}"
        version_id_str = None
        version_num = None
        if rule_version is not None:
            raw_vid = getattr(rule_version, "version_id", None)
            version_id_str = str(raw_vid) if raw_vid is not None else None
            version_num = getattr(rule_version, "version_number", None)

        evaluation_details = {
            "overall_result": False,
            "eligibility_status": SCHEME_NOT_ELIGIBLE,
            "missing_critical_facts": [],
            "match_score": 0,
            "rule_match_score": 0.0,
            "total_rules": 0,
            "passed_rules": 0,
            "passed_rules_count": 0,
            "failed_rules_count": 0,
            "missing_rules_count": 0,
            "matched_rules": [],
            "failed_rules": [],
            "unknown_rules": [],
            "failed_mandatory_rules": [],
            "groups": [],
            "evaluation_type": "AST",
            "engine_version": "v2.ast",
            "rule_version_id": version_id_str,
            "scheme_version_number": version_num,
            "ast_diagnostics": diagnostics,
            "ast_evaluation": {"status": STATUS_MALFORMED, "errors": diagnostics},
            "rule_tree_outcome": {"status": STATUS_MALFORMED, "errors": diagnostics},
        }
        return False, evaluation_details, reason
