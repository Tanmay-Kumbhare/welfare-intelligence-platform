import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import CheckEligibilityPage from "./CheckEligibilityPage";
import * as api from "../services/api";
import { setStoredCitizenId } from "../utils/citizenStorage";
import {
  FORM_DETAIL,
  CITIZEN,
  submissionResponse,
  httpError,
  typedAnswer,
} from "../test/fixtures";

vi.mock("../services/api", () => ({
  authService: {
    me: vi.fn(),
  },
  citizenService: {
    get: vi.fn(),
    register: vi.fn(),
  },
  formService: {
    getActive: vi.fn(),
    getPrefill: vi.fn(),
  },
  eligibilityService: {
    evaluate: vi.fn(),
  },
  recommendationService: {
    getForCitizen: vi.fn(),
  },
  formSubmissionService: {
    create: vi.fn(),
    get: vi.fn(),
    update: vi.fn(),
    complete: vi.fn(),
    normalize: vi.fn(),
  },
}));

const CITIZEN_FULL = {
  ...CITIZEN,
  date_of_birth: "2000-01-01",
  gender: "FEMALE",
  profile_status: "COMPLETE",
  profile_completion: 100,
  missing_fields: [],
};

const SAMPLE_RECOMMENDATION = {
  eligible_schemes: [
    {
      scheme: {
        scheme_id: "sch-0001",
        scheme_name: "Post Matric Scholarship",
        department_name: "Higher Education",
        status: "ACTIVE",
        benefit_description: "Financial assistance for post-matriculation studies.",
      },
      match_score: 95,
      document_status: "COMPLETE",
      scheme_documents: [],
    },
  ],
  ineligible_schemes: [],
};

function renderPage(pathOrEntries = "/check-eligibility?mode=form") {
  const initialEntries = Array.isArray(pathOrEntries) ? pathOrEntries : [pathOrEntries];
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <CheckEligibilityPage />
    </MemoryRouter>,
  );
}

async function reachLastFormSection() {
  await screen.findByRole("heading", { name: FORM_DETAIL.form_name });
  await userEvent.click(screen.getByRole("button", { name: /next section/i }));
  await screen.findByRole("heading", { name: /education/i });
  await userEvent.click(screen.getByRole("button", { name: /next section/i }));
  await screen.findByRole("heading", { name: /financial/i });
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  api.authService.me.mockReset().mockResolvedValue({
    data: { user_id: "user-001", citizen_id: CITIZEN.citizen_id },
  });
  api.citizenService.get.mockReset().mockResolvedValue({ data: CITIZEN_FULL });
  api.formService.getActive.mockReset().mockResolvedValue({ data: FORM_DETAIL });
  api.eligibilityService.evaluate.mockReset().mockResolvedValue({
    data: { message: "Evaluation complete" },
  });
  api.recommendationService.getForCitizen.mockReset().mockResolvedValue({
    data: { eligible_schemes: [], ineligible_schemes: [] },
  });
  api.formSubmissionService.create.mockReset().mockResolvedValue({
    data: submissionResponse(),
  });
  api.formSubmissionService.get.mockReset();
  api.formSubmissionService.update.mockReset().mockImplementation((id, body) =>
    Promise.resolve({
      data: submissionResponse({
        completion_percentage: 40,
        answers: body.answers.map((answer) =>
          typedAnswer(answer.question_id, answer.value),
        ),
      }),
    }),
  );
  api.formSubmissionService.complete.mockReset().mockResolvedValue({
    data: submissionResponse({ status: "COMPLETED" }),
  });
  api.formSubmissionService.normalize.mockReset().mockResolvedValue({
    data: { status: "NORMALIZED", facts_created: 8 },
  });
});

describe("CheckEligibilityPage — form loading", () => {
  it("shows a loading state, then renders the API-driven form in questionnaire mode", async () => {
    let resolveMe;
    api.authService.me.mockReturnValue(
      new Promise((resolve) => {
        resolveMe = resolve;
      }),
    );
    renderPage();

    expect(screen.getByText(/loading your profile/i)).toBeInTheDocument();
    resolveMe({ data: { user_id: "user-001", citizen_id: CITIZEN.citizen_id } });

    expect(
      await screen.findByRole("heading", { name: FORM_DETAIL.form_name }, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /personal information/i })).toBeInTheDocument();
    const sectionIndicators = await screen.findAllByText(/section 1 of 3/i);
    expect(sectionIndicators.length).toBeGreaterThan(0);
    expect(screen.getByLabelText(/marital status/i)).toBeInTheDocument();
    await waitFor(() =>
      expect(api.formSubmissionService.create).toHaveBeenCalledWith(
        FORM_DETAIL.form_code,
        { citizen_id: CITIZEN.citizen_id, answers: [] },
      ),
    );
  });

  it("shows an error state when the form API fails, with retry", async () => {
    api.formService.getActive.mockRejectedValueOnce(httpError(500, {}));
    renderPage();
    expect(await screen.findByText(/unable to load eligibility service/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /try again/i }));
    expect(
      await screen.findByRole("heading", { name: FORM_DETAIL.form_name }, { timeout: 5000 }),
    ).toBeInTheDocument();
  });

  it("renders sections and questions from the API definition, not hardcoded copies", async () => {
    const custom = {
      ...FORM_DETAIL,
      form_name: "Custom Profile",
      sections: [
        {
          ...FORM_DETAIL.sections[0],
          section_name: "Totally Custom Section",
          questions: [FORM_DETAIL.sections[0].questions[0]],
        },
      ],
    };
    api.formService.getActive.mockResolvedValue({ data: custom });
    renderPage();
    expect(await screen.findByRole("heading", { name: /custom profile/i })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: /totally custom section/i })).toBeInTheDocument();
    const sectionIndicators = await screen.findAllByText(/section 1 of 1/i);
    expect(sectionIndicators.length).toBeGreaterThan(0);
  });
});

describe("CheckEligibilityPage — authentication and profile gates", () => {
  it("shows login gate when user is unauthenticated", async () => {
    api.authService.me.mockRejectedValue(httpError(401, { detail: "Unauthorized" }));
    renderPage(["/check-eligibility"]);
    expect(await screen.findByRole("heading", { name: /check your eligibility/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /login \/ register/i })).toHaveAttribute("href", "/login");
    expect(api.citizenService.get).not.toHaveBeenCalled();
  });

  it("shows profile completion for a signed-in account without a citizen ID", async () => {
    api.authService.me.mockResolvedValue({ data: { email: "new@example.com" } });
    renderPage();

    expect(
      await screen.findByRole("heading", { name: /complete your profile/i }),
    ).toBeInTheDocument();
    expect(api.citizenService.get).not.toHaveBeenCalled();
  });

  it("prefers the signed-in account's citizen ID over a stale local pointer", async () => {
    setStoredCitizenId("stale-id");
    renderPage();

    expect(
      await screen.findByRole("heading", { name: FORM_DETAIL.form_name }, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(api.citizenService.get).toHaveBeenCalledWith(CITIZEN.citizen_id);
    expect(localStorage.getItem("vidyasetu.citizen_id")).toBe(CITIZEN.citizen_id);
  });

  it("shows service failures instead of treating them as a signed-out session", async () => {
    api.authService.me.mockRejectedValue(httpError(503, {}));
    renderPage();

    expect(
      await screen.findByText(/unable to load eligibility service/i),
    ).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /login \/ register/i })).not.toBeInTheDocument();
  });

  it("shows incomplete profile gate when citizen profile is incomplete in clean mode", async () => {
    api.citizenService.get.mockResolvedValue({
      data: {
        ...CITIZEN_FULL,
        profile_status: "INCOMPLETE",
        profile_completion: 40,
        missing_fields: ["Annual Income", "Social Category"],
      },
    });
    renderPage(["/check-eligibility"]);
    expect(await screen.findByRole("heading", { name: /complete your profile/i })).toBeInTheDocument();
    expect(screen.getByText(/annual income/i)).toBeInTheDocument();
    expect(screen.getByText(/social category/i)).toBeInTheDocument();
    expect(screen.getByText(/40%/i)).toBeInTheDocument();
  });

  it("sends authenticated citizen_id on submission create", async () => {
    renderPage();
    await screen.findByRole("heading", { name: FORM_DETAIL.form_name });
    await waitFor(() => expect(api.formSubmissionService.create).toHaveBeenCalled());
    expect(api.formSubmissionService.create.mock.calls[0][1].citizen_id).toBe(CITIZEN.citizen_id);
  });
});

describe("CheckEligibilityPage — wizard navigation and draft answers", () => {
  async function startOnForm() {
    renderPage();
    await screen.findByRole("heading", { name: FORM_DETAIL.form_name });
  }

  it("navigates forward and backward through wizard sections", async () => {
    await startOnForm();
    await userEvent.selectOptions(await screen.findByLabelText(/marital status/i), "MARRIED");
    await userEvent.click(screen.getByRole("button", { name: /next section/i }));
    const s2Indicators = await screen.findAllByText(/section 2 of 3/i);
    expect(s2Indicators.length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("button", { name: /^back$/i }));
    const s1Indicators = await screen.findAllByText(/section 1 of 3/i);
    expect(s1Indicators.length).toBeGreaterThan(0);
    expect(screen.getByLabelText(/marital status/i)).toHaveValue("MARRIED");
  });

  it("resumes a saved draft with answers restored", async () => {
    api.formSubmissionService.create.mockResolvedValue({
      data: submissionResponse({
        completion_percentage: 20,
        answers: [typedAnswer(FORM_DETAIL.sections[0].questions[0].question_id, "MARRIED")],
      }),
    });
    renderPage();
    await waitFor(() => {
      expect(screen.getByLabelText(/marital status/i)).toHaveValue("MARRIED");
    });
  });

  it("hides conditional questions in response to answers", async () => {
    await startOnForm();
    await userEvent.click(await screen.findByRole("button", { name: /next section/i }));
    await screen.findAllByText(/section 2 of 3/i);
    await userEvent.selectOptions(screen.getByLabelText(/currently studying/i), "NO");
    expect(screen.queryByLabelText(/which course/i)).not.toBeInTheDocument();
  });

  it("keeps the user on the current section when saving before navigation fails", async () => {
    api.formSubmissionService.update.mockRejectedValueOnce(httpError(503, {}));
    renderPage();
    await screen.findByRole("heading", { name: FORM_DETAIL.form_name });

    await userEvent.click(screen.getByRole("button", { name: /next section/i }));

    expect(
      await screen.findByText(/unable to save your answers/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /personal information/i })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /education/i })).not.toBeInTheDocument();
  });

  it("allows editing a section from the review step", async () => {
    renderPage();
    await reachLastFormSection();
    await userEvent.click(screen.getByRole("button", { name: /review answers/i }));

    expect(await screen.findByRole("heading", { name: /review your answers/i })).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole("button", { name: /^edit$/i })[0]);

    expect(
      await screen.findByRole("heading", { name: /personal information/i }),
    ).toBeInTheDocument();
  });
});

describe("CheckEligibilityPage — questionnaire completion and profile refresh lifecycle", () => {
  async function reachLastSection(initialCitizen = CITIZEN_FULL) {
    api.citizenService.get.mockResolvedValue({ data: initialCitizen });
    renderPage();
    await screen.findByRole("heading", { name: FORM_DETAIL.form_name });
    const nextBtn1 = await screen.findByRole("button", { name: /next section/i });
    await userEvent.click(nextBtn1);
    await screen.findAllByText(/section 2 of 3/i);
    const nextBtn2 = await screen.findByRole("button", { name: /next section/i });
    await userEvent.click(nextBtn2);
    await screen.findAllByText(/section 3 of 3/i);
    const reviewBtn = await screen.findByRole("button", { name: /review answers/i });
    await userEvent.click(reviewBtn);
    await screen.findByRole("heading", { name: /review your answers/i });
  }

  it("refreshes citizen profile after normalization and runs eligibility check when profile becomes complete", async () => {
    const incompleteCitizen = {
      ...CITIZEN_FULL,
      profile_status: "INCOMPLETE",
      profile_completion: 50,
      missing_fields: ["Annual Income"],
    };
    const completedCitizen = {
      ...CITIZEN_FULL,
      profile_status: "COMPLETE",
      profile_completion: 100,
      missing_fields: [],
    };

    await reachLastSection(incompleteCitizen);

    api.formSubmissionService.update.mockResolvedValue({ data: submissionResponse() });
    api.formSubmissionService.complete.mockResolvedValue({
      data: submissionResponse({ status: "COMPLETED", completed_at: "2026-09-16T10:05:00Z" }),
    });
    api.formSubmissionService.normalize.mockResolvedValue({
      data: { status: "NORMALIZED", facts_created: 8 },
    });
    api.citizenService.get.mockResolvedValue({ data: completedCitizen });
    api.recommendationService.getForCitizen.mockResolvedValue({ data: SAMPLE_RECOMMENDATION });

    await userEvent.click(screen.getByRole("button", { name: /submit & evaluate/i }));

    await waitFor(() => expect(api.formSubmissionService.normalize).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(api.citizenService.get).toHaveBeenCalledWith(CITIZEN.citizen_id));
    await waitFor(() => expect(api.eligibilityService.evaluate).toHaveBeenCalledWith(CITIZEN.citizen_id));
    await waitFor(() => expect(api.recommendationService.getForCitizen).toHaveBeenCalledWith(CITIZEN.citizen_id));

    expect(await screen.findByRole("heading", { name: /eligible for you/i })).toBeInTheDocument();
    expect(screen.getByText(/post matric scholarship/i)).toBeInTheDocument();
  });

  it("blocks eligibility evaluation and shows missing fields if profile remains incomplete after normalization", async () => {
    const incompleteCitizen = {
      ...CITIZEN_FULL,
      profile_status: "INCOMPLETE",
      profile_completion: 50,
      missing_fields: ["Annual Income", "Social Category"],
    };
    const stillIncompleteCitizen = {
      ...CITIZEN_FULL,
      profile_status: "INCOMPLETE",
      profile_completion: 75,
      missing_fields: ["Annual Income"],
    };

    await reachLastSection(incompleteCitizen);

    api.formSubmissionService.update.mockResolvedValue({ data: submissionResponse() });
    api.formSubmissionService.complete.mockResolvedValue({
      data: submissionResponse({ status: "COMPLETED", completed_at: "2026-09-16T10:05:00Z" }),
    });
    api.formSubmissionService.normalize.mockResolvedValue({
      data: { status: "NORMALIZED", facts_created: 4 },
    });
    api.citizenService.get.mockResolvedValue({ data: stillIncompleteCitizen });

    await userEvent.click(screen.getByRole("button", { name: /submit & evaluate/i }));

    await waitFor(() => expect(api.formSubmissionService.normalize).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(api.citizenService.get).toHaveBeenCalledWith(CITIZEN.citizen_id));

    expect(api.eligibilityService.evaluate).not.toHaveBeenCalled();
    expect(api.recommendationService.getForCitizen).not.toHaveBeenCalled();

    expect(await screen.findByRole("heading", { name: /complete your profile/i })).toBeInTheDocument();
    expect(screen.getByText(/annual income/i)).toBeInTheDocument();
    expect(screen.queryByText(/social category/i)).not.toBeInTheDocument();
    expect(screen.getByText(/75%/i)).toBeInTheDocument();
  });

  it("shows error state when submission update fails", async () => {
    await reachLastSection();
    api.formSubmissionService.update.mockRejectedValue(httpError(500, { detail: "Server error" }));
    await userEvent.click(screen.getByRole("button", { name: /submit & evaluate/i }));
    expect(await screen.findByText(/failed to submit form answers/i)).toBeInTheDocument();
  });

  it("saves progress, clears hidden answers, and completes the form lifecycle", async () => {
    renderPage();
    await screen.findByRole("heading", { name: FORM_DETAIL.form_name });

    const maritalStatus = screen.getByLabelText(/marital status/i);
    await userEvent.selectOptions(maritalStatus, "MARRIED");
    await userEvent.click(screen.getByRole("button", { name: /next section/i }));
    expect(await screen.findByRole("heading", { name: /education/i })).toBeInTheDocument();

    const studying = await screen.findByLabelText(/currently studying/i);
    await userEvent.selectOptions(studying, "YES");
    const course = await screen.findByLabelText(/which course/i);
    await userEvent.type(course, "Computer Science");
    await userEvent.click(screen.getByRole("button", { name: /next section/i }));
    await screen.findByLabelText(/annual family income/i);
    await userEvent.click(screen.getByRole("button", { name: /^back$/i }));
    const studyingAgain = await screen.findByLabelText(/currently studying/i);
    await userEvent.selectOptions(studyingAgain, "NO");
    expect(screen.queryByLabelText(/which course/i)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /next section/i }));

    const income = await screen.findByLabelText(/annual family income/i);
    await userEvent.type(income, "240000");
    await userEvent.click(screen.getByRole("button", { name: /review answers/i }));
    expect(await screen.findByRole("heading", { name: /review your answers/i })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /submit & evaluate/i }));

    await waitFor(() =>
      expect(api.formSubmissionService.update).toHaveBeenCalledWith(
        submissionResponse().submission_id,
        expect.objectContaining({
          citizen_id: CITIZEN.citizen_id,
          answers: expect.arrayContaining([
            expect.objectContaining({
              question_id: FORM_DETAIL.sections[0].questions[0].question_id,
              value: "MARRIED",
            }),
            expect.objectContaining({
              question_id: FORM_DETAIL.sections[2].questions[0].question_id,
              value: 240000,
            }),
          ]),
        }),
      ),
    );
    const [, updateBody] =
      api.formSubmissionService.update.mock.calls[
        api.formSubmissionService.update.mock.calls.length - 1
      ];
    expect(updateBody.answers).toContainEqual({
      question_id: FORM_DETAIL.sections[1].questions[1].question_id,
      value: null,
      source: "USER_INPUT",
    });
    expect(api.formSubmissionService.complete).toHaveBeenCalledWith(
      submissionResponse().submission_id,
      { citizen_id: CITIZEN.citizen_id },
    );
    expect(api.formSubmissionService.normalize).toHaveBeenCalledOnce();
    expect(api.eligibilityService.evaluate).toHaveBeenCalledWith(CITIZEN.citizen_id);
    expect(api.recommendationService.getForCitizen).toHaveBeenCalledWith(CITIZEN.citizen_id);
    expect(await screen.findByText(/no matching schemes found yet/i)).toBeInTheDocument();
  });

  it("maps backend missing-required errors to the matching question and section", async () => {
    api.formSubmissionService.complete.mockRejectedValue(
      httpError(422, {
        detail: {
          message: "Incomplete",
          missing_required: ["ANNUAL_INCOME"],
        },
      }),
    );
    renderPage();
    await reachLastFormSection();
    await userEvent.click(screen.getByRole("button", { name: /review answers/i }));
    await userEvent.click(screen.getByRole("button", { name: /submit & evaluate/i }));

    expect(
      await screen.findByText(/some required answers are still missing/i),
    ).toBeInTheDocument();
    expect(screen.getByText("This answer is required.")).toBeInTheDocument();
    expect(api.formSubmissionService.normalize).not.toHaveBeenCalled();
  });
});

describe("CheckEligibilityPage — clean eligibility view", () => {
  it("evaluates eligibility and displays recommendations on button click", async () => {
    api.recommendationService.getForCitizen.mockResolvedValue({ data: SAMPLE_RECOMMENDATION });
    renderPage(["/check-eligibility"]);
    expect(await screen.findByRole("heading", { name: /check scheme eligibility/i })).toBeInTheDocument();
    expect(screen.getByText(/profile complete/i)).toBeInTheDocument();

    const checkButton = screen.getByRole("button", { name: /check my eligibility/i });
    await userEvent.click(checkButton);

    await waitFor(() => expect(api.eligibilityService.evaluate).toHaveBeenCalledWith(CITIZEN.citizen_id));
    await waitFor(() => expect(api.recommendationService.getForCitizen).toHaveBeenCalledWith(CITIZEN.citizen_id));
    expect(await screen.findByRole("heading", { name: /eligible for you/i })).toBeInTheDocument();
  });
});

describe("CheckEligibilityPage — document status feedback", () => {
  it("renders distinct badges and icons for valid, invalid, review required, and missing documents", async () => {
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        eligible_schemes: [
          {
            scheme: {
              scheme_id: "sch-0001",
              scheme_name: "Post Matric Scholarship",
              department_name: "Higher Education",
              status: "ACTIVE",
              benefit_description: "Financial assistance.",
            },
            match_score: 95,
            document_status: "ACTION_REQUIRED",
            scheme_documents: [
              { document_type: "AADHAAR_CARD", name: "Aadhaar Card", required: true, status: "VALID" },
              { document_type: "INCOME_CERTIFICATE", name: "Income Certificate", required: true, status: "INVALID" },
              { document_type: "CASTE_CERTIFICATE", name: "Caste Certificate", required: true, status: "REVIEW_REQUIRED" },
              { document_type: "DOMICILE_CERTIFICATE", name: "Domicile Certificate", required: true, status: "MISSING" },
            ],
          },
        ],
        ineligible_schemes: [],
      },
    });

    renderPage(["/check-eligibility"]);
    const checkButton = await screen.findByRole("button", { name: /check my eligibility/i });
    await userEvent.click(checkButton);

    expect(await screen.findByText("✓ Verified")).toBeInTheDocument();
    expect(await screen.findByText("✕ Invalid")).toBeInTheDocument();
    expect(await screen.findByText("⚠ Review Required")).toBeInTheDocument();
    expect(await screen.findByText("⚠ Missing")).toBeInTheDocument();
  });

  it("prefills unanswered questionnaire fields from formService.getPrefill", async () => {
    api.citizenService.get.mockResolvedValue({ data: CITIZEN_FULL });
    api.formService.getPrefill.mockResolvedValue({
      data: {
        values: { MARITAL_STATUS: "SINGLE" },
      },
    });

    renderPage(["/check-eligibility?mode=form"]);

    const select = await screen.findByLabelText(/what is your marital status\?/i);
    await waitFor(() => expect(select).toHaveValue("SINGLE"));
    expect(screen.queryByText(/prefilled .* answer/i)).not.toBeInTheDocument();
  });

  it("displays concrete unmet eligibility conditions for excluded schemes instead of a generic summary", async () => {
    api.recommendationService.getForCitizen.mockResolvedValue({
      data: {
        eligible_schemes: [],
        ineligible_schemes: [
          {
            scheme: {
              scheme_id: "sch-obc-1",
              scheme_name: "Post-Matric Scholarship to OBC Students",
              department_name: "Backward Bahujan Welfare",
              status: "ACTIVE",
            },
            match_score: 69,
            reason: "Does not meet criteria: social_category",
            failed_rules: ["Applicant social category must be OBC"],
            evaluation_details: {
              groups: [
                {
                  group_name: "Category Check",
                  intra_group_operator: "AND",
                  rules: [
                    {
                      parameter: "social_category",
                      operator: "==",
                      required: "OBC",
                      actual: "GEN",
                      passed: false,
                      is_missing: false,
                      description: "Reserved for OBC applicants",
                    },
                  ],
                },
              ],
            },
          },
        ],
      },
    });

    renderPage(["/check-eligibility"]);
    await userEvent.click(await screen.findByRole("button", { name: /check my eligibility/i }));
    await userEvent.click(await screen.findByRole("button", { name: /why other schemes didn't match/i }));

    expect(screen.getAllByText(/Reason:/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/Social category/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("OBC").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("General").length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/One or more stored eligibility conditions were not met/i)).not.toBeInTheDocument();
  });

  it("restores previous eligibility results across page navigation (remount)", async () => {
    api.recommendationService.getForCitizen.mockResolvedValue({ data: SAMPLE_RECOMMENDATION });

    const firstRender = renderPage(["/check-eligibility"]);
    await userEvent.click(await screen.findByRole("button", { name: /check my eligibility/i }));
    expect(await screen.findByRole("heading", { name: /eligible for you/i })).toBeInTheDocument();

    firstRender.unmount();

    renderPage(["/check-eligibility"]);
    expect(await screen.findByRole("heading", { name: /eligible for you/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /re-check eligibility/i })).toBeInTheDocument();
  });
});
