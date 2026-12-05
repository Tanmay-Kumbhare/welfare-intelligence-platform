import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import AdminResourcesPage from "../AdminResourcesPage";
import { api } from "../../../services/api";
import { httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));

const SOURCES = [
  {
    source_id: "src-1",
    source_name: "Maharashtra Social Justice",
    status: "ACTIVE",
  },
  { source_id: "src-2", source_name: "Maharashtra Education", status: "ACTIVE" },
];

const RESOURCES = [
  {
    resource_id: "res-1",
    source_id: "src-1",
    source_name: "Maharashtra Social Justice",
    resource_name: "Scheme catalogue",
    resource_url: "https://socialjustice.maharashtra.gov.in/schemes",
    resource_type: "CATALOGUE_PAGE",
    status: "ACTIVE",
    last_checked_at: "2026-10-01T00:00:00Z",
    created_at: "2026-09-01T00:00:00Z",
  },
  {
    resource_id: "res-2",
    source_id: "src-2",
    source_name: "Maharashtra Education",
    resource_name: "Scholarship PDF",
    resource_url: "https://education.maharashtra.gov.in/scholarship.pdf",
    resource_type: "PDF",
    status: "RETIRED",
    last_checked_at: null,
    created_at: "2026-09-02T00:00:00Z",
  },
];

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

function lastParams(path) {
  const calls = api.get.mock.calls.filter(([url]) => url === path);
  return calls[calls.length - 1]?.[1]?.params || {};
}

function renderPage() {
  return render(
    <MemoryRouter>
      <AdminResourcesPage />
    </MemoryRouter>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) =>
    url === "/admin/sources"
      ? Promise.resolve(envelope(SOURCES))
      : Promise.resolve(envelope(RESOURCES))
  );
  api.post.mockResolvedValue({ data: {} });
});

describe("AdminResourcesPage", () => {
  it("lists resources with source names and paged metadata", async () => {
    renderPage();
    expect(await screen.findByText("Scheme catalogue")).toBeInTheDocument();
    expect(screen.getByText("Scholarship PDF")).toBeInTheDocument();
    expect(screen.getAllByText("Maharashtra Social Justice").length).toBeGreaterThan(0);
    expect(screen.getByTestId("pagination-summary")).toHaveTextContent(
      "Showing 1–2 of 2"
    );
    expect(lastParams("/admin/resources")).toMatchObject({
      page: 1,
      page_size: 25,
      sort_by: "created_at",
      sort_order: "desc",
    });
  });

  it("searches and filters on the server, omitting ALL", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Scheme catalogue");
    await user.type(screen.getByLabelText(/Search/), "catalogue");
    await waitFor(() =>
      expect(lastParams("/admin/resources").search).toBe("catalogue")
    );
    await user.selectOptions(screen.getByLabelText("Source"), "src-2");
    await waitFor(() =>
      expect(lastParams("/admin/resources").source_id).toBe("src-2")
    );
    await user.selectOptions(screen.getByLabelText("Status"), "RETIRED");
    await waitFor(() =>
      expect(lastParams("/admin/resources").status).toBe("RETIRED")
    );
    await user.selectOptions(screen.getByLabelText("Status"), "ALL");
    await waitFor(() =>
      expect(lastParams("/admin/resources").status).toBeUndefined()
    );
  });

  it("creates a resource and surfaces a duplicate conflict verbatim", async () => {
    const user = userEvent.setup();
    api.post.mockRejectedValueOnce(
      httpError(409, {
        detail: "A resource with this URL already exists for this source",
      })
    );
    renderPage();
    await screen.findByText("Scheme catalogue");
    await user.click(screen.getByRole("button", { name: /Register resource/ }));
    await user.type(screen.getByLabelText("Resource name"), "Duplicate page");
    await user.type(
      screen.getByLabelText(/Resource URL/),
      "https://socialjustice.maharashtra.gov.in/schemes"
    );
    await user.click(screen.getByRole("button", { name: "Create resource" }));
    await waitFor(() =>
      expect(
        screen.getByText(/already exists for this source/)
      ).toBeInTheDocument()
    );
    expect(api.post).toHaveBeenCalledWith(
      "/admin/resources",
      expect.objectContaining({
        source_id: "src-1",
        resource_name: "Duplicate page",
      })
    );
    // Draft is preserved after a validation failure.
    expect(screen.getByLabelText("Resource name")).toHaveValue("Duplicate page");
  });

  it("retires a resource only after explicit confirmation", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Scheme catalogue");
    await user.click(screen.getAllByRole("button", { name: "Retire" })[0]);
    expect(
      screen.getByText(/Ingestion stops fetching it, but it remains visible/)
    ).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Retire resource" }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith("/admin/resources/res-1/retire")
    );
  });

  it("cancels retirement without calling the backend", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Scheme catalogue");
    await user.click(screen.getAllByRole("button", { name: "Retire" })[0]);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(api.post).not.toHaveBeenCalled();
  });

  it("shows empty and error states", async () => {
    api.get.mockImplementation((url) =>
      url === "/admin/sources"
        ? Promise.resolve(envelope(SOURCES))
        : Promise.resolve(envelope([]))
    );
    const { unmount } = renderPage();
    expect(await screen.findByText("No resources yet")).toBeInTheDocument();
    unmount();

    api.get.mockRejectedValue(httpError(500, { detail: "db down" }));
    renderPage();
    expect(await screen.findByText("db down")).toBeInTheDocument();
  });
});
