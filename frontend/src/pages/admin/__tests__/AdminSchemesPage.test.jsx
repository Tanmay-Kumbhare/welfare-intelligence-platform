import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import AdminSchemesPage from "../AdminSchemesPage";
import { adminService, api } from "../../../services/api";
import { schemeListItem, httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
  adminService: {
    stats: vi.fn(),
    listSchemes: vi.fn(),
    schemeDetail: vi.fn(),
    createScheme: vi.fn(),
    updateScheme: vi.fn(),
    archiveScheme: vi.fn(),
    restoreScheme: vi.fn(),
    deleteScheme: vi.fn(),
    verifyScheme: vi.fn(),
    listRuleGroups: vi.fn(),
    createRuleGroup: vi.fn(),
    updateRuleGroup: vi.fn(),
    deleteRuleGroup: vi.fn(),
    setGroupCombiningOperator: vi.fn(),
    createRule: vi.fn(),
    updateRule: vi.fn(),
    deleteRule: vi.fn(),
    listDocuments: vi.fn(),
    createDocument: vi.fn(),
    updateDocument: vi.fn(),
    deleteDocument: vi.fn(),
    listSchemeSourceDocuments: vi.fn(),
    linkSchemeSourceDocument: vi.fn(),
    unlinkSchemeSourceDocument: vi.fn(),
    rulesWithProvenance: vi.fn(),
    latestDocumentSentences: vi.fn(),
    documentSentences: vi.fn(),
    linkRuleProvenance: vi.fn(),
    verifyRuleProvenance: vi.fn(),
  },
}));

const SCHEMES = [
  schemeListItem({
    scheme_id: "scheme-alpha",
    scheme_name: "Alpha Scheme",
    status: "ACTIVE",
    rule_count: 3,
    document_count: 2,
    last_verified_at: "2026-09-01T00:00:00Z",
  }),
  schemeListItem({
    scheme_id: "scheme-beta",
    scheme_name: "Beta Scheme",
    status: "INACTIVE",
    rule_count: 0,
    document_count: 0,
    last_verified_at: null,
  }),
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

function renderPage() {
  return render(
    <MemoryRouter>
      <AdminSchemesPage />
    </MemoryRouter>
  );
}

function lastParams() {
  const call = api.get.mock.calls[api.get.mock.calls.length - 1];
  return call?.[1]?.params || {};
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue(envelope(SCHEMES));
});

describe("AdminSchemesPage — list rendering", () => {
  it("renders the paged table with the useful columns", async () => {
    renderPage();
    await screen.findByText("Alpha Scheme");
    expect(screen.getByText("Beta Scheme")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Scheme/ })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Department/ })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Rules/ })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Docs/ })).toBeInTheDocument();
    expect(screen.getByText("unverified")).toBeInTheDocument();
    expect(screen.getByTestId("pagination-summary")).toHaveTextContent(
      "Showing 1–2 of 2"
    );
  });

  it("sends search to the server after debounce and starts at page 1", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.type(screen.getByLabelText(/Search/), "alpha");
    await waitFor(() => expect(lastParams().search).toBe("alpha"));
    expect(lastParams().page).toBe(1);
  });

  it("sends the status and verification filters as backend params", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.selectOptions(screen.getByLabelText(/^Status/), "INACTIVE");
    await waitFor(() => expect(lastParams().status).toBe("INACTIVE"));
    await user.selectOptions(screen.getByLabelText(/Verification/), "false");
    await waitFor(() => expect(lastParams().verified).toBe("false"));
    // ALL means "no filter", never an invented backend value.
    expect(lastParams().status).toBe("INACTIVE");
  });

  it("toggles sort order through the whitelisted sort key", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Alpha Scheme");
    const header = screen.getByRole("button", { name: /Scheme/ });
    expect(lastParams().sort_by).toBe("name");
    expect(lastParams().sort_order).toBe("asc");
    await user.click(header);
    await waitFor(() => expect(lastParams().sort_order).toBe("desc"));
    expect(lastParams().sort_by).toBe("name");
  });

  it("pages through results server-side", async () => {
    api.get.mockResolvedValue(
      envelope(SCHEMES, { total: 40, page: 1, page_size: 2, total_pages: 20 })
    );
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(lastParams().page).toBe(2));
    await user.click(screen.getByRole("button", { name: "Last" }));
    await waitFor(() => expect(lastParams().page).toBe(20));
    await user.click(screen.getByRole("button", { name: "First" }));
    await waitFor(() => expect(lastParams().page).toBe(1));
  });

  it("changes the page size and returns to page 1", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.selectOptions(screen.getByLabelText(/Rows per page/), "50");
    await waitFor(() => expect(lastParams().page_size).toBe(50));
    expect(lastParams().page).toBe(1);
  });

  it("renders an empty state when the catalogue is empty", async () => {
    api.get.mockResolvedValue(envelope([]));
    renderPage();
    await waitFor(() =>
      expect(screen.getByText("No schemes yet")).toBeInTheDocument()
    );
  });

  it("renders the backend error message with retry instead of a blank screen", async () => {
    api.get.mockRejectedValue(httpError(500, { detail: "db down" }));
    renderPage();
    await waitFor(() => expect(screen.getByText("db down")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: /Try again/ })).toBeInTheDocument();
  });
});

describe("AdminSchemesPage — creation", () => {
  it("requires a scheme name before enabling submit", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.click(screen.getByText("+ Create scheme"));
    expect(screen.getByText("Create scheme").closest("button")).toBeDisabled();
  });

  it("rejects an end date before the start date inline", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.click(screen.getByText("+ Create scheme"));
    await user.type(
      screen.getByLabelText(/^Scheme name/, { selector: "input" }),
      "New Scheme"
    );
    await user.type(screen.getByLabelText(/Start date/), "2026-05-01");
    await user.type(screen.getByLabelText(/End date/), "2026-01-01");
    expect(
      screen.getByText(/End date must not be before the start date/i)
    ).toBeInTheDocument();
    expect(screen.getByText("Create scheme").closest("button")).toBeDisabled();
  });

  it("creates a scheme, shows the success notice and reloads", async () => {
    const user = userEvent.setup();
    adminService.createScheme.mockResolvedValue({
      data: schemeListItem({ scheme_id: "scheme-new", scheme_name: "New Scheme" }),
    });
    api.get
      .mockResolvedValueOnce(envelope(SCHEMES))
      .mockResolvedValue(
        envelope([
          ...SCHEMES,
          schemeListItem({ scheme_id: "scheme-new", scheme_name: "New Scheme" }),
        ])
      );
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.click(screen.getByText("+ Create scheme"));
    await user.type(
      screen.getByLabelText(/^Scheme name/, { selector: "input" }),
      "New Scheme"
    );
    const createButtons = screen.getAllByText("Create scheme");
    await user.click(createButtons[createButtons.length - 1]);
    await waitFor(() =>
      expect(
        screen.getByText(/New Scheme” created — open it to add rules/i)
      ).toBeInTheDocument()
    );
    expect(adminService.createScheme).toHaveBeenCalledWith(
      expect.objectContaining({ scheme_name: "New Scheme" })
    );
    await waitFor(() => expect(screen.getByText("New Scheme")).toBeInTheDocument());
  });

  it("surfaces server-side validation errors verbatim", async () => {
    const user = userEvent.setup();
    adminService.createScheme.mockRejectedValue(
      httpError(400, { detail: "scheme_name must not be empty" })
    );
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.click(screen.getByText("+ Create scheme"));
    await user.type(
      screen.getByLabelText(/^Scheme name/, { selector: "input" }),
      "X"
    );
    const createButtons = screen.getAllByText("Create scheme");
    await user.click(createButtons[createButtons.length - 1]);
    await waitFor(() =>
      expect(screen.getByText("scheme_name must not be empty")).toBeInTheDocument()
    );
  });
});

describe("AdminSchemesPage — archive / restore", () => {
  it("archives an active scheme after explicit confirmation", async () => {
    const user = userEvent.setup();
    adminService.archiveScheme.mockResolvedValue({ data: {} });
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.click(screen.getAllByText("Archive")[0]);
    expect(
      screen.getByText(/becomes INACTIVE and disappears from all citizen-facing/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/Reversible/i)).toBeInTheDocument();
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Archive" }));
    await waitFor(() =>
      expect(adminService.archiveScheme).toHaveBeenCalledWith(SCHEMES[0].scheme_id)
    );
  });

  it("restores an inactive scheme after explicit confirmation", async () => {
    const user = userEvent.setup();
    adminService.restoreScheme.mockResolvedValue({ data: {} });
    renderPage();
    await screen.findByText("Beta Scheme");
    await user.click(screen.getByRole("button", { name: "Restore" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Restore" }));
    await waitFor(() =>
      expect(adminService.restoreScheme).toHaveBeenCalledWith(SCHEMES[1].scheme_id)
    );
  });

  it("cancels the confirmation without touching the backend", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.click(screen.getAllByText("Archive")[0]);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(adminService.archiveScheme).not.toHaveBeenCalled();
  });

  it("shows the API error when archive fails", async () => {
    const user = userEvent.setup();
    adminService.archiveScheme.mockRejectedValue(
      httpError(409, {
        detail: "Scheme is referenced by assessment history; archive it instead",
      })
    );
    renderPage();
    await screen.findByText("Alpha Scheme");
    await user.click(screen.getAllByText("Archive")[0]);
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Archive" }));
    await waitFor(() =>
      expect(
        screen.getAllByText(/referenced by assessment history/i).length
      ).toBeGreaterThan(0)
    );
  });
});
