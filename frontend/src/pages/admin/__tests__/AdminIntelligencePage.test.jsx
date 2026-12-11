import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api } from "../../../services/api";
import AdminIntelligencePage from "../AdminIntelligencePage";

vi.mock("../../../services/api", () => ({ api: { get: vi.fn(), patch: vi.fn(), post: vi.fn() } }));

const run = {
  run_id: "run-1", job_id: "job-1", status: "REVIEW_REQUIRED", created_at: "2026-12-11T10:00:00Z",
  progress: { stage: "review_required" },
  result: { source_documents: [{ source_document_id: "snapshot-1", url: "https://gov.example/gr.pdf", content_hash: "sha256" }], metadata_candidate_ids: ["metadata-1"], eligibility_candidate_ids: [], completeness_percent: 50, missing_fields: ["objectives"], conflicts: [], provider: ["gemini"], extraction_methods: ["LLM"], llm_status: "LLM extraction recorded" },
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => url === "/admin/scheme-intelligence/runs"
    ? Promise.resolve({ data: { items: [run] } })
    : url === "/admin/rule-candidates"
      ? Promise.resolve({ data: { items: [] } })
      : Promise.resolve({ data: { candidate_id: "metadata-1", status: "EXTRACTED", extraction_method: "LLM", model_provider: "gemini", scheme_name: "Student Support", department_name: "Education", description: "Official description", objectives: "Objective", plain_language_explanation: "Simple explanation", benefit_description: "Fee support", application_procedure: "Apply online", application_url: "https://gov.example/app", field_evidence_json: { scheme_name: { evidence_text: "Student Support Scheme", source_page: 2 } }, documents: [] } }));
  api.patch.mockResolvedValue({ data: {} });
  api.post.mockResolvedValue({ data: {} });
});

describe("AdminIntelligencePage", () => {
  it("shows direct snapshot rule candidates when there is no full intelligence run", async () => {
    api.get.mockImplementation((url) => url === "/admin/scheme-intelligence/runs"
      ? Promise.resolve({ data: { items: [] } })
      : url === "/admin/rule-candidates"
        ? Promise.resolve({ data: { items: [{ candidate_id: "rule-1", source_document_id: "snapshot-1", scheme_name: null, document_name: "NMMS", parameter_name: "AGE", operator: "LTE", required_value: "18", status: "APPROVED", source_text: "Applicants must be below 18." }] } })
        : Promise.resolve({ data: {} }));
    render(<MemoryRouter><AdminIntelligencePage /></MemoryRouter>);
    expect(await screen.findByText("Rules extracted directly from snapshots")).toBeInTheDocument();
    expect(screen.getByText("Applicants must be below 18.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open snapshot →" })).toHaveAttribute("href", "/admin/snapshots/snapshot-1");
  });

  it("shows run completeness, source snapshot, extracted metadata and field evidence", async () => {
    render(<MemoryRouter initialEntries={["/admin/intelligence?run=run-1"]}><AdminIntelligencePage /></MemoryRouter>);
    expect(await screen.findByText("Scheme intelligence review")).toBeInTheDocument();
    expect(screen.getByText("50%")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open immutable snapshot →" })).toHaveAttribute("href", "/admin/snapshots/snapshot-1");
    expect(screen.getByDisplayValue("Simple explanation")).toBeInTheDocument();
    expect(screen.getByText(/Student Support Scheme/)).toBeInTheDocument();
  });

  it("saves administrator corrections to the existing metadata candidate", async () => {
    render(<MemoryRouter initialEntries={["/admin/intelligence?run=run-1"]}><AdminIntelligencePage /></MemoryRouter>);
    fireEvent.change(await screen.findByDisplayValue("Official description"), { target: { value: "Corrected description" } });
    fireEvent.click(screen.getByRole("button", { name: "Save corrections" }));
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith("/admin/metadata-candidates/metadata-1", expect.objectContaining({ description: "Corrected description" })));
  });
});
