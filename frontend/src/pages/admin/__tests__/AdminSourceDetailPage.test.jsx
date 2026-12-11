import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import AdminSourceDetailPage from "../AdminSourceDetailPage";
import { api } from "../../../services/api";
import { httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));

const SOURCE = {
  source_id: "src-1",
  source_name: "Maharashtra Social Justice",
  source_type: "GOVERNMENT_PORTAL",
  base_url: "https://socialjustice.maharashtra.gov.in",
  authority_name: "Social Justice Department",
  status: "ACTIVE",
  created_at: "2026-09-01T00:00:00Z",
  updated_at: "2026-09-02T00:00:00Z",
  resource_count: 2,
  document_count: 5,
  run_count: 3,
  last_run_status: "COMPLETED",
  last_run_at: "2026-10-01T00:00:00Z",
  last_success_at: "2026-10-01T00:00:00Z",
  last_failed_at: null,
};

const SNAPSHOT = {
  source_document_id: "snap-1",
  source_id: "src-1",
  document_name: "scheme-catalogue",
  version: 2,
  resource_id: "res-1",
  resource_name: "Scheme catalogue",
  ingestion_run_id: "run-1",
  http_status: 200,
  processing_status: "PROCESSED",
  retrieved_at: "2026-10-01T00:00:00Z",
};

function envelope(items, overrides = {}) {
  return {
    data: {
      items,
      total: items.length,
      page: 1,
      page_size: 25,
      total_pages: 1,
      ...overrides,
    },
  };
}

function renderPage(id = "src-1") {
  return render(
    <MemoryRouter initialEntries={[`/admin/sources/${id}`]}>
      <Routes>
        <Route path="/admin/sources/:id" element={<AdminSourceDetailPage />} />
        <Route path="/admin/jobs/:jobId" element={<p>Queued job details</p>} />
        <Route path="/admin/discovery" element={<p>Discovery results</p>} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => {
    if (url === "/admin/sources/src-1") return Promise.resolve({ data: SOURCE });
    if (url === "/admin/resources") return Promise.resolve(envelope([]));
    if (url === "/admin/sources/src-1/snapshots") {
      return Promise.resolve(envelope([SNAPSHOT]));
    }
    return Promise.resolve(envelope([]));
  });
  api.post.mockResolvedValue({
    data: {
      job_id: "job-9",
      status: "QUEUED",
    },
  });
});

describe("AdminSourceDetailPage", () => {
  it("renders source metadata and registry counts", async () => {
    renderPage();
    expect(await screen.findByText("Maharashtra Social Justice")).toBeInTheDocument();
    expect(screen.getByText("Social Justice Department")).toBeInTheDocument();
    expect(screen.getByText("https://socialjustice.maharashtra.gov.in")).toBeInTheDocument();
    expect(screen.getByText("5")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    // Resource tab is the default and fetches the source-scoped list.
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith(
        "/admin/resources",
        expect.objectContaining({
          params: expect.objectContaining({ source_id: "src-1" }),
        })
      )
    );
  });

  it("queues a background source fetch and opens its job details", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Maharashtra Social Justice");
    await user.click(screen.getByRole("button", { name: "Fetch now" }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith("/admin/sources/src-1/fetch-jobs")
    );
    expect(await screen.findByText("Queued job details")).toBeInTheDocument();
  });

  it("uploads an official PDF with the scheme name to the discovery review queue", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Maharashtra Social Justice");
    await user.type(await screen.findByLabelText(/Scheme name/), "Scholarship Scheme");
    const file = new File(["%PDF-1.4 test"], "scheme-gr.pdf", { type: "application/pdf" });
    await user.upload(screen.getByLabelText("Official PDF"), file);
    await user.click(screen.getByRole("button", { name: "Upload and add to review" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(
      "/admin/sources/src-1/upload-pdf",
      expect.any(FormData)
    ));
    expect(await screen.findByText("Discovery results")).toBeInTheDocument();
  });

  it("shows a useful error when queue submission fails", async () => {
    const user = userEvent.setup();
    api.post.mockRejectedValue(httpError(503, { detail: "Queue unavailable" }));
    renderPage();
    await screen.findByText("Maharashtra Social Justice");
    await user.click(screen.getByRole("button", { name: "Fetch now" }));
    await waitFor(() =>
      expect(screen.getByText(/Queue unavailable/)).toBeInTheDocument()
    );
  });

  it("lists run-scoped snapshots with their producing run", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Maharashtra Social Justice");
    await user.click(screen.getByRole("tab", { name: "Snapshots" }));
    const catalogueLinks = await screen.findAllByRole("link", { name: "Scheme catalogue" });
    expect(catalogueLinks.length).toBeGreaterThan(0);
    expect(screen.getByText(/v2/)).toBeInTheDocument();
    const snapshotLink = catalogueLinks[0];
    expect(snapshotLink).toHaveAttribute("href", "/admin/snapshots/snap-1");
    const runLink = screen.getByRole("link", { name: /run-1/ });
    expect(runLink).toHaveAttribute("href", "/admin/ingestion-runs/run-1");
    expect(api.get).toHaveBeenCalledWith(
      "/admin/sources/src-1/snapshots",
      expect.anything()
    );
  });

  it("renders an error state when the source cannot be loaded", async () => {
    api.get.mockRejectedValue(httpError(404, { detail: "Source not found" }));
    renderPage();
    expect(await screen.findByText("Source not found")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Try again/ })).toBeInTheDocument();
  });
});
