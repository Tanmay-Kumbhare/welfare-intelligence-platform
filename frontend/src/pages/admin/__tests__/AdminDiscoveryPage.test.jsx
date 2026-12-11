import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api } from "../../../services/api";
import AdminDiscoveryPage from "../AdminDiscoveryPage";

vi.mock("../../../services/api", () => ({ api: { get: vi.fn(), patch: vi.fn(), post: vi.fn() } }));

const candidate = {
  candidate_id: "candidate-1",
  discovery_job_id: "job-1",
  scheme_name: "Kisan Support Yojana",
  department_name: "Agriculture Department",
  source_name: "Official Portal",
  scheme_url: "https://example.gov.in/scheme",
  source_url: "https://example.gov.in",
  discovery_timestamp: "2026-12-11T10:00:00Z",
  processing_status: "READY_FOR_EXTRACTION",
  review_status: "DISCOVERED",
  match_status: "POTENTIAL_DUPLICATE",
  matched_scheme_id: null,
  documents: [{ discovery_document_id: "doc-1", document_url: "https://example.gov.in/gr.pdf", document_title: "Official GR", document_type: "RESOLUTION", status: "DOWNLOADED", source_document_id: "snapshot-1" }],
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: { items: [candidate], total: 1, page: 1, page_size: 100, total_pages: 1 } });
  api.patch.mockResolvedValue({ data: { candidate_id: candidate.candidate_id, review_status: "SELECTED" } });
  api.post.mockResolvedValue({ data: { run_id: "run-1", job: { job_id: "job-extract-1" } } });
});

describe("AdminDiscoveryPage", () => {
  it("shows scheme, source, document snapshot and potential duplicate information", async () => {
    render(<MemoryRouter><AdminDiscoveryPage /></MemoryRouter>);
    expect(await screen.findByText("Kisan Support Yojana")).toBeInTheDocument();
    expect(screen.getByText(/POTENTIAL DUPLICATE/)).toBeInTheDocument();
    expect(screen.getByText("1/1")).toBeInTheDocument();
    expect(screen.getByText(/not visible to citizens until the administrator completes review and publication/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Snapshot" })).toHaveAttribute("href", "/admin/snapshots/snapshot-1");
    expect(screen.getByRole("link", { name: /Open scheme page/ })).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("records an administrator keep decision", async () => {
    render(<MemoryRouter><AdminDiscoveryPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Keep for review" }));
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith("/admin/discovery-candidates/candidate-1", { review_status: "SELECTED" }));
  });

  it("queues extraction only for a downloaded snapshot and opens its review run", async () => {
    render(<MemoryRouter><AdminDiscoveryPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Extract scheme intelligence" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/admin/discovery-candidates/candidate-1/extract-intelligence", {}));
    expect(await screen.findByRole("link", { name: "open review run" })).toHaveAttribute("href", "/admin/intelligence?run=run-1");
  });
});
