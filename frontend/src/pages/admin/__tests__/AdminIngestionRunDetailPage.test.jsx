import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import AdminIngestionRunDetailPage from "../AdminIngestionRunDetailPage";
import { api } from "../../../services/api";
import { httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));

const RUN = {
  ingestion_run_id: "run-a-1",
  source_id: "src-1",
  source_name: "Maharashtra Social Justice",
  status: "COMPLETED",
  started_at: "2026-10-01T10:00:00Z",
  completed_at: "2026-10-01T10:01:00Z",
  duration_seconds: 60,
  records_discovered: 3,
  records_created: 2,
  records_failed: 1,
  item_count: 3,
  succeeded_count: 2,
  failed_count: 1,
  skipped_count: 0,
  snapshot_count: 2,
  error_summary: "1 failed, 0 skipped of 3 attempted: HTTP 503",
  documents: [
    {
      source_document_id: "snap-a1",
      document_name: "scheme-catalogue",
      version: 1,
      resource_id: "res-1",
      resource_name: "Scheme catalogue",
      http_status: 200,
      content_type: "text/html",
      content_length: 1024,
      processing_status: "PROCESSED",
      retrieved_at: "2026-10-01T10:00:30Z",
    },
  ],
  contents: [
    {
      content_id: "content-1",
      content_type: "RAW",
      processing_status: "PENDING",
      char_length: 1024,
    },
  ],
};

const ITEMS = [
  {
    item_id: "item-a1",
    resource_id: "res-1",
    resource_name: "Scheme catalogue",
    resource_url: "https://socialjustice.maharashtra.gov.in/schemes",
    status: "SUCCEEDED",
    http_status: 200,
    source_document_id: "snap-a1",
    started_at: "2026-10-01T10:00:00Z",
    completed_at: "2026-10-01T10:00:30Z",
    duration_seconds: 30,
    snapshot: { source_document_id: "snap-a1", document_name: "scheme-catalogue", version: 1 },
  },
  {
    item_id: "item-a2",
    resource_id: "res-2",
    resource_name: "Scholarship PDF",
    resource_url: "https://socialjustice.maharashtra.gov.in/scholarship.pdf",
    status: "FAILED",
    http_status: 503,
    source_document_id: null,
    started_at: "2026-10-01T10:00:30Z",
    completed_at: "2026-10-01T10:00:31Z",
    duration_seconds: 1,
    error_detail: "Source responded with HTTP 503",
    snapshot: null,
  },
];

function envelope(items) {
  return {
    data: { items, total: items.length, page: 1, page_size: 25, total_pages: 1 },
  };
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/admin/ingestion-runs/run-a-1"]}>
      <Routes>
        <Route
          path="/admin/ingestion-runs/:id"
          element={<AdminIngestionRunDetailPage />}
        />
      </Routes>
    </MemoryRouter>
  );
}

function itemParams() {
  const calls = api.get.mock.calls.filter(
    ([url]) => url === "/admin/ingestion-runs/run-a-1/items"
  );
  return calls[calls.length - 1]?.[1]?.params || {};
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) =>
    url === "/admin/ingestion-runs/run-a-1"
      ? Promise.resolve({ data: RUN })
      : Promise.resolve(envelope(ITEMS))
  );
});

describe("AdminIngestionRunDetailPage", () => {
  it("shows run header, counters and run-scoped snapshots", async () => {
    renderPage();
    expect(await screen.findByText(/Ingestion run/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Maharashtra Social Justice" })).toHaveAttribute(
      "href",
      "/admin/sources/src-1"
    );
    expect(screen.getByText("1m 0s")).toBeInTheDocument();
    expect(screen.getAllByText(/HTTP 503/).length).toBeGreaterThan(0);
    // Snapshot produced by this run, with resource attribution.
    expect(await screen.findByRole("link", { name: "scheme-catalogue" })).toHaveAttribute(
      "href",
      "/admin/snapshots/snap-a1"
    );
    expect(screen.getAllByText("Scheme catalogue").length).toBeGreaterThan(0);
  });

  it("lists items with HTTP status, snapshot links and errors", async () => {
    renderPage();
    expect(await screen.findByText("Scholarship PDF")).toBeInTheDocument();
    expect(screen.getAllByText("SUCCEEDED").length).toBeGreaterThan(0);
    expect(screen.getAllByText("FAILED").length).toBeGreaterThan(0);
    expect(screen.getByText("503")).toBeInTheDocument();
    expect(screen.getByText("Source responded with HTTP 503")).toBeInTheDocument();
    const snapshotLinks = screen.getAllByRole("link", { name: /scheme-catalogue/ });
    expect(
      snapshotLinks.some(
        (link) => link.getAttribute("href") === "/admin/snapshots/snap-a1"
      )
    ).toBe(true);
    expect(itemParams()).toMatchObject({
      sort_by: "started_at",
      sort_order: "asc",
      page: 1,
    });
    expect(screen.getByTestId("pagination-summary")).toHaveTextContent(
      "Showing 1–2 of 2"
    );
  });

  it("filters items by status on the server", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Scholarship PDF");
    await user.selectOptions(screen.getByLabelText("Item status"), "FAILED");
    await waitFor(() => expect(itemParams().status).toBe("FAILED"));
    await user.selectOptions(screen.getByLabelText("Item status"), "ALL");
    await waitFor(() => expect(itemParams().status).toBeUndefined());
  });

  it("explains the legacy empty-items case honestly", async () => {
    api.get.mockImplementation((url) =>
      url === "/admin/ingestion-runs/run-a-1"
        ? Promise.resolve({ data: { ...RUN, documents: [], contents: [] } })
        : Promise.resolve(envelope([]))
    );
    renderPage();
    expect(
      await screen.findByText("No per-resource items recorded")
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Runs created before per-resource tracking/)
    ).toBeInTheDocument();
  });

  it("renders an error state for a missing run", async () => {
    api.get.mockRejectedValue(
      httpError(404, { detail: "Ingestion run not found" })
    );
    renderPage();
    expect(await screen.findByText("Ingestion run not found")).toBeInTheDocument();
  });
});
