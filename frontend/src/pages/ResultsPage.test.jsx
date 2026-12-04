import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import ResultsPage from "./ResultsPage";
import * as api from "../services/api";

vi.mock("../services/api", () => ({
  citizenService: {
    get: vi.fn(),
  },
  eligibilityService: {
    evaluate: vi.fn(),
  },
  recommendationService: {
    getForCitizen: vi.fn(),
  },
}));

describe("ResultsPage Task 2 integration", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders rule match scores, disclaimer, and recommendation explanations", async () => {
    const citizenId = "cit-123";
    api.citizenService.get.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        full_name: "Test Citizen",
        citizen_type: "Farmer",
        location: { state: "Maharashtra" },
      },
    });

    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });

    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        total_schemes_evaluated: 2,
        eligible_count: 1,
        ineligible_count: 1,
        eligible_schemes: [
          {
            scheme: {
              scheme_id: "sch-1",
              scheme_name: "PM-KISAN Scheme",
              status: "ACTIVE",
            },
            eligibility_result: true,
            rule_match_score: 100.0,
            recommendation_explanation: "Perfect fit based on land holding and farming status.",
          },
        ],
        ineligible_schemes: [
          {
            scheme: {
              scheme_id: "sch-2",
              scheme_name: "Post-Matric Scholarship",
              status: "ACTIVE",
            },
            eligibility_result: false,
            rule_match_score: 50.0,
            recommendation_explanation: "Partial match on age but requires student status.",
            reason: "Citizen is not a student.",
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("PM-KISAN Scheme")).toBeInTheDocument();
    });

    // Check Rule Match Score indicators
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(screen.getByText("50%")).toBeInTheDocument();

    // Check official disclaimer text
    expect(
      screen.getByText(
        "Rule match score indicates criteria alignment based on stored profile information. It is not a guarantee of government grant approval or disbursement."
      )
    ).toBeInTheDocument();

    // Check recommendation explanations
    expect(
      screen.getByText("Perfect fit based on land holding and farming status.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Partial match on age but requires student status.")
    ).toBeInTheDocument();
  });

  it("handles null rule match score and explanation gracefully", async () => {
    const citizenId = "cit-456";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Test Citizen 2" },
    });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        eligible_schemes: [
          {
            scheme: {
              scheme_id: "sch-3",
              scheme_name: "Legacy Scheme",
              status: "ACTIVE",
            },
            eligibility_result: true,
            rule_match_score: null,
            recommendation_explanation: null,
          },
        ],
        ineligible_schemes: [],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Legacy Scheme")).toBeInTheDocument();
    });

    // Verify it doesn't render "Match Score" or "Why recommended" for null values
    expect(screen.queryByText(/Match Score:/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Why recommended:/i)).not.toBeInTheDocument();
  });

  it("renders gap analysis card on scheme cards when gap_analysis data is present", async () => {
    const citizenId = "cit-789";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Test Citizen 3" },
    });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        eligible_schemes: [],
        ineligible_schemes: [
          {
            scheme: {
              scheme_id: "sch-gap",
              scheme_name: "Farmer Subsidy Scheme",
              status: "ACTIVE",
            },
            eligibility_result: false,
            rule_match_score: 50.0,
            gap_analysis: {
              has_gaps: true,
              summary_message: "1 condition not met.",
              failed_conditions: [
                {
                  parameter: "land_holding_size",
                  parameter_label: "Land holding size",
                  actual_value: 5,
                  actual_display: "5 hectares",
                  required_value: "2",
                  operator: "<=",
                  requirement_display: "Must be at most 2 hectares",
                  message: "Land holding size (5 hectares) exceeds requirement.",
                },
              ],
              missing_information: [],
              missing_documents: [],
            },
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Farmer Subsidy Scheme")).toBeInTheDocument();
    });

    expect(screen.getByText("Eligibility Gap Analysis")).toBeInTheDocument();
    expect(screen.getByText("Land holding size (5 hectares) exceeds requirement.")).toBeInTheDocument();
  });

  it("renders alternative schemes card on ineligible scheme cards when data is present", async () => {
    const citizenId = "cit-alt-user";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Test Citizen Alternatives" },
    });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        eligible_schemes: [],
        ineligible_schemes: [
          {
            scheme: {
              scheme_id: "sch-target",
              scheme_name: "Target Ineligible Scheme",
              status: "ACTIVE",
            },
            eligibility_result: false,
            rule_match_score: 40.0,
            alternative_schemes: [
              {
                scheme_id: "sch-alt-discovered",
                scheme_name: "Alternative Support Scheme",
                department_name: "Welfare Dept",
                rule_match_score: 90.0,
                suggestion_reason: "Matches your farming category and profile.",
                is_confirmed_eligible: true,
              },
            ],
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Target Ineligible Scheme")).toBeInTheDocument();
    });

    expect(screen.getByText("Suggested Alternative Schemes")).toBeInTheDocument();
    expect(screen.getByText("Alternative Support Scheme")).toBeInTheDocument();
    expect(screen.getByText("Confirmed Eligible")).toBeInTheDocument();
    expect(screen.getByText("Matches your farming category and profile.")).toBeInTheDocument();
  });

  it("renders What-If Simulation component on ResultsPage for valid citizenId", async () => {
    const citizenId = "cit-sim-integ";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Citizen Sim" },
    });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        eligible_schemes: [],
        ineligible_schemes: [],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("What-If Eligibility Simulation")).toBeInTheDocument();
    });

    expect(screen.getByRole("button", { name: /open simulation/i })).toBeInTheDocument();
  });

  it("renders prominent warning for stale eligible schemes and hides normal confirmation text", async () => {
    const citizenId = "cit-stale-eligible";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Citizen Stale" },
    });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        eligible_schemes: [
          {
            scheme: {
              scheme_id: "sch-stale-1",
              scheme_name: "Modified Subsidy Scheme",
              status: "ACTIVE",
            },
            eligibility_result: true,
            is_stale: true,
            rule_match_score: 95.0,
            recommendation_explanation: "Scheme rules changed since your last evaluation.",
          },
        ],
        ineligible_schemes: [],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Modified Subsidy Scheme")).toBeInTheDocument();
    });

    // Warning message and badges must be displayed
    expect(
      screen.getByText(
        "Scheme rules have changed since your last evaluation. This result may no longer be accurate. Re-evaluate before relying on it."
      )
    ).toBeInTheDocument();
    expect(screen.getAllByText(/STALE/i).length).toBeGreaterThan(0);

    // Normal confirmation text must NOT be displayed for stale items
    expect(
      screen.queryByText("Your information meets the stored eligibility requirements.")
    ).not.toBeInTheDocument();

    // Visual distinction: card has amber accent border, not green ok border
    const cardElement = screen.getByText("Modified Subsidy Scheme").closest(".bg-paper-raised");
    expect(cardElement).toHaveClass("border-l-accent");
    expect(cardElement).not.toHaveClass("border-l-ok");
  });

  it("renders prominent warning for stale ineligible schemes as well", async () => {
    const citizenId = "cit-stale-ineligible";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Citizen Ineligible Stale" },
    });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        eligible_schemes: [],
        ineligible_schemes: [
          {
            scheme: {
              scheme_id: "sch-stale-2",
              scheme_name: "Updated Pension Scheme",
              status: "ACTIVE",
            },
            eligibility_result: false,
            is_stale: true,
            rule_match_score: 40.0,
            reason: "Age threshold was updated.",
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Updated Pension Scheme")).toBeInTheDocument();
    });

    // Warning message and badge must be present in ineligible section
    expect(
      screen.getByText(
        "Scheme rules have changed since your last evaluation. This result may no longer be accurate. Re-evaluate before relying on it."
      )
    ).toBeInTheDocument();
    expect(screen.getAllByText(/STALE/i).length).toBeGreaterThan(0);

    // Definitive ineligibility statement must NOT be displayed for stale items
    expect(
      screen.queryByText(
        "You are not currently eligible because this eligibility condition was not satisfied."
      )
    ).not.toBeInTheDocument();

    // Neutral statement must be displayed instead
    expect(
      screen.getByText(
        "Your previous evaluation found that you did not meet the stored eligibility requirements. Because the scheme rules have changed, this result may no longer be accurate."
      )
    ).toBeInTheDocument();
  });

  it("handles HTTP 422 incomplete profile by displaying incomplete profile banner with missing field labels", async () => {
    const citizenId = "cit-inc-1";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Incomplete Citizen" },
    });
    api.eligibilityService.evaluate.mockRejectedValue({
      response: {
        status: 422,
        data: {
          detail: {
            message: "Profile is incomplete for eligibility evaluation. Please complete required profile fields.",
            profile_status: "INCOMPLETE",
            profile_completion: 40,
            missing_field_labels: ["Annual Income", "Social Category", "State / Location"],
          },
        },
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Profile Incomplete")).toBeInTheDocument();
    });

    expect(screen.getByText(/Evaluation Paused: Missing Information/i)).toBeInTheDocument();
    expect(screen.getByText("Annual Income")).toBeInTheDocument();
    expect(screen.getByText("Social Category")).toBeInTheDocument();
    expect(screen.getByText("State / Location")).toBeInTheDocument();
    expect(screen.getByText("40%")).toBeInTheDocument();

    // Verify navigation links
    const questionnaireBtn = screen.getByRole("link", { name: /Complete Profile Questionnaire/i });
    expect(questionnaireBtn).toHaveAttribute("href", "/check-eligibility");

    const profileBtn = screen.getByRole("link", { name: /View Profile Details/i });
    expect(profileBtn).toHaveAttribute("href", "/profile");

    // Must NOT fall through to EmptyState
    expect(screen.queryByText(/No evaluated schemes currently match/i)).not.toBeInTheDocument();
  });

  it("handles HTTP 422 with missing_fields fallback if missing_field_labels is absent", async () => {
    const citizenId = "cit-inc-2";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Incomplete Citizen 2" },
    });
    api.eligibilityService.evaluate.mockRejectedValue({
      response: {
        status: 422,
        data: {
          detail: {
            message: "Profile is incomplete for eligibility evaluation.",
            missing_fields: ["Date of Birth", "Gender"],
          },
        },
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Profile Incomplete")).toBeInTheDocument();
    });

    expect(screen.getByText("Date of Birth")).toBeInTheDocument();
    expect(screen.getByText("Gender")).toBeInTheDocument();
    expect(screen.queryByText(/No evaluated schemes currently match/i)).not.toBeInTheDocument();
  });

  it("preserves fallback to stored recommendations on non-404, non-422 evaluation failure", async () => {
    const citizenId = "cit-tol-1";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Tolerant Citizen" },
    });
    api.eligibilityService.evaluate.mockRejectedValue({
      response: { status: 500, data: { detail: "Internal Server Error" } },
    });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        eligible_schemes: [
          {
            scheme: {
              scheme_id: "sch-stored",
              scheme_name: "Previously Stored Scheme",
              status: "ACTIVE",
            },
            eligibility_result: true,
            rule_match_score: 95.0,
          },
        ],
        ineligible_schemes: [],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Previously Stored Scheme")).toBeInTheDocument();
    });
  });

  it("renders information needed schemes in a dedicated section with missing critical facts", async () => {
    const citizenId = "cit-tri-state";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Tri-State Citizen", citizen_type: "Student" },
    });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        total_schemes_evaluated: 3,
        eligible_count: 1,
        ineligible_count: 1,
        information_needed_count: 1,
        eligible_schemes: [
          {
            scheme: { scheme_id: "sch-1", scheme_name: "Eligible Scheme", status: "ACTIVE" },
            eligibility_result: true,
            rule_match_score: 100.0,
          },
        ],
        ineligible_schemes: [
          {
            scheme: { scheme_id: "sch-2", scheme_name: "Ineligible Scheme", status: "ACTIVE" },
            eligibility_result: false,
            rule_match_score: 25.0,
          },
        ],
        information_needed_schemes: [
          {
            scheme: { scheme_id: "sch-3", scheme_name: "Scholarship with Income Cap", status: "ACTIVE" },
            eligibility_result: false,
            eligibility_status: "INSUFFICIENT_INFORMATION",
            rule_match_score: 50.0,
            reason: "Eligibility cannot be determined: missing information for annual_income.",
            missing_critical_facts: ["annual_income"],
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Scholarship with Income Cap")).toBeInTheDocument();
    });

    expect(screen.getByText("INFORMATION NEEDED")).toBeInTheDocument();
    expect(screen.getByText("Information needed")).toBeInTheDocument();
    expect(screen.getByText("annual income")).toBeInTheDocument();
    expect(screen.getByText("Annual family income")).toBeInTheDocument();
    expect(screen.getByText("Provide missing info")).toBeInTheDocument();
  });

  it("Member 2: correctly partitions INSUFFICIENT_INFORMATION schemes even if placed in ineligible_schemes by legacy response", async () => {
    const citizenId = "cit-tri-1";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Tri Citizen", citizen_type: "Farmer" },
    });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        total_schemes_evaluated: 2,
        eligible_count: 1,
        ineligible_count: 1,
        eligible_schemes: [
          {
            scheme: { scheme_id: "sch-1", scheme_name: "PM-KISAN", status: "ACTIVE" },
            eligibility_result: true,
            eligibility_status: "ELIGIBLE",
            rule_match_score: 100.0,
            scheme_version_number: 2,
          },
        ],
        ineligible_schemes: [
          {
            scheme: { scheme_id: "sch-2", scheme_name: "Land Subsidy", status: "ACTIVE" },
            eligibility_result: false,
            eligibility_status: "INSUFFICIENT_INFORMATION",
            rule_match_score: 50.0,
            missing_critical_facts: ["land_holding_size"],
            reason: "Missing land_holding_size",
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("PM-KISAN")).toBeInTheDocument();
      expect(screen.getByText("Land Subsidy")).toBeInTheDocument();
    });

    // Land Subsidy must be under Information Needed despite being in ineligible_schemes array
    expect(screen.getByText("Land holding size")).toBeInTheDocument();
    expect(screen.getByText("v2")).toBeInTheDocument();
  });

  it("Member 2: displays System Evaluation Notice and retry button for technical errors rather than citizen disqualification", async () => {
    const citizenId = "cit-tech-err";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Tech Error Citizen", citizen_type: "General" },
    });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        total_schemes_evaluated: 1,
        eligible_count: 0,
        ineligible_count: 1,
        eligible_schemes: [],
        ineligible_schemes: [
          {
            scheme: { scheme_id: "sch-err", scheme_name: "Malformed Scheme", status: "ACTIVE" },
            eligibility_result: false,
            eligibility_status: "NOT_ELIGIBLE",
            evaluation_details: {
              ast_diagnostics: ["Syntax error in AST expression"],
              rule_tree_outcome: { status: "MALFORMED" },
            },
            reason: "System evaluation error: Malformed AST rule tree",
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Malformed Scheme")).toBeInTheDocument();
    });

    // Must show System Evaluation Notice
    expect(screen.getByText(/System Evaluation Notice:/i)).toBeInTheDocument();
    expect(screen.getByText(/does not indicate you are disqualified/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry evaluation/i })).toBeInTheDocument();

    // Must NOT show normal citizen disqualification message
    expect(
      screen.queryByText(/You are not currently eligible because this eligibility condition was not satisfied/i)
    ).not.toBeInTheDocument();
  });

  it("Member 2: Re-evaluate All button triggers eligibilityService.evaluate", async () => {
    const citizenId = "cit-reeval";
    api.citizenService.get.mockImplementation(() =>
      Promise.resolve({
        data: { citizen_id: citizenId, full_name: "Reeval Citizen", citizen_type: "General" },
      })
    );
    api.eligibilityService.evaluate.mockImplementation(() => Promise.resolve({ data: [] }));
    api.recommendationService.getForCitizen.mockImplementation(() =>
      Promise.resolve({
        data: {
          citizen_id: citizenId,
          total_schemes_evaluated: 1,
          eligible_count: 1,
          ineligible_count: 0,
          eligible_schemes: [
            {
              scheme: { scheme_id: "sch-1", scheme_name: "Test Scheme", status: "ACTIVE" },
              eligibility_result: true,
              eligibility_status: "ELIGIBLE",
            },
          ],
          ineligible_schemes: [],
        },
      })
    );

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Test Scheme")).toBeInTheDocument();
    });

    const reevalBtn = screen.getByRole("button", { name: /re-evaluate all/i });
    fireEvent.click(reevalBtn);

    await waitFor(() => {
      expect(api.eligibilityService.evaluate).toHaveBeenCalledWith(citizenId);
    });
  });
});

describe("ResultsPage Phase 4B Batch 1B optimization", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("1. Fresh assessment: loads recommendations without calling POST /eligibility/evaluate", async () => {
    const citizenId = "cit-fresh-1";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Fresh Citizen", citizen_type: "Farmer" },
    });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        total_schemes_evaluated: 2,
        eligible_count: 1,
        ineligible_count: 1,
        information_needed_count: 0,
        is_stale: false,
        requires_reevaluation: false,
        reevaluation_reason: null,
        eligible_schemes: [
          {
            scheme: { scheme_id: "s1", scheme_name: "Fresh Eligible Scheme", status: "ACTIVE" },
            eligibility_result: true,
            eligibility_status: "ELIGIBLE",
            is_stale: false,
          },
        ],
        ineligible_schemes: [
          {
            scheme: { scheme_id: "s2", scheme_name: "Fresh Ineligible Scheme", status: "ACTIVE" },
            eligibility_result: false,
            eligibility_status: "NOT_ELIGIBLE",
            is_stale: false,
          },
        ],
        information_needed_schemes: [],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Fresh Eligible Scheme")).toBeInTheDocument();
    });

    expect(api.recommendationService.getForCitizen).toHaveBeenCalledTimes(1);
    expect(api.eligibilityService.evaluate).not.toHaveBeenCalled();
  });

  it("2. Stale assessment: triggers POST /eligibility/evaluate then reloads recommendations", async () => {
    const citizenId = "cit-stale-opt";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Stale Citizen", citizen_type: "Student" },
    });
    api.recommendationService.getForCitizen
      .mockResolvedValueOnce({
        data: {
          citizen_id: citizenId,
          total_schemes_evaluated: 1,
          eligible_count: 1,
          ineligible_count: 0,
          is_stale: true,
          requires_reevaluation: true,
          reevaluation_reason: "profile_updated",
          eligible_schemes: [
            {
              scheme: { scheme_id: "s1", scheme_name: "Old Cached Scheme", status: "ACTIVE" },
              eligibility_result: true,
              eligibility_status: "ELIGIBLE",
              is_stale: true,
            },
          ],
          ineligible_schemes: [],
          information_needed_schemes: [],
        },
      })
      .mockResolvedValueOnce({
        data: {
          citizen_id: citizenId,
          total_schemes_evaluated: 1,
          eligible_count: 1,
          ineligible_count: 0,
          is_stale: false,
          requires_reevaluation: false,
          eligible_schemes: [
            {
              scheme: { scheme_id: "s1", scheme_name: "Refreshed Scheme Result", status: "ACTIVE" },
              eligibility_result: true,
              eligibility_status: "ELIGIBLE",
              is_stale: false,
            },
          ],
          ineligible_schemes: [],
          information_needed_schemes: [],
        },
      });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Refreshed Scheme Result")).toBeInTheDocument();
    });

    expect(api.eligibilityService.evaluate).toHaveBeenCalledTimes(1);
    expect(api.eligibilityService.evaluate).toHaveBeenCalledWith(citizenId);
    expect(api.recommendationService.getForCitizen).toHaveBeenCalledTimes(2);
  });

  it("3. No assessment: triggers initial POST /eligibility/evaluate then loads results", async () => {
    const citizenId = "cit-empty-opt";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "New Citizen", citizen_type: "General" },
    });
    api.recommendationService.getForCitizen
      .mockResolvedValueOnce({
        data: {
          citizen_id: citizenId,
          total_schemes_evaluated: 0,
          eligible_count: 0,
          ineligible_count: 0,
          requires_reevaluation: true,
          reevaluation_reason: "no_assessments",
          eligible_schemes: [],
          ineligible_schemes: [],
          information_needed_schemes: [],
        },
      })
      .mockResolvedValueOnce({
        data: {
          citizen_id: citizenId,
          total_schemes_evaluated: 1,
          eligible_count: 1,
          ineligible_count: 0,
          requires_reevaluation: false,
          eligible_schemes: [
            {
              scheme: { scheme_id: "s-init", scheme_name: "Initially Evaluated Scheme", status: "ACTIVE" },
              eligibility_result: true,
              eligibility_status: "ELIGIBLE",
              is_stale: false,
            },
          ],
          ineligible_schemes: [],
          information_needed_schemes: [],
        },
      });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Initially Evaluated Scheme")).toBeInTheDocument();
    });

    expect(api.eligibilityService.evaluate).toHaveBeenCalledTimes(1);
    expect(api.recommendationService.getForCitizen).toHaveBeenCalledTimes(2);
  });

  it("4. Manual reevaluation: clicking Re-evaluate All triggers POST evaluation even when fresh", async () => {
    const citizenId = "cit-manual-opt";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Manual Citizen", citizen_type: "General" },
    });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        total_schemes_evaluated: 1,
        eligible_count: 1,
        ineligible_count: 0,
        is_stale: false,
        requires_reevaluation: false,
        eligible_schemes: [
          {
            scheme: { scheme_id: "s-man", scheme_name: "Manual Check Scheme", status: "ACTIVE" },
            eligibility_result: true,
            eligibility_status: "ELIGIBLE",
          },
        ],
        ineligible_schemes: [],
        information_needed_schemes: [],
      },
    });
    api.eligibilityService.evaluate.mockResolvedValue({ data: [] });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Manual Check Scheme")).toBeInTheDocument();
    });
    expect(api.eligibilityService.evaluate).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /re-evaluate all/i }));

    await waitFor(() => {
      expect(api.eligibilityService.evaluate).toHaveBeenCalledTimes(1);
      expect(api.recommendationService.getForCitizen).toHaveBeenCalledTimes(2);
    });
  });

  it("5. Failed evaluation: stale/missing evaluation failure shows ErrorState instead of stale data", async () => {
    const citizenId = "cit-fail-opt";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Fail Citizen" },
    });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        total_schemes_evaluated: 1,
        eligible_count: 1,
        ineligible_count: 0,
        is_stale: true,
        requires_reevaluation: true,
        eligible_schemes: [
          {
            scheme: { scheme_id: "s-stale", scheme_name: "Should Not Appear Stale", status: "ACTIVE" },
            eligibility_result: true,
            is_stale: true,
          },
        ],
        ineligible_schemes: [],
        information_needed_schemes: [],
      },
    });
    api.eligibilityService.evaluate.mockRejectedValue({
      response: { status: 500, data: { detail: "Backend failure" } },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Unable to load your eligibility results.")).toBeInTheDocument();
    });
    expect(screen.queryByText("Should Not Appear Stale")).not.toBeInTheDocument();
  });

  it("6. Preserves all three eligibility outcomes cleanly on fresh load", async () => {
    const citizenId = "cit-all-3";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Tri Citizen", citizen_type: "Student" },
    });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        total_schemes_evaluated: 3,
        eligible_count: 1,
        ineligible_count: 1,
        information_needed_count: 1,
        is_stale: false,
        requires_reevaluation: false,
        eligible_schemes: [
          {
            scheme: { scheme_id: "s-el", scheme_name: "Scheme Alpha Eligible", status: "ACTIVE" },
            eligibility_result: true,
            eligibility_status: "ELIGIBLE",
          },
        ],
        information_needed_schemes: [
          {
            scheme: { scheme_id: "s-inf", scheme_name: "Scheme Beta Info", status: "ACTIVE" },
            eligibility_result: false,
            eligibility_status: "INSUFFICIENT_INFORMATION",
            missing_critical_facts: ["annual_income"],
          },
        ],
        ineligible_schemes: [
          {
            scheme: { scheme_id: "s-nel", scheme_name: "Scheme Gamma Ineligible", status: "ACTIVE" },
            eligibility_result: false,
            eligibility_status: "NOT_ELIGIBLE",
          },
        ],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Scheme Alpha Eligible")).toBeInTheDocument();
      expect(screen.getByText("Scheme Beta Info")).toBeInTheDocument();
      expect(screen.getByText("Scheme Gamma Ineligible")).toBeInTheDocument();
    });
    expect(api.eligibilityService.evaluate).not.toHaveBeenCalled();
  });

  it("7. Fresh results + failed manual reevaluation: keeps fresh cards visible and shows error alert", async () => {
    const citizenId = "cit-manual-fail-fresh";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Fresh Manual Fail", citizen_type: "General" },
    });
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        total_schemes_evaluated: 3,
        eligible_count: 1,
        ineligible_count: 1,
        information_needed_count: 1,
        is_stale: false,
        requires_reevaluation: false,
        eligible_schemes: [
          {
            scheme: { scheme_id: "s-el", scheme_name: "Fresh Eligible Card", status: "ACTIVE" },
            eligibility_result: true,
            eligibility_status: "ELIGIBLE",
          },
        ],
        information_needed_schemes: [
          {
            scheme: { scheme_id: "s-inf", scheme_name: "Fresh Info Card", status: "ACTIVE" },
            eligibility_result: false,
            eligibility_status: "INSUFFICIENT_INFORMATION",
            missing_critical_facts: ["annual_income"],
          },
        ],
        ineligible_schemes: [
          {
            scheme: { scheme_id: "s-nel", scheme_name: "Fresh Ineligible Card", status: "ACTIVE" },
            eligibility_result: false,
            eligibility_status: "NOT_ELIGIBLE",
          },
        ],
      },
    });
    api.eligibilityService.evaluate.mockRejectedValue({
      response: { status: 500, data: { detail: "Server error" } },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Fresh Eligible Card")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /re-evaluate all/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Re-evaluation failed. Please try again.");
    });

    // Valid fresh cards across all three outcomes remain displayed
    expect(screen.getByText("Fresh Eligible Card")).toBeInTheDocument();
    expect(screen.getByText("Fresh Info Card")).toBeInTheDocument();
    expect(screen.getByText("Fresh Ineligible Card")).toBeInTheDocument();
  });

  it("8. Stale results + failed manual reevaluation: hides stale cards and shows ErrorState", async () => {
    const citizenId = "cit-manual-fail-stale";
    api.citizenService.get.mockResolvedValue({
      data: { citizen_id: citizenId, full_name: "Stale Manual Fail", citizen_type: "General" },
    });
    // First mount: auto-reeval succeeds (resolve #1) but backend still returns stale item (edge state)
    api.eligibilityService.evaluate
      .mockResolvedValueOnce({ data: [] })
      .mockRejectedValueOnce({ response: { status: 500, data: { detail: "Upstream timeout" } } });

    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: citizenId,
        total_schemes_evaluated: 1,
        eligible_count: 1,
        ineligible_count: 0,
        is_stale: true,
        requires_reevaluation: true,
        eligible_schemes: [
          {
            scheme: { scheme_id: "s-st", scheme_name: "Stale Visible Card", status: "ACTIVE" },
            eligibility_result: true,
            eligibility_status: "ELIGIBLE",
            is_stale: true,
          },
        ],
        ineligible_schemes: [],
        information_needed_schemes: [],
      },
    });

    render(
      <MemoryRouter initialEntries={[`/results/${citizenId}`]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Stale Visible Card")).toBeInTheDocument();
    });

    // Trigger manual reevaluation which fails with 500
    fireEvent.click(screen.getByRole("button", { name: /re-evaluate all/i }));

    await waitFor(() => {
      expect(screen.getByText("Unable to load your eligibility results.")).toBeInTheDocument();
    });
    expect(screen.queryByText("Stale Visible Card")).not.toBeInTheDocument();
  });
});
