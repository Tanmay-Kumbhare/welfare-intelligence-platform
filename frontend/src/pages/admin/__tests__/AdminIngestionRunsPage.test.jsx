import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import AdminIngestionRunsPage from "../AdminIngestionRunsPage";
import { api } from "../../../services/api";
import { httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));

const RUNS = [
  {
    ingestion_run_id: "run-aaaaaaaa-1",
    source_id: "src-1",
    source_name: "Maharashtra Social Justice",
    status: "COMPLETED",
    started_at: "2026-10-01T10:00:00Z",
    completed_at: "2026-10-01T10:01:00Z",
    duration_seconds: 60,
    item_count: 3,
    succeeded_count: 2,
    failed_count: 1,
    skipped_count: 0,
    snapshot_count: 2,
  },
  {
    ingestion_run_id: "run-bbbbbbbb-2",
    source_id: "src-2",
    source_name: "Maharashtra Education",
    status: "FAILED",
    started_at: "2026-09-30T10:00:00Z",
    completed_at: "2026-09-30T10:00:05Z",
    duration_seconds: 5,
    item_count: 1,
    succeeded_count: 0,
    failed_count: 1,
    skipped_count: 0,
    snapshot_count: 0,
  },
];

function envelope(items) {
  return {
    data: { items, total: items.length, page: 1, page_size: 25, total_pages: 1 },
  };
}

function lastParams(path) {
  const calls = api.get.mock.calls.filter(([url]) => url === path);
  return calls[calls.length - 1]?.[1]?.params || {};
}

function renderPage() {
  return render(
    <MemoryRouter>
      <AdminIngestionRunsPage />
    </MemoryRouter>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) =>
    url === "/admin/sources"
      ? Promise.resolve(
          envelope([
            { source_id: "src-1", source_name: "Maharashtra Social Justice" },
            { source_id: "src-2", source_name: "Maharashtra Education" },
          ])
        )
      : Promise.resolve(envelope(RUNS))
  );
});

describe("AdminIngestionRunsPage", () => {
  it("lists runs with duration and success/failure counters", async () => {
    renderPage();
    expect(
      await screen.findByRole("link", { name: "Maharashtra Social Justice" })
    ).toBeInTheDocument();
    expect(screen.getAllByText("COMPLETED").length).toBeGreaterThan(0);
    expect(screen.getAllByText("FAILED").length).toBeGreaterThan(0);
    expect(screen.getByText("1m 0s")).toBeInTheDocument();
    expect(screen.getByText("2 / 1 / 0")).toBeInTheDocument();
    expect(screen.getByTestId("runs-total")).toHaveTextContent("2 runs");
    expect(lastParams("/admin/ingestion-runs")).toMatchObject({
      sort_by: "started_at",
      sort_order: "desc",
    });
  });

  it("filters by source and status and searches source names", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole("link", { name: "Maharashtra Social Justice" });
    await user.selectOptions(screen.getByLabelText("Source"), "src-1");
    await waitFor(() =>
      expect(lastParams("/admin/ingestion-runs").source_id).toBe("src-1")
    );
    await user.selectOptions(screen.getByLabelText("Status"), "FAILED");
    await waitFor(() =>
      expect(lastParams("/admin/ingestion-runs").status).toBe("FAILED")
    );
    await user.type(screen.getByLabelText("Search source"), "education");
    await waitFor(() =>
      expect(lastParams("/admin/ingestion-runs").search).toBe("education")
    );
  });

  it("links a run to its detail page", async () => {
    renderPage();
    await screen.findByRole("link", { name: "Maharashtra Social Justice" });
    const detailLinks = screen.getAllByRole("link", { name: "Detail" });
    expect(detailLinks[0]).toHaveAttribute(
      "href",
      "/admin/ingestion-runs/run-aaaaaaaa-1"
    );
  });

  it("shows empty and error states", async () => {
    api.get.mockImplementation((url) =>
      url === "/admin/sources"
        ? Promise.resolve(envelope([]))
        : Promise.resolve(envelope([]))
    );
    const { unmount } = renderPage();
    expect(await screen.findByText("No ingestion runs yet")).toBeInTheDocument();
    unmount();

    api.get.mockRejectedValue(httpError(500, { detail: "runs unavailable" }));
    renderPage();
    expect(await screen.findByText("runs unavailable")).toBeInTheDocument();
  });
});
