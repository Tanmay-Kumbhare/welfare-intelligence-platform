import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import AdminSourcesPage from "../AdminSourcesPage";
import { api } from "../../../services/api";
import { httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));

function source(overrides = {}) {
  return {
    source_id: "00000000-0000-0000-0000-000000000001",
    source_name: "Maharashtra Social Justice",
    source_type: "GOVERNMENT_PORTAL",
    base_url: "https://socialjustice.maharashtra.gov.in",
    authority_name: "Social Justice Department",
    status: "ACTIVE",
    created_at: "2026-09-01T00:00:00Z",
    document_count: 3,
    last_run_status: "COMPLETED",
    last_run_at: "2026-10-01T00:00:00Z",
    ...overrides,
  };
}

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

function lastParams() {
  const call = api.get.mock.calls[api.get.mock.calls.length - 1];
  return call?.[1]?.params || {};
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue(
    envelope([
      source(),
      source({
        source_id: "00000000-0000-0000-0000-000000000002",
        source_name: "Retired Scholarship Portal",
        status: "RETIRED",
        document_count: 0,
        last_run_status: null,
        last_run_at: null,
      }),
    ])
  );
});

describe("AdminSourcesPage", () => {
  it("lists sources with the paged envelope and last-fetch info", async () => {
    render(
      <MemoryRouter>
        <AdminSourcesPage />
      </MemoryRouter>
    );
    await screen.findByText("Maharashtra Social Justice");
    expect(screen.getByText(/Retired Scholarship Portal/)).toBeInTheDocument();
    expect(screen.getByText("COMPLETED")).toBeInTheDocument();
    expect(screen.getByText("never")).toBeInTheDocument();
    expect(screen.getByTestId("pagination-summary")).toHaveTextContent(
      "Showing 1–2 of 2"
    );
    expect(lastParams()).toMatchObject({
      page: 1,
      page_size: 25,
      sort_by: "created_at",
      sort_order: "desc",
    });
  });

  it("searches source name and base URL on the server", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AdminSourcesPage />
      </MemoryRouter>
    );
    await screen.findByText("Maharashtra Social Justice");
    await user.type(screen.getByLabelText(/Search/), "socialjustice");
    await waitFor(() => expect(lastParams().search).toBe("socialjustice"));
  });

  it("filters by status and omits the param for ALL", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AdminSourcesPage />
      </MemoryRouter>
    );
    await screen.findByText("Maharashtra Social Justice");
    await user.selectOptions(screen.getByLabelText(/^Status/), "ACTIVE");
    await waitFor(() => expect(lastParams().status).toBe("ACTIVE"));
    await user.selectOptions(screen.getByLabelText(/^Status/), "ALL");
    await waitFor(() => expect(lastParams().status).toBeUndefined());
  });

  it("sorts by name via the whitelisted header", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AdminSourcesPage />
      </MemoryRouter>
    );
    await screen.findByText("Maharashtra Social Justice");
    await user.click(screen.getByRole("button", { name: /Source/ }));
    await waitFor(() => expect(lastParams().sort_by).toBe("name"));
    expect(lastParams().sort_order).toBe("asc");
  });

  it("surfaces the duplicate-source conflict from the create form verbatim", async () => {
    api.post.mockRejectedValue(
      httpError(409, {
        detail: "A source named 'Maharashtra Social Justice' already exists.",
      })
    );
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AdminSourcesPage />
      </MemoryRouter>
    );
    await screen.findByText("Maharashtra Social Justice");
    await user.click(screen.getByRole("button", { name: /Register source/ }));
    await user.type(screen.getByLabelText("Source name"), "Maharashtra Social Justice");
    await user.type(screen.getByLabelText(/Authority|Department/), "Social Justice Department");
    await user.type(
      screen.getByLabelText(/Base URL/),
      "https://socialjustice.maharashtra.gov.in"
    );
    await user.click(screen.getByRole("button", { name: "Create source" }));
    await waitFor(() =>
      expect(screen.getByText(/already exists/)).toBeInTheDocument()
    );
  });

  it("surfaces URL validation errors from the backend verbatim", async () => {
    api.post.mockRejectedValue(
      httpError(400, { detail: "base_url must be an https URL" })
    );
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AdminSourcesPage />
      </MemoryRouter>
    );
    await screen.findByText("Maharashtra Social Justice");
    await user.click(screen.getByRole("button", { name: /Register source/ }));
    await user.type(screen.getByLabelText("Source name"), "New Source");
    await user.type(screen.getByLabelText(/Authority|Department/), "Social Justice Department");
    await user.type(screen.getByLabelText(/Base URL/), "http://insecure.example");
    await user.click(screen.getByRole("button", { name: "Create source" }));
    await waitFor(() =>
      expect(screen.getByText(/must be an https URL/)).toBeInTheDocument()
    );
  });

  it("renders an empty state and a safe error state", async () => {
    api.get.mockResolvedValue(envelope([]));
    const { unmount } = render(
      <MemoryRouter>
        <AdminSourcesPage />
      </MemoryRouter>
    );
    await waitFor(() =>
      expect(screen.getByText(/No sources registered yet/)).toBeInTheDocument()
    );
    unmount();

    api.get.mockRejectedValue(httpError(500, { detail: "Could not load sources." }));
    render(
      <MemoryRouter>
        <AdminSourcesPage />
      </MemoryRouter>
    );
    await waitFor(() =>
      expect(screen.getByText("Could not load sources.")).toBeInTheDocument()
    );
    expect(screen.getByRole("button", { name: /Try again/ })).toBeInTheDocument();
  });
});
