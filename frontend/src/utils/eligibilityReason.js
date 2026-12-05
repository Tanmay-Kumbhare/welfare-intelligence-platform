/**
 * Translate only the engine's known, citizen-safe summary messages. Rule codes,
 * diagnostic strings, and unrecognized backend text remain untouched.
 */
export function eligibilityReasonLabel(reason, t) {
  if (typeof reason !== "string" || !reason) return reason;

  if (/^Citizen meets all criteria for .+\.$/i.test(reason)) {
    return t("results.reason_meets_all", "You meet the stored eligibility conditions for this scheme.");
  }

  if (/^Eligibility cannot be determined(?:: missing information for .+| due to missing profile information)\.$/i.test(reason)) {
    return t("results.reason_missing_info", "More profile information is needed to determine eligibility.");
  }

  if (/^Does not meet criteria: .+$/i.test(reason) || /^Does not meet criteria for .+\.$/i.test(reason)) {
    return t("results.reason_not_met", "One or more stored eligibility conditions were not met.");
  }

  if (/^No valid eligibility criteria defined for .+\.$/i.test(reason)) {
    return t("results.reason_rule_config", "The eligibility result could not be completed because of a scheme rule configuration issue.");
  }

  return reason;
}
