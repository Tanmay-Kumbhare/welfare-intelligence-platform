import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import AdminResourceDetailPage from "../AdminResourceDetailPage";
import { api } from "../../../services/api";
import { httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));

const RESOURCE = {
  resource_id: "res-1",
  source_id: "src-1",
  source_name: "Maharashtra Social Justice",
  resource_name: "Scheme catalogue",
  resource_url: "https://socialjustice.maharashtra.gov.in/schemes",
  resource_type: "CATALOGUE_PAGE",
  language: "en",
  status: "ACTIVE",
  fetch_method: "HTTP_GET",
  notes: null,
  created_at: "2026-09-01T00:00:00Z",
  updated_at: "2026-09-02T00:00:00Z",
  last_checked_at: "2026-10-01T00:00:00Z",
  snapshot_count: 1,
  run_count: 1,
};

const SNAPSHOT = {
  source_document_id: "snap-1",
  document_name: "scheme-catalogue",
  version: 1,
  resource_id: "res-1",
  resource_name: "Scheme catalogue",
  ingestion_run_id: "run-1",
  http_status: 200,
  processing_status: "PROCESSED",
  retrieved_at: "2026-10-01T00:00:00Z",
};

function envelope(items) {
  return {
    data: { items, total: items.length, page: 1, page_size: 25, total_pages: 1 },
  };
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/admin/resources/res-1"]}>
      <Routes>
        <Route path="/admin/resources/:id" element={<AdminResourceDetailPage />} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) =>
    url === "/admin/resources/res-1"
      ? Promise.resolve({ data: RESOURCE })
      : Promise.resolve(envelope([SNAPSHOT]))
  );
  api.patch.mockResolvedValue({ data: { ...RESOURCE, resource_name: "Renamed" } });
  api.post.mockResolvedValue({ data: { ...RESOURCE, status: "RETIRED" } });
});

describe("AdminResourceDetailPage", () => {
  it("shows metadata, parent source and snapshot history", async () => {
    renderPage();
    expect(await screen.findByText("Scheme catalogue")).toBeInTheDocument();
    const sourceLink = screen.getByRole("link", {
      name: "Maharashtra Social Justice",
    });
    expect(sourceLink).toHaveAttribute("href", "/admin/sources/src-1");
    expect(screen.getByText("https://socialjustice.maharashtra.gov.in/schemes")).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "scheme-catalogue" })).toHaveAttribute(
      "href",
      "/admin/snapshots/snap-1"
    );
    expect(api.get).toHaveBeenCalledWith(
      "/admin/resources/res-1/snapshots",
      expect.anything()
    );
  });

  it("saves edits through PATCH and keeps values on validation failure", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Scheme catalogue");
    await user.click(screen.getByRole("button", { name: "Edit resource" }));
    const nameInput = screen.getByLabelText("Resource name");
    await user.clear(nameInput);
    await user.type(nameInput, "Renamed");

    api.patch.mockRejectedValueOnce(
      httpError(409, {
        detail: "A resource with this URL already exists for this source",
      })
    );
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText(/already exists for this source/)
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Resource name")).toHaveValue("Renamed");

    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(api.patch).toHaveBeenLastCalledWith(
        "/admin/resources/res-1",
        expect.objectContaining({ resource_name: "Renamed" })
      )
    );
  });

  it("retires after confirmation and reports success", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Scheme catalogue");
    await user.click(screen.getByRole("button", { name: "Retire resource" }));
    expect(
      screen.getByText(/skipped by future ingestion runs/)
    ).toBeInTheDocument();
    await user.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Retire resource",
      })
    );
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith("/admin/resources/res-1/retire")
    );
    expect(
      await screen.findByText(/Ingestion will no longer fetch it/)
    ).toBeInTheDocument();
  });

  it("renders an error state when the resource is missing", async () => {
    api.get.mockRejectedValue(httpError(404, { detail: "Resource not found" }));
    renderPage();
    expect(await screen.findByText("Resource not found")).toBeInTheDocument();
  });
});
