import { describe, expect, it, vi } from "vitest";
import { eligibilityReasonLabel } from "./eligibilityReason";

describe("eligibilityReasonLabel", () => {
  it("maps safe engine summaries to translated catalogue keys", () => {
    const t = vi.fn((key) => `translated:${key}`);

    expect(eligibilityReasonLabel("Citizen meets all criteria for PM-KISAN.", t))
      .toBe("translated:results.reason_meets_all");
    expect(eligibilityReasonLabel("Eligibility cannot be determined: missing information for AGE, INCOME.", t))
      .toBe("translated:results.reason_missing_info");
    expect(eligibilityReasonLabel("Does not meet criteria: annual_income, AGE", t))
      .toBe("translated:results.reason_not_met");
    expect(eligibilityReasonLabel("No valid eligibility criteria defined for PM-KISAN.", t))
      .toBe("translated:results.reason_rule_config");
  });

  it("leaves unrecognized and technical diagnostics unchanged", () => {
    const t = vi.fn();
    const diagnostic = "Evaluation failed due to malformed AST: INTERNAL_RULE_5";
    expect(eligibilityReasonLabel(diagnostic, t)).toBe(diagnostic);
    expect(t).not.toHaveBeenCalled();
  });
});
