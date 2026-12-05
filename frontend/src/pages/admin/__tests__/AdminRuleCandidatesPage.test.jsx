import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import AdminRuleCandidatesPage from "../AdminRuleCandidatesPage";
import { api, adminService } from "../../../services/api";

const { mockApi, mockAdminService } = vi.hoisted(() => {
  const mApi = { get: vi.fn(), post: vi.fn(), patch: vi.fn() };
  const mAdmin = {
    listRuleCandidates: vi.fn(),
    reviewRuleCandidate: vi.fn(),
    getRuleCandidateDiff: vi.fn(),
    publishRuleCandidate: vi.fn(),
  };
  return { mockApi: mApi, mockAdminService: mAdmin };
});

vi.mock("../../../services/api", () => ({
  default: mockApi,
  api: mockApi,
  adminService: mockAdminService,
}));

const CANDIDATES_PAGE = {
  items: [
    {
      candidate_id: "cand-1",
      source_document_id: "snap-123",
      parameter_name: "annual_income",
      operator: "<=",
      required_value: "250000",
      unit: "INR",
      rule_description: "Annual family income must not exceed ₹250000",
      source_text: "Annual family income should not exceed Rs 2,50,000 from all sources.",
      source_section: "sentence:1",
      confidence: 0.95,
      status: "EXTRACTED",
      extraction_method: "NLP_RULE_BASED",
      model_provider: "deterministic",
      model_version: "v1",
      created_at: "2026-10-01T10:00:00Z",
    },
    {
      candidate_id: "cand-2",
      source_document_id: "snap-123",
      parameter_name: "age",
      operator: ">=",
      required_value: "60",
      unit: "years",
      rule_description: "Senior citizens aged 60 and above",
      source_text: "Senior citizens aged 60 years and above are eligible.",
      source_section: "sentence:2",
      confidence: 0.90,
      status: "APPROVED",
      extraction_method: "LLM",
      model_provider: "gemini",
      model_version: "gemini-1.5-flash",
      created_at: "2026-10-01T10:02:00Z",
    },
  ],
  total: 2,
  page: 1,
  page_size: 25,
  total_pages: 1,
};

function renderPage() {
  return render(
    <MemoryRouter>
      <AdminRuleCandidatesPage />
    </MemoryRouter>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({
    data: CANDIDATES_PAGE,
  });
  adminService.listRuleCandidates.mockResolvedValue({
    data: CANDIDATES_PAGE,
  });
});

describe("AdminRuleCandidatesPage", () => {
  it("renders rule candidates table with condition, evidence quote, confidence, and status", async () => {
    renderPage();
    expect(await screen.findByText("Rule Candidate Review Queue")).toBeInTheDocument();
    expect(await screen.findByText("annual_income")).toBeInTheDocument();
    expect(screen.getByText("age")).toBeInTheDocument();
    expect(screen.getByText("95%")).toBeInTheDocument();
    expect(screen.getByText("90%")).toBeInTheDocument();
    expect(
      screen.getByText(/Annual family income should not exceed Rs 2,50,000/)
    ).toBeInTheDocument();
    expect(screen.getByText("EXTRACTED")).toBeInTheDocument();
    expect(screen.getByText("APPROVED")).toBeInTheDocument();
  });

  it("handles status filter changes", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("annual_income");

    const statusFilter = screen.getByDisplayValue("All Statuses");
    await user.selectOptions(statusFilter, "EXTRACTED");

    await waitFor(() => {
      expect(api.get).toHaveBeenCalledWith(
        "/admin/rule-candidates",
        expect.objectContaining({
          params: expect.objectContaining({ status: "EXTRACTED" }),
        })
      );
    });
  });

  it("handles candidate review decision from table", async () => {
    const user = userEvent.setup();
    adminService.reviewRuleCandidate.mockResolvedValue({
      data: { ...CANDIDATES_PAGE.items[0], status: "APPROVED" },
    });

    renderPage();
    await screen.findByText("annual_income");
    const approveBtns = screen.getAllByRole("button", { name: "Approve" });
    await user.click(approveBtns[0]);

    expect(screen.getByText("Candidate Review: APPROVED")).toBeInTheDocument();
    const confirmBtn = screen.getByRole("button", { name: "Approve Rule" });
    await user.click(confirmBtn);

    await waitFor(() => {
      expect(adminService.reviewRuleCandidate).toHaveBeenCalledWith("cand-1", {
        decision: "APPROVED",
        review_notes: undefined,
      });
    });
  });

  it("displays honest empty state when no candidates found", async () => {
    api.get.mockResolvedValue({
      data: { items: [], total: 0, page: 1, page_size: 25, total_pages: 0 },
    });
    adminService.listRuleCandidates.mockResolvedValue({
      data: { items: [], total: 0, page: 1, page_size: 25, total_pages: 0 },
    });

    renderPage();
    expect(await screen.findByText("No rule candidates found")).toBeInTheDocument();
  });

  it("displays Diff & Publish button ONLY for APPROVED candidate and opens diff modal", async () => {
    const user = userEvent.setup();
    mockAdminService.getRuleCandidateDiff.mockResolvedValue({
      data: {
        candidate_id: "cand-2",
        scheme_id: "scheme-1",
        target_version_number: 1,
        is_initial_version: true,
        has_changes: true,
        changes: [],
        logic_changes: [],
      },
    });

    renderPage();
    await screen.findByText("annual_income");

    // Only cand-2 is APPROVED, so only 1 "Diff & Publish" button exists
    const diffPublishBtns = screen.getAllByRole("button", { name: "Diff & Publish" });
    expect(diffPublishBtns).toHaveLength(1);

    await user.click(diffPublishBtns[0]);
    expect(await screen.findByText(/Candidate Policy Diff/i)).toBeInTheDocument();
  });
});
