import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import AdminAuditPage, { getActionVariant, getEntityRoute } from "../AdminAuditPage";
import { api, adminService } from "../../../services/api";
import { httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
  adminService: {
    listAuditLogs: vi.fn(),
    getAuditLog: vi.fn(),
  },
}));

const SAMPLE_AUDIT_LOGS = [
  {
    audit_id: "11111111-2222-3333-4444-555555555555",
    actor_user_id: "user-aaaa-1111",
    actor_email: "superadmin@example.com",
    action: "SCHEME_UPDATED",
    entity_type: "SCHEME",
    entity_id: "22222222-3333-4444-5555-666666666666",
    outcome: "SUCCESS",
    created_at: "2026-10-01T12:00:00Z",
    before_state: { scheme_name: "Old Scholarship", status: "DRAFT" },
    after_state: { scheme_name: "New Scholarship", status: "ACTIVE" },
    context: { update_notes: "Activated for 2026" },
  },
  {
    audit_id: "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    actor_user_id: "user-bbbb-2222",
    actor_email: "operator@example.com",
    action: "ADMIN_ROLE_CHANGE_DENIED",
    entity_type: "USER",
    entity_id: "user-bbbb-2222",
    outcome: "DENIED",
    created_at: "2026-10-02T15:30:00Z",
    before_state: null,
    after_state: null,
    context: { denial_reason: "last_admin_protection" },
  },
];

function envelope(items, total = items.length) {
  return {
    data: { items, total, page: 1, page_size: 25, total_pages: 1 },
  };
}

function lastParams(path) {
  const calls = api.get.mock.calls.filter(([url]) => url === path);
  return calls[calls.length - 1]?.[1]?.params || {};
}

function renderPage() {
  return render(
    <MemoryRouter>
      <AdminAuditPage />
    </MemoryRouter>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue(envelope(SAMPLE_AUDIT_LOGS));
  adminService.getAuditLog.mockImplementation((id) => {
    const item = SAMPLE_AUDIT_LOGS.find((entry) => entry.audit_id === id);
    return Promise.resolve({ data: item || SAMPLE_AUDIT_LOGS[0] });
  });
});

describe("AdminAuditPage", () => {
  it("renders audit list table with rows, badges, and headers", async () => {
    renderPage();

    expect(await screen.findByText("Audit Log Explorer")).toBeInTheDocument();
    expect(await screen.findByText("superadmin@example.com")).toBeInTheDocument();
    expect(screen.getByText("operator@example.com")).toBeInTheDocument();
    expect(screen.getAllByText("SCHEME_UPDATED").length).toBeGreaterThan(0);
    expect(screen.getAllByText("ADMIN_ROLE_CHANGE_DENIED").length).toBeGreaterThan(0);
    expect(screen.getAllByText("SUCCESS").length).toBeGreaterThan(0);
    expect(screen.getAllByText("DENIED").length).toBeGreaterThan(0);

    // Check entity link for scheme
    const entityLink = screen.getByRole("link", { name: "22222222…" });
    expect(entityLink).toHaveAttribute(
      "href",
      "/admin/schemes/22222222-3333-4444-5555-666666666666"
    );
  });

  it("handles server-side search input", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText("superadmin@example.com");
    const searchInput = screen.getByLabelText("Search");
    await user.type(searchInput, "scholarship");

    await waitFor(() => {
      expect(lastParams("/admin/audit-logs").search).toBe("scholarship");
    });
  });

  it("handles server-side filters for action, entity_type, outcome, and date range", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText("superadmin@example.com");

    // Action filter
    await user.selectOptions(screen.getByLabelText("Action"), "SCHEME_UPDATED");
    await waitFor(() => {
      expect(lastParams("/admin/audit-logs").action).toBe("SCHEME_UPDATED");
    });

    // Entity type filter
    await user.selectOptions(screen.getByLabelText("Entity type"), "SCHEME");
    await waitFor(() => {
      expect(lastParams("/admin/audit-logs").entity_type).toBe("SCHEME");
    });

    // Outcome filter
    await user.selectOptions(screen.getByLabelText("Outcome"), "SUCCESS");
    await waitFor(() => {
      expect(lastParams("/admin/audit-logs").outcome).toBe("SUCCESS");
    });

    // From date filter
    const fromInput = screen.getByLabelText("From date");
    await user.type(fromInput, "2026-10-01");
    await waitFor(() => {
      expect(lastParams("/admin/audit-logs").from_date).toBe("2026-10-01");
    });

    // Reset filters button appears and resets
    const resetBtn = screen.getByRole("button", { name: /Reset filters/i });
    expect(resetBtn).toBeInTheDocument();
    await user.click(resetBtn);
    await waitFor(() => {
      const params = lastParams("/admin/audit-logs");
      expect(params.action).toBeUndefined();
      expect(params.entity_type).toBeUndefined();
      expect(params.outcome).toBeUndefined();
    });
  });

  it("shows empty state when no audit records match", async () => {
    api.get.mockResolvedValue(envelope([]));
    renderPage();

    expect(await screen.findByText("No audit records found")).toBeInTheDocument();
  });

  it("shows error state when backend fails", async () => {
    api.get.mockRejectedValue(httpError(500, { detail: "Database connection failed" }));
    renderPage();

    expect(await screen.findByText("Database connection failed")).toBeInTheDocument();
  });

  it("opens audit detail modal with metadata and before/after change display", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText("superadmin@example.com");
    const detailButtons = screen.getAllByRole("button", { name: "Details" });
    await user.click(detailButtons[0]);

    // Modal opens
    expect(await screen.findByText("Audit Event Detail")).toBeInTheDocument();
    expect(screen.getByText(/11111111-2222-3333-4444-555555555555/)).toBeInTheDocument();
    expect(screen.getByText("Before State")).toBeInTheDocument();
    expect(screen.getByText("After State")).toBeInTheDocument();
    expect(screen.getByTestId("json-before state")).toHaveTextContent("Old Scholarship");
    expect(screen.getByTestId("json-after state")).toHaveTextContent("New Scholarship");
    expect(screen.getByTestId("json-context & metadata")).toHaveTextContent("Activated for 2026");

    // Close button dismisses modal
    const closeBtn = screen.getByRole("button", { name: "✕ Close" });
    await user.click(closeBtn);
    await waitFor(() => {
      expect(screen.queryByText("Audit Event Detail")).not.toBeInTheDocument();
    });
  });

  it("displays honest empty state in modal for non-mutation events", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText("operator@example.com");
    const detailButtons = screen.getAllByRole("button", { name: "Details" });
    await user.click(detailButtons[1]);

    expect(await screen.findByText("Audit Event Detail")).toBeInTheDocument();
    expect(
      screen.getByText("No before/after state recorded for this event.")
    ).toBeInTheDocument();
    expect(screen.getByTestId("json-context & metadata")).toHaveTextContent(
      "last_admin_protection"
    );
  });
});

describe("Audit helper utilities", () => {
  it("resolves target entity routes correctly", () => {
    expect(getEntityRoute("SCHEME", "abc-123")).toBe("/admin/schemes/abc-123");
    expect(getEntityRoute("SOURCE", "abc-123")).toBe("/admin/sources/abc-123");
    expect(getEntityRoute("RESOURCE", "abc-123")).toBe("/admin/resources/abc-123");
    expect(getEntityRoute("INGESTION_RUN", "abc-123")).toBe("/admin/ingestion-runs/abc-123");
    expect(getEntityRoute("SNAPSHOT", "abc-123")).toBe("/admin/snapshots/abc-123");
    expect(getEntityRoute("USER", "abc-123")).toBe("/admin/users");
    expect(getEntityRoute("UNKNOWN", "abc-123")).toBeNull();
    expect(getEntityRoute("SCHEME", null)).toBeNull();
  });

  it("maps action and outcome to correct visual badge variants", () => {
    expect(getActionVariant("SCHEME_CREATED", "SUCCESS")).toBe("ok");
    expect(getActionVariant("SCHEME_DELETED", "SUCCESS")).toBe("excl");
    expect(getActionVariant("SCHEME_UPDATED", "SUCCESS")).toBe("neutral");
    expect(getActionVariant("SCHEME_UPDATED", "DENIED")).toBe("excl");
    expect(getActionVariant("SCHEME_UPDATED", "FAILED")).toBe("excl");
  });
});
