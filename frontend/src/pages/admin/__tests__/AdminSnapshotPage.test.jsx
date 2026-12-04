import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import AdminSnapshotPage from "../AdminSnapshotPage";
import { adminService, api } from "../../../services/api";
import { httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
  adminService: {
    extractRulesFromSnapshot: vi.fn(),
    listSnapshotCandidates: vi.fn(),
    reviewRuleCandidate: vi.fn(),
    updateRuleCandidate: vi.fn(),
  },
}));

const SNAPSHOT = {
  source_document_id: "snap-1",
  source_id: "src-1",
  source_name: "Maharashtra Social Justice",
  scheme_id: null,
  document_name: "scheme-catalogue",
  document_url: "https://socialjustice.maharashtra.gov.in/schemes",
  version: 2,
  retrieved_at: "2026-10-01T10:00:00Z",
  content_hash: "a".repeat(64),
  processing_status: "PROCESSED",
  resource_id: "res-1",
  resource_name: "Scheme catalogue",
  ingestion_run_id: "run-1",
  run_status: "COMPLETED",
  http_status: 200,
  final_url: "https://socialjustice.maharashtra.gov.in/schemes/",
  content_type: "text/html; charset=utf-8",
  content_length: 1024,
  error_detail: null,
  contents: [
    {
      content_id: "content-1",
      content_type: "RAW",
      language: "en",
      processing_status: "PENDING",
      retrieved_at: "2026-10-01T10:00:00Z",
      char_length: 42,
    },
  ],
};

const CONTENT = {
  source_document_id: "snap-1",
  contents: [
    {
      content_id: "content-1",
      content_type: "RAW",
      language: "en",
      processing_status: "PENDING",
      extraction_version: "raw-v1",
      retrieved_at: "2026-10-01T10:00:00Z",
      raw_content: "<html>Snapshot body text</html>",
    },
  ],
};

const CANDIDATES = [
  {
    candidate_id: "cand-1",
    source_document_id: "snap-1",
    parameter_name: "annual_income",
    operator: "<=",
    required_value: "250000",
    unit: "INR",
    rule_description: "Annual family income must not exceed ₹250000",
    source_text: "Annual family income should not exceed Rs 2,50,000 from all sources.",
    confidence: 0.95,
    status: "EXTRACTED",
    group_name: "Eligibility Criteria",
    group_operator: "AND",
    extraction_method: "NLP_RULE_BASED",
    model_provider: "deterministic_regex",
    model_version: "nlp-rules-v1",
    extracted_at: "2026-10-01T10:05:00Z",
  },
];

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/admin/snapshots/snap-1"]}>
      <Routes>
        <Route path="/admin/snapshots/:id" element={<AdminSnapshotPage />} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) =>
    url === "/admin/snapshots/snap-1/content"
      ? Promise.resolve({ data: CONTENT })
      : Promise.resolve({ data: SNAPSHOT })
  );
  adminService.listSnapshotCandidates.mockResolvedValue({
    data: { items: CANDIDATES, total: 1 },
  });
});

describe("AdminSnapshotPage", () => {
  it("shows snapshot provenance and safe fetch evidence", async () => {
    renderPage();
    expect(await screen.findByText("scheme-catalogue")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Maharashtra Social Justice" })[0]).toHaveAttribute(
      "href",
      "/admin/sources/src-1"
    );
    expect(screen.getByRole("link", { name: "Scheme catalogue" })).toHaveAttribute(
      "href",
      "/admin/resources/res-1"
    );
    expect(screen.getAllByRole("link", { name: /run-1/ })[0]).toHaveAttribute(
      "href",
      "/admin/ingestion-runs/run-1"
    );
    expect(screen.getByText("200")).toBeInTheDocument();
    expect(screen.getByText("text/html; charset=utf-8")).toBeInTheDocument();
    expect(screen.getByText("1,024 bytes")).toBeInTheDocument();
    expect(screen.getByText(/Final URL/)).toBeInTheDocument();
    expect(screen.getByText("a".repeat(64))).toBeInTheDocument();
  });

  it("renders rule candidates with fact, operator, value, confidence, and source evidence quote", async () => {
    renderPage();
    expect(await screen.findByText("annual_income")).toBeInTheDocument();
    expect(screen.getByText("<=")).toBeInTheDocument();
    expect(screen.getAllByText(/250000/)[0]).toBeInTheDocument();
    expect(screen.getByText("95% confidence")).toBeInTheDocument();
    expect(
      screen.getByText(/Annual family income should not exceed Rs 2,50,000 from all sources\./)
    ).toBeInTheDocument();
    expect(screen.getByText("EXTRACTED")).toBeInTheDocument();
  });

  it("triggers rule extraction when clicking Extract Rules", async () => {
    const user = userEvent.setup();
    adminService.extractRulesFromSnapshot.mockResolvedValue({
      data: {
        extracted_count: 2,
        extraction_method: "NLP_RULE_BASED",
        model_provider: "deterministic",
        model_version: "v1",
      },
    });

    renderPage();
    await screen.findByText("scheme-catalogue");
    const extractBtn = screen.getByRole("button", { name: "Extract Rules" });
    await user.click(extractBtn);

    await waitFor(() => {
      expect(adminService.extractRulesFromSnapshot).toHaveBeenCalledWith("snap-1", {
        force_strategy: "auto",
        scheme_id: null,
      });
    });
    expect(
      await screen.findByText(/Successfully extracted 2 rule candidate\(s\)/)
    ).toBeInTheDocument();
  });

  it("handles candidate approval review transition", async () => {
    const user = userEvent.setup();
    adminService.reviewRuleCandidate.mockResolvedValue({
      data: { ...CANDIDATES[0], status: "APPROVED" },
    });

    renderPage();
    await screen.findByText("annual_income");
    const approveBtn = screen.getByRole("button", { name: "Approve Candidate" });
    await user.click(approveBtn);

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

  it("loads raw content on demand", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("scheme-catalogue");
    await user.click(screen.getByRole("button", { name: "View raw content" }));
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith("/admin/snapshots/snap-1/content")
    );
    expect(await screen.findByText("<html>Snapshot body text</html>")).toBeInTheDocument();
  });

  it("renders an error state for a missing snapshot", async () => {
    api.get.mockRejectedValue(httpError(404, { detail: "Snapshot not found" }));
    renderPage();
    expect(await screen.findByText("Snapshot not found")).toBeInTheDocument();
  });
});
