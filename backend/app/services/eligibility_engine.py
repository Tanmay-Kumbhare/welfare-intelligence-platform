"""
Eligibility Engine.
Evaluates deterministic rules against citizen profiles.
Produces full evaluation details for explainability.
"""

from __future__ import annotations

import logging
from typing import Any, Tuple

from app.models.citizen import CitizenMaster
from app.models.scheme import SchemeMaster, SchemeEligibilityRule
from app.services.profile_mapping import canonical_education_level, canonical_social_category
from app.utils.date_calc import calculate_age

logger = logging.getLogger(__name__)


DEFAULT_PARAMETER_WEIGHTS: dict[str, int] = {
    # Income (25)
    "annual_income": 25,
    "poverty_category": 25,
    "is_bpl_card_holder": 25,
    "is_income_tax_payer": 25,
    # Social Category (25)
    "social_category": 25,
    "caste_category": 25,
    # Education (20)
    "education_level": 20,
    "currently_studying": 20,
    "is_enrolled": 20,
    "academic_percentage": 20,
    "marksheet_percentage": 20,
    "academic_cgpa": 20,
    "course": 20,
    "branch": 20,
    "admission_type": 20,
    # Persona / Citizen Type (20)
    "citizen_type": 20,
    # Age (15)
    "age": 15,
    # Location (10)
    "state": 10,
    "area_type": 10,
    "district": 10,
    # Other criteria: 5
    "employment_status": 5,
    "disability_status": 5,
    "land_holding_size": 15,
}


def get_rule_weight(rule: SchemeEligibilityRule) -> int:
    """Return configured rule weight or fallback to standard category default."""
    custom_weight = getattr(rule, "weight", None)
    if custom_weight is not None and isinstance(custom_weight, (int, float)) and custom_weight > 0:
        return int(custom_weight)
    param = (getattr(rule, "parameter_name", "") or "").lower()
    return DEFAULT_PARAMETER_WEIGHTS.get(param, 5)


class EligibilityEngine:
    """Core rule evaluation engine supporting legacy 2-level groups and recursive canonical AST."""

    def evaluate_ast(
        self,
        citizen: CitizenMaster,
        scheme: SchemeMaster | Any = None,
        rule_tree: dict[str, Any] | list[Any] | Any | None = None,
        facts_dict: dict[str, Any] | None = None,
        rule_version: Any | None = None,
        scheme_name: str = "Welfare Scheme",
    ) -> Tuple[bool, dict[str, Any], str]:
        """
        Evaluate a scheme recursively from its canonical AST via unified AstEvaluator.
        Supports both `(citizen, scheme, rule_tree)` and `(citizen, rule_tree, ...)` call shapes.
        """
        from app.services.ast_evaluator import AstEvaluator

        # Disambiguate `(citizen, ast_tree, scheme_name=...)` vs `(citizen, scheme_obj, rule_tree)`
        if rule_tree is None:
            if scheme is not None and not hasattr(scheme, "scheme_name"):
                actual_tree = scheme
                scheme_obj = None
            else:
                actual_tree = None
                scheme_obj = scheme
        else:
            actual_tree = rule_tree
            scheme_obj = scheme

        resolved_name = (
            getattr(scheme_obj, "scheme_name", None) or scheme_name
        )
        combining_op = getattr(scheme_obj, "group_combining_operator", "AND") or "AND"

        evaluator = AstEvaluator(parameter_resolver=self._resolve_parameter)
        overall, details, reason = evaluator.evaluate_tree(
            tree=actual_tree,
            citizen=citizen,
            facts_dict=facts_dict,
            scheme_name=resolved_name,
            group_combining_operator=combining_op,
            rule_version=rule_version,
        )
        if scheme_obj is not None:
            version_num = (
                getattr(rule_version, "version_number", None)
                or getattr(scheme_obj, "scheme_version", None)
            )
            if version_num is not None:
                details.setdefault("scheme_version", version_num)
                if details.get("scheme_version_number") is None:
                    details["scheme_version_number"] = version_num
        return overall, details, reason

    def evaluate_scheme(
        self,
        citizen: CitizenMaster,
        scheme: SchemeMaster,
        facts_dict: dict[str, Any] | None = None,
        rule_version: Any | None = None,
    ) -> Tuple[bool, dict[str, Any], str]:
        """
        Evaluate a single scheme for a citizen.
        Accepts optional preloaded facts_dict for O(1) bulk fact resolution.
        Accepts optional rule_version (SchemeRuleVersion) for explicit version pinning
        (historical audit/backtesting).

        Dual-mode dispatch:
        1. If explicit rule_version is supplied -> evaluate that version's AST.
        2. Else if active_rule_version_id / active_rule_version is configured -> validate ACTIVE status
           and evaluate its canonical AST (no silent legacy fallback on missing/malformed active versions).
        3. Else if scheme.rule_tree is set -> evaluate directly via AstEvaluator.
        4. Otherwise -> _evaluate_scheme_legacy (2-level groups with Kleene tri-state semantics).
        """
        from app.services.ast_evaluator import AstEvaluator

        # 1. Explicit historical/audit rule_version pinning
        if rule_version is not None:
            rule_tree = getattr(rule_version, "rule_tree", None)
            if rule_tree is None:
                evaluator = AstEvaluator(parameter_resolver=self._resolve_parameter)
                overall, details, reason = evaluator._build_malformed_response(
                    scheme.scheme_name,
                    ["Supplied rule version contains no rule_tree."],
                    rule_version=rule_version,
                )
                details["scheme_version"] = (
                    getattr(rule_version, "version_number", None)
                    or getattr(scheme, "scheme_version", 1)
                )
                return overall, details, reason
            return self.evaluate_ast(
                citizen=citizen,
                scheme=scheme,
                rule_tree=rule_tree,
                facts_dict=facts_dict,
                rule_version=rule_version,
            )

        # 2. Active governed SchemeRuleVersion check (ACTIVE contract)
        active_version_id = getattr(scheme, "active_rule_version_id", None)
        active_version = getattr(scheme, "active_rule_version", None)

        if active_version_id is not None or active_version is not None:
            evaluator = AstEvaluator(parameter_resolver=self._resolve_parameter)

            if active_version is None:
                overall, details, reason = evaluator._build_malformed_response(
                    scheme.scheme_name,
                    [
                        f"Active rule version ID '{active_version_id}' is configured on scheme "
                        f"'{scheme.scheme_name}' but the version record could not be loaded."
                    ],
                )
                details["rule_version_id"] = str(active_version_id) if active_version_id else None
                details["scheme_version"] = getattr(scheme, "scheme_version", 1)
                return overall, details, reason

            v_status = getattr(active_version, "status", None)
            if v_status is not None and str(v_status).upper() != "ACTIVE":
                overall, details, reason = evaluator._build_malformed_response(
                    scheme.scheme_name,
                    [
                        f"Active rule version '{getattr(active_version, 'version_id', active_version_id)}' "
                        f"has status '{v_status}', which is not ACTIVE."
                    ],
                    rule_version=active_version,
                )
                details["scheme_version"] = (
                    getattr(active_version, "version_number", None)
                    or getattr(scheme, "scheme_version", 1)
                )
                return overall, details, reason

            rule_tree = getattr(active_version, "rule_tree", None)
            if rule_tree is None:
                overall, details, reason = evaluator._build_malformed_response(
                    scheme.scheme_name,
                    ["Active rule version is configured but contains no rule_tree."],
                    rule_version=active_version,
                )
                details["scheme_version"] = (
                    getattr(active_version, "version_number", None)
                    or getattr(scheme, "scheme_version", 1)
                )
                return overall, details, reason

            return self.evaluate_ast(
                citizen=citizen,
                scheme=scheme,
                rule_tree=rule_tree,
                facts_dict=facts_dict,
                rule_version=active_version,
            )

        # 3. Direct rule_tree attribute fallback (e.g. unit test fixtures)
        if getattr(scheme, "rule_tree", None) is not None:
            overall, details, reason = self.evaluate_ast(
                citizen=citizen,
                scheme=scheme,
                rule_tree=scheme.rule_tree,
                facts_dict=facts_dict,
            )
            details["scheme_version"] = getattr(scheme, "scheme_version", 1)
            return overall, details, reason

        # 4. Legacy SchemeRuleGroup + SchemeEligibilityRule evaluation
        return self._evaluate_scheme_legacy(
            citizen=citizen,
            scheme=scheme,
            facts_dict=facts_dict,
        )

    def _evaluate_scheme_legacy(
        self,
        citizen: CitizenMaster,
        scheme: SchemeMaster,
        facts_dict: dict[str, Any] | None = None,
    ) -> Tuple[bool, dict[str, Any], str]:
        """Existing legacy 2-level group/rule evaluation with Kleene tri-state outcomes."""
        group_results = []
        total_rules = 0
        passed_rules_count = 0
        failed_rules_count = 0
        missing_rules_count = 0
        passed_rules = 0
        total_weight = 0
        passed_weight = 0
        matched_rules = []
        failed_rules = []
        unknown_rules = []
        failed_mandatory_rules = []

        for group in scheme.rule_groups:
            rule_results = []
            
            for rule in group.rules:
                total_rules += 1
                rule_w = get_rule_weight(rule)
                total_weight += rule_w

                if facts_dict is not None:
                    try:
                        actual_value = self._resolve_parameter(citizen, rule.parameter_name, facts_dict=facts_dict)
                    except TypeError:
                        actual_value = self._resolve_parameter(citizen, rule.parameter_name)
                else:
                    actual_value = self._resolve_parameter(citizen, rule.parameter_name)
                is_missing = actual_value is None
                passed = self._apply_operator(actual_value, rule.operator, rule.required_value)
                desc = rule.rule_description or rule.parameter_name

                if is_missing:
                    missing_rules_count += 1
                    desc_unknown = f"{desc} (Not provided)"
                    unknown_rules.append(desc_unknown)
                    status_str = "UNKNOWN"
                    passed = False
                elif passed:
                    passed_rules += 1
                    passed_rules_count += 1
                    passed_weight += rule_w
                    matched_rules.append(desc)
                    status_str = "PASS"
                else:
                    failed_rules_count += 1
                    failed_rules.append(desc)
                    status_str = "FAIL"

                rule_results.append({
                    "parameter": rule.parameter_name,
                    "actual": actual_value,
                    "operator": rule.operator,
                    "required": rule.required_value,
                    "passed": passed,
                    "is_missing": is_missing,
                    "status": status_str,
                    "description": rule.rule_description,
                    "weight": rule_w,
                })

            intra_op = group.intra_group_operator.upper()
            if intra_op == "AND":
                # Kleene AND:
                # If ANY rule is FAIL -> FAIL
                # If ALL rules are PASS -> PASS
                # Otherwise -> UNKNOWN
                if any(r["status"] == "FAIL" for r in rule_results):
                    group_status = "FAIL"
                    group_passed = False
                elif all(r["status"] == "PASS" for r in rule_results) if rule_results else False:
                    group_status = "PASS"
                    group_passed = True
                else:
                    group_status = "UNKNOWN"
                    group_passed = False
            else:  # OR
                # Kleene OR:
                # If ANY rule is PASS -> PASS
                # If ALL rules are FAIL -> FAIL
                # Otherwise -> UNKNOWN
                if any(r["status"] == "PASS" for r in rule_results):
                    group_status = "PASS"
                    group_passed = True
                elif all(r["status"] == "FAIL" for r in rule_results) if rule_results else False:
                    group_status = "FAIL"
                    group_passed = False
                else:
                    group_status = "UNKNOWN"
                    group_passed = False

            if group_status == "FAIL":
                for r in rule_results:
                    if r["status"] == "FAIL":
                        failed_mandatory_rules.append(r["description"] or r["parameter"])

            group_results.append({
                "group_name": group.group_name,
                "intra_group_operator": group.intra_group_operator,
                "group_passed": group_passed,
                "group_status": group_status,
                "rules": rule_results,
            })

        combining_op = (scheme.group_combining_operator or "AND").upper()
        if not group_results or total_rules == 0:
            scheme_status = "NOT_ELIGIBLE"
            overall_result = False
        elif combining_op == "AND":
            # Kleene AND across groups:
            # If ANY group is FAIL -> NOT_ELIGIBLE (decisive failure)
            # If ALL groups are PASS -> ELIGIBLE
            # Otherwise -> INSUFFICIENT_INFORMATION
            if any(g["group_status"] == "FAIL" for g in group_results):
                scheme_status = "NOT_ELIGIBLE"
                overall_result = False
            elif all(g["group_status"] == "PASS" for g in group_results):
                scheme_status = "ELIGIBLE"
                overall_result = True
            else:
                scheme_status = "INSUFFICIENT_INFORMATION"
                overall_result = False
        else:  # OR
            # Kleene OR across groups:
            # If ANY group is PASS -> ELIGIBLE (decisive pass)
            # If ALL groups are FAIL -> NOT_ELIGIBLE
            # Otherwise -> INSUFFICIENT_INFORMATION
            if any(g["group_status"] == "PASS" for g in group_results):
                scheme_status = "ELIGIBLE"
                overall_result = True
            elif all(g["group_status"] == "FAIL" for g in group_results):
                scheme_status = "NOT_ELIGIBLE"
                overall_result = False
            else:
                scheme_status = "INSUFFICIENT_INFORMATION"
                overall_result = False

        # Extract deterministic missing critical facts when INSUFFICIENT_INFORMATION
        missing_critical_facts: list[str] = []
        if scheme_status == "INSUFFICIENT_INFORMATION":
            seen_facts = set()
            for g in group_results:
                if g["group_status"] == "UNKNOWN":
                    for r in g["rules"]:
                        if r["status"] == "UNKNOWN":
                            param = r["parameter"]
                            if param not in seen_facts:
                                seen_facts.add(param)
                                missing_critical_facts.append(param)

        # Rule Match Score calculation:
        # Range: 0.0 to 100.0 rounded to 1 decimal place.
        # Denominator: total_rules evaluated for this scheme.
        # Numerator: passed_rules_count.
        # Missing values are NOT counted as passed.
        # When a scheme has 0 rules: rule_match_score is 0.0 to avoid division by zero or misleading 100%.
        rule_match_score = (
            round((passed_rules_count / total_rules) * 100.0, 1)
            if total_rules > 0
            else 0.0
        )
        if total_weight > 0:
            match_score = round((passed_weight / total_weight) * 100)
        else:
            match_score = 100 if overall_result else 0

        evaluation_details = {
            "overall_result": overall_result,
            "eligibility_status": scheme_status,
            "missing_critical_facts": missing_critical_facts,
            "match_score": match_score,
            "total_rules": total_rules,
            "passed_rules": passed_rules,
            "total_weight": total_weight,
            "passed_weight": passed_weight,
            "matched_rules": matched_rules,
            "failed_rules": failed_rules,
            "unknown_rules": unknown_rules,
            "failed_mandatory_rules": failed_mandatory_rules,
            "group_combining_operator": scheme.group_combining_operator,
            "rule_match_score": rule_match_score,
            "passed_rules_count": passed_rules_count,
            "failed_rules_count": failed_rules_count,
            "missing_rules_count": missing_rules_count,
            "groups": group_results,
            "evaluation_type": "LEGACY",
            "rule_version_id": None,
            "scheme_version": getattr(scheme, "scheme_version", 1),
        }

        if scheme_status == "ELIGIBLE":
            reason = f"Citizen meets all criteria for {scheme.scheme_name}."
        elif scheme_status == "INSUFFICIENT_INFORMATION":
            if missing_critical_facts:
                facts_display = ", ".join(missing_critical_facts)
                reason = f"Eligibility cannot be determined: missing information for {facts_display}."
            else:
                reason = "Eligibility cannot be determined due to missing profile information."
        else:
            if failed_rules:
                reason = f"Does not meet criteria: {', '.join(failed_rules)}"
            elif not group_results or total_rules == 0:
                reason = f"No valid eligibility criteria defined for {scheme.scheme_name}."
            else:
                reason = f"Does not meet criteria for {scheme.scheme_name}."

        return overall_result, evaluation_details, reason

    def _fact_value(
        self, citizen: CitizenMaster, fact_code: str, facts_dict: dict[str, Any] | None = None
    ) -> str | None:
        """Open profile-fact value for a code (fact layer = canonical store
        the normalization pipeline writes). None when never answered."""
        if facts_dict is not None:
            return facts_dict.get(fact_code)
        for fact in (getattr(citizen, "profile_facts", None) or []):
            if fact.fact_code == fact_code and fact.effective_until is None:
                # Eligibility protection: rejected or unverified document-extracted facts do NOT drive eligibility
                if getattr(fact, "verification_status", None) == "REJECTED":
                    continue
                if getattr(fact, "source", None) in ("DOCUMENT", "OCR") and not getattr(fact, "verified", False):
                    continue
                return fact.fact_value
        return None

    @staticmethod
    def _parse_bool_value(val: Any) -> bool | None:
        """Parse truthy and falsy values robustly; return None if missing or invalid."""
        if isinstance(val, bool):
            return val
        if val is not None:
            s = str(val).strip().upper()
            if s in ("TRUE", "1", "YES"):
                return True
            if s in ("FALSE", "0", "NO"):
                return False
        return None

    def _resolve_parameter(
        self, citizen: CitizenMaster, parameter_name: str, facts_dict: dict[str, Any] | None = None
    ) -> Any:
        """Map parameter names to actual DB column or bulk fact values."""
        if parameter_name == "age":
            # Canonical source: normalized AGE fact
            age_val = self._fact_value(citizen, "AGE", facts_dict=facts_dict)
            if age_val is not None:
                try:
                    return int(age_val)
                except (TypeError, ValueError):
                    pass
            dob = citizen.date_of_birth
            if dob is None:
                return None
            return calculate_age(dob)
        
        elif parameter_name in ("date_of_birth", "dob"):
            dob_val = self._fact_value(citizen, "DATE_OF_BIRTH", facts_dict=facts_dict)
            if dob_val is not None:
                return dob_val
            return citizen.date_of_birth

        elif parameter_name == "gender":
            gen_val = self._fact_value(citizen, "GENDER", facts_dict=facts_dict)
            return gen_val if gen_val is not None else citizen.gender
        
        elif parameter_name == "citizen_type":
            return citizen.citizen_type
            
        elif parameter_name == "annual_income":
            inc_val = self._fact_value(citizen, "ANNUAL_INCOME", facts_dict=facts_dict)
            if inc_val is not None:
                try:
                    return float(inc_val)
                except (TypeError, ValueError):
                    pass
            if citizen.financial_profile and citizen.financial_profile.annual_income is not None:
                try:
                    return float(citizen.financial_profile.annual_income)
                except (TypeError, ValueError):
                    pass
            return None
        elif parameter_name == "poverty_category":
            pov_val = self._fact_value(citizen, "POVERTY_CATEGORY", facts_dict=facts_dict)
            if pov_val is not None:
                return pov_val
            return citizen.financial_profile.poverty_category if citizen.financial_profile else None

        elif parameter_name == "land_holding_size":
            land_val = self._fact_value(citizen, "LAND_HOLDING_SIZE", facts_dict=facts_dict)
            if land_val is not None:
                try:
                    return float(land_val)
                except (TypeError, ValueError):
                    pass
            if citizen.financial_profile and citizen.financial_profile.land_holding_size is not None:
                try:
                    return float(citizen.financial_profile.land_holding_size)
                except (TypeError, ValueError):
                    pass
            return None

        elif parameter_name == "is_bpl_card_holder":
            bpl_val = self._fact_value(citizen, "IS_BPL_CARD_HOLDER", facts_dict=facts_dict)
            parsed_bool = self._parse_bool_value(bpl_val)
            if parsed_bool is not None:
                return parsed_bool
            if citizen.financial_profile and citizen.financial_profile.is_bpl_card_holder is not None:
                profile_bool = self._parse_bool_value(citizen.financial_profile.is_bpl_card_holder)
                if profile_bool is not None:
                    return profile_bool
            return None

        elif parameter_name == "is_income_tax_payer":
            tax_val = self._fact_value(citizen, "IS_INCOME_TAX_PAYER", facts_dict=facts_dict)
            parsed_bool = self._parse_bool_value(tax_val)
            if parsed_bool is not None:
                return parsed_bool
            if citizen.financial_profile and citizen.financial_profile.is_income_tax_payer is not None:
                profile_bool = self._parse_bool_value(citizen.financial_profile.is_income_tax_payer)
                if profile_bool is not None:
                    return profile_bool
            return None
        elif parameter_name == "employment_status":
            fact_value = self._fact_value(citizen, "EMPLOYMENT_STATUS", facts_dict=facts_dict)
            if fact_value is not None:
                return fact_value
            return citizen.financial_profile.employment_status if citizen.financial_profile else None

        elif parameter_name == "social_category":
            soc_val = self._fact_value(citizen, "SOCIAL_CATEGORY", facts_dict=facts_dict)
            if soc_val is None and citizen.demographic_profile:
                soc_val = citizen.demographic_profile.social_category
            return canonical_social_category(soc_val)

        elif parameter_name == "education_level":
            fact_value = self._fact_value(citizen, "EDUCATION_LEVEL", facts_dict=facts_dict)
            if fact_value is None and citizen.demographic_profile:
                fact_value = citizen.demographic_profile.education_level
            return canonical_education_level(fact_value)

        elif parameter_name in ("course", "course_name", "degree"):
            for fact_code in ("COURSE", "CURRENT_DEGREE"):
                val = self._fact_value(citizen, fact_code, facts_dict=facts_dict)
                if val is not None:
                    return val
            records = getattr(citizen, "education_records", None) or []
            curr = next((r for r in records if getattr(r, "is_current", False)), None)
            if curr and isinstance(getattr(curr, "details", None), dict):
                return (
                    curr.details.get("course")
                    or curr.details.get("degree")
                    or curr.details.get("course_name")
                    or curr.details.get("course_trade")
                )
            return None

        elif parameter_name in ("currently_studying", "is_studying", "is_enrolled", "is_currently_enrolled"):
            fact_val = self._fact_value(citizen, "CURRENTLY_STUDYING", facts_dict=facts_dict)
            return self._parse_bool_value(fact_val)

        elif parameter_name == "disability_status":
            fact_value = self._fact_value(citizen, "DISABILITY_STATUS", facts_dict=facts_dict)
            pct_raw = self._fact_value(citizen, "DISABILITY_PERCENTAGE", facts_dict=facts_dict)
            if fact_value is None and citizen.demographic_profile:
                fact_value = citizen.demographic_profile.disability_status
            # Benchmark disability threshold (RPwD Act >= 40%):
            # PWD_UNDER_40 or explicit DISABILITY_PERCENTAGE < 40 does not qualify
            # for statutory benchmark disability schemes checking disability_status != NONE.
            if fact_value == "PWD_UNDER_40":
                return "NONE"
            if pct_raw is not None:
                try:
                    if float(pct_raw) < 40.0 and fact_value not in (None, "NONE"):
                        return "NONE"
                except (TypeError, ValueError):
                    pass
            if fact_value == "YES" or fact_value == "PWD_40_PLUS":
                return "PHYSICALLY_DISABLED"
            if fact_value == "NO":
                return "NONE"
            if fact_value == "PENDING":
                return "PENDING"
            if fact_value is not None:
                return fact_value
            return None
            
        elif parameter_name == "area_type":
            area_val = self._fact_value(citizen, "AREA_TYPE", facts_dict=facts_dict)
            if area_val is not None:
                return area_val
            return citizen.location_profile.area_type if citizen.location_profile else None

        elif parameter_name == "state":
            state_val = self._fact_value(citizen, "STATE", facts_dict=facts_dict)
            if state_val is not None:
                return state_val
            return citizen.location_profile.state if citizen.location_profile else None

        # ------------------------------------------------------------------
        # Academic-record parameters (read from the open profile-fact layer;
        # facts are the canonical store for exact 10th/12th marks, current
        # degree, CGPA, etc.). Additive branch — existing logic unchanged.
        # ------------------------------------------------------------------
        elif parameter_name in (
            "tenth_percentage", "twelfth_percentage", "twelfth_percentile",
            "graduation_percentage", "graduation_cgpa",
            "livestock_cattle_count", "livestock_poultry_count",
        ):
            fact_code_map = {
                "tenth_percentage": "TENTH_PERCENTAGE",
                "twelfth_percentage": "TWELFTH_PERCENTAGE",
                "twelfth_percentile": "TWELFTH_PERCENTILE",
                "graduation_percentage": "GRADUATION_PERCENTAGE",
                "graduation_cgpa": "GRADUATION_CGPA",
                "livestock_cattle_count": "LIVESTOCK_CATTLE_COUNT",
                "livestock_poultry_count": "LIVESTOCK_POULTRY_COUNT",
            }
            wanted = fact_code_map[parameter_name]
            val = self._fact_value(citizen, wanted, facts_dict=facts_dict)
            if val is not None:
                try:
                    return float(val)
                except (TypeError, ValueError):
                    pass
            return None  # never answered — rule fails with "not provided"

        elif parameter_name in (
            "current_education_level", "current_degree", "current_branch",
            "current_year", "current_semester", "highest_education_level",
        ):
            fact_code_map = {
                "current_education_level": "CURRENT_EDUCATION_LEVEL",
                "current_degree": "CURRENT_DEGREE",
                "current_branch": "CURRENT_BRANCH",
                "current_year": "CURRENT_YEAR",
                "current_semester": "CURRENT_SEMESTER",
                "highest_education_level": "HIGHEST_EDUCATION_LEVEL",
            }
            wanted = fact_code_map[parameter_name]
            return self._fact_value(citizen, wanted, facts_dict=facts_dict)

        else:
            logger.warning(f"Unknown parameter_name: {parameter_name}")
            return None

    def _apply_operator(self, actual: Any, operator: str, required: str) -> bool:
        """Apply comparison operator after coercing types."""
        if actual is None:
            return False

        # Coerce required value to actual value's type
        coerced_required: Any = required
        try:
            if isinstance(actual, bool):
                coerced_required = required.lower() in ("true", "1", "yes")
            elif isinstance(actual, int):
                coerced_required = int(float(required))
            elif isinstance(actual, float):
                coerced_required = float(required)
        except ValueError:
            return False

        # IN operator handles a comma-separated list of strings
        if operator == "IN":
            req_list = [x.strip() for x in required.split(",")]
            return str(actual) in req_list
            
        # Standard comparisons
        if operator == "==":
            return actual == coerced_required
        elif operator == "!=":
            return actual != coerced_required
        elif operator == "<":
            return actual < coerced_required
        elif operator == "<=":
            return actual <= coerced_required
        elif operator == ">":
            return actual > coerced_required
        elif operator == ">=":
            return actual >= coerced_required
            
        return False
