"""
Scheme Filter Service — Phase 4 Explore & Discovery Filtering Engine.

Provides safe, deterministic scheme filtering for ExplorePage based on:
  - Text search (scheme name, description, benefit description, department name, category)
  - Target persona (FARMER, STUDENT, SENIOR, GENERAL, etc.)
  - Annual income threshold (income ceiling checks against scheme rules)
  - State / domicile (matches state-specific rules + all nationwide schemes)
  - Age criteria (minimum and maximum age bounds)
  - Scheme category (AGRICULTURE, EDUCATION, HEALTHCARE, HOUSING, PENSION, ENERGY, EMPLOYMENT)

Safety & Policy Semantics:
  1. Discovery vs Eligibility:
     Discovery filters schemes that *could* apply to the applicant based on general criteria.
     It does not decide confirmed eligibility.
  2. Nationwide Schemes:
     Central/federal welfare schemes with no state restrictions are nationwide and
     MUST be returned when any state is selected.
  3. AST Disjunction Safety:
     Criteria inside OR nodes are alternative paths, not mandatory disqualifiers.
     They are not extracted as strict disqualifiers, preventing accidental exclusion
     of potentially eligible citizens.
  4. Unrestricted Criteria:
     If a scheme specifies no income ceiling or age limit, it is open to all applicants.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set

from app.models.scheme import SchemeMaster, SchemeRuleGroup, SchemeEligibilityRule

logger = logging.getLogger(__name__)

# Canonical persona normalization & aliases
PERSONA_ALIASES: Dict[str, Set[str]] = {
    "FARMER": {"FARMER", "AGRICULTURE", "KISAN"},
    "STUDENT": {"STUDENT", "YOUTH", "SCHOLAR"},
    "SENIOR": {"SENIOR", "SENIOR_CITIZEN", "ELDERLY", "PENSIONER"},
    "PWD": {"PWD", "PHYSICALLY_DISABLED", "DISABILITY"},
    "BUSINESS": {"BUSINESS", "SELF_EMPLOYED", "ENTREPRENEUR", "VENDOR"},
    "WOMAN": {"WOMAN", "WOMEN", "FEMALE"},
    "GENERAL": {"GENERAL", "ALL", "CITIZEN"},
}


def normalize_persona(p: Optional[str]) -> str:
    if not p:
        return ""
    clean = p.strip().upper()
    for canonical, aliases in PERSONA_ALIASES.items():
        if clean in aliases or clean == canonical:
            return canonical
    return clean


def normalize_state(s: Optional[str]) -> str:
    if not s:
        return ""
    return s.replace("_", " ").replace("-", " ").strip().upper()


@dataclass
class SchemeCriteria:
    """Extracted mandatory constraints for discovery filtering."""
    min_age: Optional[int] = None
    max_age: Optional[int] = None
    min_income: Optional[float] = None
    max_income: Optional[float] = None
    allowed_states: Set[str] = field(default_factory=set)
    is_nationwide: bool = True
    mandatory_personas: Set[str] = field(default_factory=set)


class SchemeFilterService:
    """Evaluates filter predicates against SchemeMaster models."""

    @classmethod
    def extract_criteria(cls, scheme: SchemeMaster) -> SchemeCriteria:
        """
        Extracts mandatory criteria from scheme metadata, legacy rule groups, and active AST rule trees.
        Crucially: Only mandatory top-level AND constraints are extracted as disqualifiers.
        Disjunctive (OR) branches are ignored for disqualification to prevent false exclusions.
        """
        criteria = SchemeCriteria()

        # 1. Active AST Rule Tree extraction (if present)
        active_version = getattr(scheme, "active_rule_version", None)
        rule_tree = getattr(active_version, "rule_tree", None) if active_version else getattr(scheme, "rule_tree", None)

        if rule_tree and isinstance(rule_tree, (dict, list)):
            cls._extract_ast_criteria(rule_tree, criteria)
            return criteria

        # 2. Legacy Rule Groups extraction
        combining_op = (scheme.group_combining_operator or "AND").upper()
        if combining_op == "OR":
            # If groups are combined with OR, failing one group does not disqualify the citizen.
            # Thus, no single group represents a mandatory disqualifier across the scheme.
            return criteria

        for group in scheme.rule_groups:
            intra_op = (group.intra_group_operator or "AND").upper()
            if intra_op != "AND":
                # OR within a group means any rule passing satisfies the group; rules are not independent disqualifiers.
                continue

            for rule in group.rules:
                cls._extract_single_rule(rule.parameter_name, rule.operator, rule.required_value, criteria)

        return criteria

    @classmethod
    def _extract_ast_criteria(cls, node: Any, criteria: SchemeCriteria) -> None:
        """Recursively traverses top-level AND nodes in AST rule tree."""
        if isinstance(node, list):
            for child in node:
                cls._extract_ast_criteria(child, criteria)
            return

        if not isinstance(node, dict):
            return

        log_op = (
            node.get("logical_operator")
            or node.get("operator")
            or node.get("combining_operator")
        )
        if isinstance(log_op, str) and log_op.upper() == "AND":
            children = node.get("children") or node.get("rules") or node.get("conditions") or []
            if isinstance(children, list):
                for child in children:
                    cls._extract_ast_criteria(child, criteria)
            return

        # If it's an OR or NOT group, do NOT treat its children as mandatory independent disqualifiers.
        if isinstance(log_op, str) and log_op.upper() in ("OR", "NOT"):
            return

        # Leaf rule
        param = node.get("parameter_name") or node.get("fact_code") or node.get("parameter")
        op = node.get("operator_code") or node.get("operator") or node.get("op")
        val = (
            node.get("required_value")
            if "required_value" in node
            else node.get("threshold_value")
            if "threshold_value" in node
            else node.get("value")
        )
        if param and op and val is not None:
            cls._extract_single_rule(str(param), str(op), str(val), criteria)

    @classmethod
    def _extract_single_rule(cls, param: str, op: str, val_str: str, criteria: SchemeCriteria) -> None:
        """Parses a single comparison rule and updates criteria bounds."""
        param_clean = param.strip().lower()
        op_clean = op.strip().upper()

        # Age rules
        if param_clean in ("age",):
            try:
                num = int(float(val_str))
                if op_clean in (">=", "GT", "GTE"):
                    criteria.min_age = max(criteria.min_age or num, num)
                elif op_clean in ("<=", "LT", "LTE"):
                    criteria.max_age = min(criteria.max_age or num, num)
                elif op_clean in ("==", "=", "EQ"):
                    criteria.min_age = max(criteria.min_age or num, num)
                    criteria.max_age = min(criteria.max_age or num, num)
            except (ValueError, TypeError):
                pass

        # Income rules
        elif param_clean in ("annual_income", "family_income", "household_income"):
            try:
                num = float(val_str)
                if op_clean in ("<=", "<", "LT", "LTE"):
                    criteria.max_income = min(criteria.max_income or num, num)
                elif op_clean in (">=", ">", "GT", "GTE"):
                    criteria.min_income = max(criteria.min_income or num, num)
            except (ValueError, TypeError):
                pass

        # State rules
        elif param_clean in ("state", "domicile_state", "residence_state"):
            if op_clean in ("==", "=", "EQ"):
                norm = normalize_state(val_str)
                if norm and norm not in ("ALL", "ANY", "NATIONWIDE", "CENTRAL", "INDIA"):
                    criteria.allowed_states.add(norm)
                    criteria.is_nationwide = False
            elif op_clean in ("IN",):
                states = [normalize_state(s) for s in val_str.split(",")]
                filtered = {s for s in states if s and s not in ("ALL", "ANY", "NATIONWIDE", "CENTRAL", "INDIA")}
                if filtered:
                    criteria.allowed_states.update(filtered)
                    criteria.is_nationwide = False

        # Citizen persona rules
        elif param_clean in ("citizen_type", "target_persona"):
            if op_clean in ("==", "=", "EQ"):
                p_norm = normalize_persona(val_str)
                if p_norm and p_norm != "GENERAL":
                    criteria.mandatory_personas.add(p_norm)
            elif op_clean in ("IN",):
                personas = [normalize_persona(p) for p in val_str.split(",")]
                criteria.mandatory_personas.update(p for p in personas if p and p != "GENERAL")

    @classmethod
    def matches_scheme(
        cls,
        scheme: SchemeMaster,
        q: Optional[str] = None,
        persona: Optional[str] = None,
        income: Optional[float] = None,
        state: Optional[str] = None,
        age: Optional[int] = None,
        category: Optional[str] = None,
    ) -> bool:
        """
        Determines whether a scheme matches the explore filter criteria.
        Returns True if the scheme satisfies all applied filters.
        """
        # 1. Text Search (q)
        if q and q.strip():
            query_terms = q.strip().lower().split()
            searchable_text = " ".join([
                scheme.scheme_name or "",
                scheme.description or "",
                scheme.benefit_description or "",
                scheme.department_name or "",
                scheme.scheme_category or "",
                scheme.target_persona or "",
            ]).lower()

            # Every search term must be present in searchable text
            if not all(term in searchable_text for term in query_terms):
                return False

        # 2. Category Filter
        if category and category.strip() and category.strip().upper() not in ("ALL", "ANY"):
            target_cat = category.strip().upper()
            scheme_cat = (scheme.scheme_category or "").strip().upper()
            if scheme_cat != target_cat:
                return False

        # Extract criteria for rule-based filters (persona, income, state, age)
        criteria = cls.extract_criteria(scheme)

        # 3. Persona Filter
        if persona and persona.strip() and persona.strip().upper() not in ("ALL", "ANY"):
            user_persona = normalize_persona(persona)
            scheme_persona = normalize_persona(scheme.target_persona)

            # A scheme matches the persona if:
            # a) Its target_persona directly aligns with the user's persona
            # b) Its target_persona is GENERAL and it has no mandatory restriction to another persona
            # c) Its rules explicitly include the user's persona
            if scheme_persona == user_persona:
                pass  # Direct persona match
            elif user_persona in criteria.mandatory_personas:
                pass  # Mandatory rule matches user persona
            elif scheme_persona in ("GENERAL", ""):
                # General scheme applies unless restricted by a specific mandatory persona rule
                if criteria.mandatory_personas and user_persona not in criteria.mandatory_personas:
                    return False
            else:
                # Scheme is explicitly targeted to another persona (e.g. FARMER when filtering STUDENT)
                return False

        # 4. Annual Income Filter
        if income is not None and income >= 0:
            # If the scheme specifies an income ceiling, user's income must not exceed it
            if criteria.max_income is not None and income > criteria.max_income:
                return False
            # If the scheme specifies a minimum income, user's income must meet it
            if criteria.min_income is not None and income < criteria.min_income:
                return False

        # 5. Age Filter
        if age is not None and age >= 0:
            # If the scheme specifies a minimum age, user's age must be >= min_age
            if criteria.min_age is not None and age < criteria.min_age:
                return False
            # If the scheme specifies a maximum age, user's age must be <= max_age
            if criteria.max_age is not None and age > criteria.max_age:
                return False

        # 6. State Filter
        if state and state.strip():
            user_state = normalize_state(state)
            if user_state not in ("ALL", "ANY", "NATIONWIDE", "CENTRAL", "INDIA"):
                # If scheme has state restrictions, user's state must be one of them
                if not criteria.is_nationwide and criteria.allowed_states:
                    if user_state not in criteria.allowed_states:
                        return False
                # If scheme is nationwide, it matches every state automatically!

        return True

    @classmethod
    def filter_schemes(
        cls,
        schemes: Sequence[SchemeMaster],
        q: Optional[str] = None,
        persona: Optional[str] = None,
        income: Optional[float] = None,
        state: Optional[str] = None,
        age: Optional[int] = None,
        category: Optional[str] = None,
        skip: int = 0,
        limit: Optional[int] = None,
    ) -> List[SchemeMaster]:
        """Filters a sequence of schemes by all provided criteria with optional pagination."""
        matched = [
            s for s in schemes
            if cls.matches_scheme(
                scheme=s,
                q=q,
                persona=persona,
                income=income,
                state=state,
                age=age,
                category=category,
            )
        ]
        if skip > 0:
            matched = matched[skip:]
        if limit is not None and limit > 0:
            matched = matched[:limit]
        return matched
