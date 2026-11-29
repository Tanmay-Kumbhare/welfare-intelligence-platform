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
    ) -> Tuple[bool, Dict[str, Any], str]:
        """
        Evaluate an AST rule tree for a citizen.
        Returns:
            (overall_result: bool, evaluation_details: dict, reason: str)
        """
        diagnostics: List[str] = []
        leaf_results: List[Dict[str, Any]] = []

        if not isinstance(tree, (dict, list)):
            diag = f"Malformed AST: Root must be a dictionary or list, got {type(tree).__name__}."
            diagnostics.append(diag)
            return self._build_malformed_response(scheme_name, diagnostics)

        # Normalize root list into an implicit AND group if passed as a list of rules
        if isinstance(tree, list):
            tree = {
                "operator": "AND",
                "logical_operator": "AND",
                "requirement_type": "ELIGIBILITY",
                "rules": tree,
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

        # Partition leaf diagnostics
        matched_rules: List[str] = []
        failed_rules: List[str] = []
        unknown_rules: List[str] = []
        failed_mandatory_rules: List[str] = []

        passed_rules_count = 0
        total_rules = len(leaf_results)
        passed_weight = 0
        total_weight = 0

        for r in leaf_results:
            w = r.get("weight", 5)
            total_weight += w
            desc = r.get("description") or r.get("parameter") or "Criterion"

            if r["status"] == STATUS_PASS:
                passed_rules_count += 1
                passed_weight += w
                matched_rules.append(desc)
            elif r["status"] == STATUS_FAIL:
                failed_rules.append(desc)
                failed_mandatory_rules.append(desc)
            elif r["status"] == STATUS_UNKNOWN:
                desc_unknown = f"{desc} (Not provided)"
                unknown_rules.append(desc_unknown)

        # Extract deterministic missing critical facts when INSUFFICIENT_INFORMATION
        missing_critical_facts: List[str] = []
        if scheme_status == SCHEME_INSUFFICIENT_INFORMATION:
            seen_facts: Set[str] = set()
            self._collect_critical_missing_facts(evaluated_node, seen_facts, missing_critical_facts)

        # Rule match score
        rule_match_score = (
            round((passed_rules_count / total_rules) * 100.0, 1)
            if total_rules > 0
            else 0.0
        )
        if total_weight > 0:
            match_score = round((passed_weight / total_weight) * 100)
        else:
            match_score = 100 if overall_result else 0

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

        evaluation_details = {
            "overall_result": overall_result,
            "eligibility_status": scheme_status,
            "missing_critical_facts": missing_critical_facts,
            "match_score": match_score,
            "rule_match_score": rule_match_score,
            "total_rules": total_rules,
            "passed_rules": passed_rules_count,
            "passed_rules_count": passed_rules_count,
            "failed_rules_count": len(failed_rules),
            "missing_rules_count": len(unknown_rules),
            "matched_rules": matched_rules,
            "failed_rules": failed_rules,
            "unknown_rules": unknown_rules,
            "failed_mandatory_rules": failed_mandatory_rules,
            "evaluation_type": "AST",
            "ast_diagnostics": diagnostics,
            "rule_tree_outcome": evaluated_node,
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

        if not isinstance(node, dict):
            diag = f"Invalid node type: expected dict, got {type(node).__name__}."
            diagnostics.append(diag)
            return STATUS_MALFORMED, {"status": STATUS_MALFORMED, "error": diag}

        # Check if node is a logical group (AND / OR / NOT)
        log_op = (
            node.get("logical_operator")
            or node.get("operator")
            or node.get("combining_operator")
            or (node.get("type") if str(node.get("type", "")).upper() in ("AND", "OR", "NOT") else None)
        )
        if isinstance(log_op, str) and log_op.upper() in ("AND", "OR", "NOT"):
            return self._evaluate_logical_node(
                node, log_op.upper(), citizen, facts_dict, depth, diagnostics, leaf_results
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
            "group_name": group_name,
            "logical_operator": log_op,
            "requirement_type": req_type,
            "raw_status": group_status,
            "status": effective_status,
            "group_status": effective_status,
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
        weight = int(node.get("weight", 5))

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
            "parameter": param,
            "actual": actual_value,
            "operator": comp_op,
            "required": req_val,
            "passed": (status == STATUS_PASS),
            "is_missing": is_missing,
            "status": status,
            "description": desc,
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
            log_op = node.get("logical_operator", "AND")
            children = node.get("children", [])
            for child in children:
                # In an AND group with status UNKNOWN, all UNKNOWN children are missing critical facts
                # In an OR group with status UNKNOWN, any UNKNOWN child could satisfy the group
                if child.get("status") == STATUS_UNKNOWN:
                    self._collect_critical_missing_facts(child, seen_facts, missing_facts)

    def _build_malformed_response(
        self,
        scheme_name: str,
        diagnostics: List[str],
    ) -> Tuple[bool, Dict[str, Any], str]:
        """Constructs safe failure response when an AST rule tree is malformed."""
        reason = f"Evaluation failed due to malformed AST rule specification: {'; '.join(diagnostics)}"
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
            "evaluation_type": "AST",
            "ast_diagnostics": diagnostics,
            "rule_tree_outcome": {"status": STATUS_MALFORMED, "errors": diagnostics},
        }
        return False, evaluation_details, reason
