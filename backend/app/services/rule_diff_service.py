"""
Rule diff service — deterministic semantic and structural comparison
between candidate rule AST and current active SchemeRuleVersion.rule_tree (Phase 3D.3).
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scheme import SchemeMaster
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_rule_version import SchemeRuleVersion
from app.schemas.rule_candidate import CandidateCondition, CandidateGroup
from app.schemas.rule_version import ConditionDiffItem, RuleTreeDiffOut
from app.services.rule_extraction_service import RuleExtractionService
from app.utils.rule_hash import canonicalize_tree, hash_rule_tree


class RuleDiffError(Exception):
    """Raised when rule diff generation fails."""

    def __init__(self, message: str, status_code: int = 400):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def _collect_leaf_conditions(node: Any) -> list[dict[str, Any]]:
    """Flatten all leaf CandidateConditions from a tree node or dict."""
    leaves: list[dict[str, Any]] = []
    if not node:
        return leaves

    node_dict = canonicalize_tree(node)
    node_type = node_dict.get("type")
    if not node_type:
        node_type = "condition" if "parameter_name" in node_dict else "group"

    if node_type == "condition":
        leaves.append(node_dict)
    elif node_type == "group":
        for child in node_dict.get("children", []):
            leaves.extend(_collect_leaf_conditions(child))
        # Handle legacy conditions array if children was empty
        if not node_dict.get("children") and node_dict.get("conditions"):
            for cond in node_dict["conditions"]:
                leaves.extend(_collect_leaf_conditions(cond))
    return leaves


def _collect_subgroups(node: Any, path: str = "root") -> list[dict[str, Any]]:
    """Collect all group nodes with their structural path."""
    groups: list[dict[str, Any]] = []
    if not node:
        return groups

    node_dict = canonicalize_tree(node)
    node_type = node_dict.get("type", "group" if "children" in node_dict or "operator" in node_dict else "condition")
    if node_type == "group":
        groups.append({
            "path": path,
            "operator": node_dict.get("operator", "AND"),
            "requirement_type": node_dict.get("requirement_type", "ELIGIBILITY"),
            "group_name": node_dict.get("group_name", "Default Group"),
            "child_count": len(node_dict.get("children", [])),
        })
        for i, child in enumerate(node_dict.get("children", [])):
            groups.extend(_collect_subgroups(child, path=f"{path}.child[{i}]"))
    return groups


class RuleDiffService:
    """Computes semantic differences between candidate rule ASTs and active policy versions."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.extraction_service = RuleExtractionService(db)

    def compute_tree_diff(
        self,
        current_tree: dict[str, Any] | None,
        candidate_tree: dict[str, Any] | CandidateGroup,
    ) -> dict[str, Any]:
        """
        Pure deterministic comparison between two rule trees.
        Returns condition changes (ADDED, REMOVED, MODIFIED, UNCHANGED), logic changes, and summaries.
        """
        cand_dict = canonicalize_tree(candidate_tree)
        cand_hash = hash_rule_tree(cand_dict)
        cand_leaves = _collect_leaf_conditions(cand_dict)
        cand_explanation = self.extraction_service.generate_tree_explanation(cand_dict)

        # -------------------------------------------------------------
        # 1. Initial publication (no active version)
        # -------------------------------------------------------------
        if not current_tree:
            changes: list[ConditionDiffItem] = []
            for leaf in cand_leaves:
                param = leaf.get("parameter_name", "unknown")
                op = leaf.get("operator", "==")
                val = str(leaf.get("required_value", ""))
                unit = leaf.get("unit")
                desc = leaf.get("rule_description")
                changes.append(
                    ConditionDiffItem(
                        parameter_name=param,
                        change_type="ADDED",
                        new_operator=op,
                        new_value=val,
                        new_unit=unit,
                        new_description=desc,
                        explanation=f"Added condition: {param} {op} {val}{(' ' + unit) if unit else ''}",
                    )
                )

            root_op = cand_dict.get("operator", "AND")
            logic_changes = [f"Initial canonical rule tree with {root_op} root logic."]
            return {
                "is_initial_version": True,
                "has_changes": True,
                "candidate_hash": cand_hash,
                "current_hash": None,
                "logic_changes": logic_changes,
                "condition_changes": changes,
                "candidate_tree_explanation": cand_explanation,
                "current_tree_explanation": None,
                "summary": f"Initial rule version publication with {len(changes)} condition(s).",
            }

        curr_dict = canonicalize_tree(current_tree)
        curr_hash = hash_rule_tree(curr_dict)
        curr_leaves = _collect_leaf_conditions(curr_dict)
        curr_explanation = self.extraction_service.generate_tree_explanation(curr_dict)

        # -------------------------------------------------------------
        # 2. Exact no-op check
        # -------------------------------------------------------------
        if cand_hash == curr_hash:
            unchanged_items = [
                ConditionDiffItem(
                    parameter_name=leaf.get("parameter_name", "unknown"),
                    change_type="UNCHANGED",
                    old_operator=leaf.get("operator"),
                    new_operator=leaf.get("operator"),
                    old_value=str(leaf.get("required_value", "")),
                    new_value=str(leaf.get("required_value", "")),
                    old_unit=leaf.get("unit"),
                    new_unit=leaf.get("unit"),
                    old_description=leaf.get("rule_description"),
                    new_description=leaf.get("rule_description"),
                    explanation=f"Unchanged: {leaf.get('parameter_name')} {leaf.get('operator')} {leaf.get('required_value')}",
                )
                for leaf in cand_leaves
            ]
            return {
                "is_initial_version": False,
                "has_changes": False,
                "candidate_hash": cand_hash,
                "current_hash": curr_hash,
                "logic_changes": [],
                "condition_changes": unchanged_items,
                "candidate_tree_explanation": cand_explanation,
                "current_tree_explanation": curr_explanation,
                "summary": "No changes detected. Candidate rule tree is identical to the current active rule version.",
            }

        # -------------------------------------------------------------
        # 3. Structural and Semantic Condition Comparison
        # -------------------------------------------------------------
        # Group leaves by parameter_name
        curr_by_param: dict[str, list[dict[str, Any]]] = {}
        for leaf in curr_leaves:
            p = leaf.get("parameter_name", "").lower()
            curr_by_param.setdefault(p, []).append(leaf)

        cand_by_param: dict[str, list[dict[str, Any]]] = {}
        for leaf in cand_leaves:
            p = leaf.get("parameter_name", "").lower()
            cand_by_param.setdefault(p, []).append(leaf)

        all_params = sorted(set(curr_by_param.keys()).union(cand_by_param.keys()))
        changes: list[ConditionDiffItem] = []

        added_count = 0
        removed_count = 0
        modified_count = 0

        for param in all_params:
            c_list = list(curr_by_param.get(param, []))
            n_list = list(cand_by_param.get(param, []))

            # Pass A: exact matches (unchanged)
            matched_c_indices = set()
            matched_n_indices = set()

            for ni, n_cond in enumerate(n_list):
                for ci, c_cond in enumerate(c_list):
                    if ci in matched_c_indices:
                        continue
                    if (
                        c_cond.get("operator") == n_cond.get("operator")
                        and str(c_cond.get("required_value", "")).strip() == str(n_cond.get("required_value", "")).strip()
                        and c_cond.get("unit") == n_cond.get("unit")
                    ):
                        matched_c_indices.add(ci)
                        matched_n_indices.add(ni)
                        changes.append(
                            ConditionDiffItem(
                                parameter_name=param,
                                change_type="UNCHANGED",
                                old_operator=c_cond.get("operator"),
                                new_operator=n_cond.get("operator"),
                                old_value=str(c_cond.get("required_value", "")),
                                new_value=str(n_cond.get("required_value", "")),
                                old_unit=c_cond.get("unit"),
                                new_unit=n_cond.get("unit"),
                                old_description=c_cond.get("rule_description"),
                                new_description=n_cond.get("rule_description"),
                                explanation=f"Unchanged: {param} {n_cond.get('operator')} {n_cond.get('required_value')}",
                            )
                        )
                        break

            # Remaining unmatched conditions
            unmatched_c = [c for ci, c in enumerate(c_list) if ci not in matched_c_indices]
            unmatched_n = [n for ni, n in enumerate(n_list) if ni not in matched_n_indices]

            # Pass B: Pair up unmatched conditions as MODIFIED
            while unmatched_c and unmatched_n:
                c_cond = unmatched_c.pop(0)
                n_cond = unmatched_n.pop(0)
                modified_count += 1

                reasons = []
                if c_cond.get("operator") != n_cond.get("operator"):
                    reasons.append(f"operator {c_cond.get('operator')} -> {n_cond.get('operator')}")
                if str(c_cond.get("required_value", "")).strip() != str(n_cond.get("required_value", "")).strip():
                    reasons.append(f"threshold {c_cond.get('required_value')} -> {n_cond.get('required_value')}")
                if c_cond.get("unit") != n_cond.get("unit"):
                    reasons.append(f"unit {c_cond.get('unit')} -> {n_cond.get('unit')}")
                if not reasons and c_cond.get("rule_description") != n_cond.get("rule_description"):
                    reasons.append("description updated")

                expl = f"Modified {param}: {', '.join(reasons)}" if reasons else f"Modified {param}"
                changes.append(
                    ConditionDiffItem(
                        parameter_name=param,
                        change_type="MODIFIED",
                        old_operator=c_cond.get("operator"),
                        new_operator=n_cond.get("operator"),
                        old_value=str(c_cond.get("required_value", "")),
                        new_value=str(n_cond.get("required_value", "")),
                        old_unit=c_cond.get("unit"),
                        new_unit=n_cond.get("unit"),
                        old_description=c_cond.get("rule_description"),
                        new_description=n_cond.get("rule_description"),
                        explanation=expl,
                    )
                )

            # Pass C: Remaining in unmatched_n are ADDED
            for n_cond in unmatched_n:
                added_count += 1
                op = n_cond.get("operator", "==")
                val = str(n_cond.get("required_value", ""))
                unit = n_cond.get("unit")
                changes.append(
                    ConditionDiffItem(
                        parameter_name=param,
                        change_type="ADDED",
                        new_operator=op,
                        new_value=val,
                        new_unit=unit,
                        new_description=n_cond.get("rule_description"),
                        explanation=f"Added condition: {param} {op} {val}{(' ' + unit) if unit else ''}",
                    )
                )

            # Pass D: Remaining in unmatched_c are REMOVED
            for c_cond in unmatched_c:
                removed_count += 1
                op = c_cond.get("operator", "==")
                val = str(c_cond.get("required_value", ""))
                unit = c_cond.get("unit")
                changes.append(
                    ConditionDiffItem(
                        parameter_name=param,
                        change_type="REMOVED",
                        old_operator=op,
                        old_value=val,
                        old_unit=unit,
                        old_description=c_cond.get("rule_description"),
                        explanation=f"Removed condition: {param} {op} {val}{(' ' + unit) if unit else ''}",
                    )
                )

        # -------------------------------------------------------------
        # 4. Group Logic Comparison (AND <-> OR, nested groups)
        # -------------------------------------------------------------
        logic_changes: list[str] = []
        curr_root_op = curr_dict.get("operator", "AND")
        cand_root_op = cand_dict.get("operator", "AND")
        if curr_root_op != cand_root_op:
            logic_changes.append(f"Root group logic combining changed from {curr_root_op} to {cand_root_op}.")
        curr_root_req = curr_dict.get("requirement_type", "ELIGIBILITY")
        cand_root_req = cand_dict.get("requirement_type", "ELIGIBILITY")
        if curr_root_req != cand_root_req:
            logic_changes.append(f"Root group requirement type changed from {curr_root_req} to {cand_root_req}.")

        curr_subgroups = _collect_subgroups(curr_dict)
        cand_subgroups = _collect_subgroups(cand_dict)

        curr_groups_by_path = {g["path"]: g for g in curr_subgroups}
        cand_groups_by_path = {g["path"]: g for g in cand_subgroups}

        for path, cand_grp in cand_groups_by_path.items():
            if path == "root":
                continue
            if path in curr_groups_by_path:
                old_grp = curr_groups_by_path[path]
                if old_grp["operator"] != cand_grp["operator"]:
                    logic_changes.append(
                        f"Sub-group '{cand_grp['group_name']}' logic operator changed from {old_grp['operator']} to {cand_grp['operator']}."
                    )
                if old_grp.get("requirement_type", "ELIGIBILITY") != cand_grp.get("requirement_type", "ELIGIBILITY"):
                    logic_changes.append(
                        f"Sub-group '{cand_grp['group_name']}' requirement type changed from "
                        f"{old_grp.get('requirement_type', 'ELIGIBILITY')} to {cand_grp.get('requirement_type', 'ELIGIBILITY')}."
                    )
            else:
                logic_changes.append(
                    f"Added nested {cand_grp['operator']} group '{cand_grp['group_name']}' ({cand_grp['child_count']} items)."
                )

        for path, old_grp in curr_groups_by_path.items():
            if path == "root":
                continue
            if path not in cand_groups_by_path:
                logic_changes.append(
                    f"Removed nested {old_grp['operator']} group '{old_grp['group_name']}'."
                )

        has_changes = (added_count > 0 or removed_count > 0 or modified_count > 0 or len(logic_changes) > 0)

        # Format summary
        summary_parts = []
        if added_count:
            summary_parts.append(f"{added_count} added")
        if removed_count:
            summary_parts.append(f"{removed_count} removed")
        if modified_count:
            summary_parts.append(f"{modified_count} modified")
        if logic_changes:
            summary_parts.append(f"{len(logic_changes)} logic change(s)")

        summary = (
            f"Policy changes: {', '.join(summary_parts)}."
            if summary_parts
            else ("No semantic rule changes." if not has_changes else "Structural updates detected.")
        )

        return {
            "is_initial_version": False,
            "has_changes": has_changes,
            "candidate_hash": cand_hash,
            "current_hash": curr_hash,
            "logic_changes": logic_changes,
            "condition_changes": changes,
            "candidate_tree_explanation": cand_explanation,
            "current_tree_explanation": curr_explanation,
            "summary": summary,
        }

    async def get_candidate_diff(self, candidate_id: uuid.UUID) -> RuleTreeDiffOut:
        """Fetch candidate and target scheme, and compute policy diff."""
        candidate = await self.db.get(SchemeRuleCandidate, candidate_id)
        if candidate is None:
            raise RuleDiffError("Rule candidate not found", 404)

        if not candidate.scheme_id:
            raise RuleDiffError("Candidate is not linked to any scheme", 400)

        scheme = await self.db.get(SchemeMaster, candidate.scheme_id)
        if scheme is None:
            raise RuleDiffError("Target scheme not found", 404)

        candidate_tree = self.extraction_service.build_candidate_tree(candidate)

        current_active_version_id = scheme.active_rule_version_id
        current_tree = None
        current_version_number = None

        if current_active_version_id:
            active_version = await self.db.get(SchemeRuleVersion, current_active_version_id)
            if active_version:
                current_tree = active_version.rule_tree
                current_version_number = active_version.version_number

        # Target version number calculation
        version_query = select(func.coalesce(func.max(SchemeRuleVersion.version_number), 0)).where(
            SchemeRuleVersion.scheme_id == scheme.scheme_id
        )
        max_ver = (await self.db.execute(version_query)).scalar_one()
        target_version_number = max_ver + 1

        diff_result = self.compute_tree_diff(current_tree, candidate_tree)

        return RuleTreeDiffOut(
            candidate_id=candidate.candidate_id,
            scheme_id=scheme.scheme_id,
            current_active_version_id=current_active_version_id,
            current_version_number=current_version_number,
            target_version_number=target_version_number,
            is_initial_version=diff_result["is_initial_version"],
            has_changes=diff_result["has_changes"],
            candidate_hash=diff_result["candidate_hash"],
            current_hash=diff_result["current_hash"],
            logic_changes=diff_result["logic_changes"],
            condition_changes=diff_result["condition_changes"],
            candidate_tree_explanation=diff_result["candidate_tree_explanation"],
            current_tree_explanation=diff_result["current_tree_explanation"],
            summary=diff_result["summary"],
        )
