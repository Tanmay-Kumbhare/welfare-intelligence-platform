import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import AdminUsersPage from "../AdminUsersPage";
import { api } from "../../../services/api";
import { getUser } from "../../../services/auth";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), patch: vi.fn(), post: vi.fn() },
}));

vi.mock("../../../services/auth", () => ({
  getUser: vi.fn(),
}));

const SELF = {
  user_id: "u-self",
  email: "self.admin@example.com",
  roles: ["ADMIN"],
  created_at: "2026-01-01T00:00:00Z",
  citizen_id: null,
};

const OTHER_ADMIN = {
  user_id: "u-other-admin",
  email: "other.admin@example.com",
  roles: ["ADMIN"],
  created_at: "2026-01-02T00:00:00Z",
  citizen_id: null,
};

const CITIZEN = {
  user_id: "u-citizen",
  email: "citizen@example.com",
  roles: [],
  created_at: "2026-01-03T00:00:00Z",
  citizen_id: null,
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

function lastParams() {
  const call = api.get.mock.calls[api.get.mock.calls.length - 1];
  return call?.[1]?.params || {};
}

beforeEach(() => {
  vi.clearAllMocks();
  getUser.mockReturnValue({ user_id: SELF.user_id, email: SELF.email, roles: ["ADMIN"] });
  api.get.mockResolvedValue(envelope([SELF, OTHER_ADMIN, CITIZEN]));
  api.patch.mockResolvedValue({ data: {} });
  api.post.mockResolvedValue({ data: { status: "APPROVED" } });
});

async function renderPage() {
  render(<AdminUsersPage />);
  await screen.findByText(OTHER_ADMIN.email);
}

function rowFor(email) {
  return screen.getByText(email).closest("tr");
}

describe("users list — server-side paging, search, filter, sort", () => {
  it("requests page 1 with the default created_at desc sort", async () => {
    await renderPage();
    expect(api.get).toHaveBeenCalledWith("/admin/users", {
      params: expect.objectContaining({
        page: 1,
        page_size: 25,
        sort_by: "created_at",
        sort_order: "desc",
      }),
    });
    expect(screen.getByTestId("pagination-summary")).toHaveTextContent(
      "Showing 1–3 of 3"
    );
  });

  it("debounces search into a server request and resets to page 1", async () => {
    const user = userEvent.setup();
    await renderPage();
    await user.type(screen.getByLabelText(/Search by email/), "  citizen  ");
    await waitFor(() => expect(lastParams().search).toBe("citizen"));
    expect(lastParams().page).toBe(1);
  });

  it("sends the role filter and omits it for ALL", async () => {
    const user = userEvent.setup();
    await renderPage();
    await user.selectOptions(screen.getByLabelText(/^Role/), "ADMIN");
    await waitFor(() => expect(lastParams().role).toBe("ADMIN"));

    await user.selectOptions(screen.getByLabelText(/^Role/), "ALL");
    await waitFor(() => expect(lastParams().role).toBeUndefined());
  });

  it("toggles the email sort through the whitelisted header", async () => {
    const user = userEvent.setup();
    await renderPage();
    await user.click(screen.getByRole("button", { name: /Email/ }));
    await waitFor(() => expect(lastParams().sort_by).toBe("email"));
    expect(lastParams().sort_order).toBe("asc");
    await user.click(screen.getByRole("button", { name: /Email/ }));
    await waitFor(() => expect(lastParams().sort_order).toBe("desc"));
  });

  it("shows the empty state for a filtered search instead of a blank table", async () => {
    api.get.mockResolvedValue(envelope([]));
    render(<AdminUsersPage />);
    await waitFor(() =>
      expect(screen.getByText("No users yet")).toBeInTheDocument()
    );
  });
});

describe("admin role management safeguards", () => {
  it("lists and approves pending administrator access requests", async () => {
    const user = userEvent.setup();
    api.get.mockImplementation((url) => url === "/admin/users/admin-access-requests"
      ? Promise.resolve({ data: [{ request_id: "req-1", user_id: "u-pending", email: "pending@example.com", full_name: "Pending Applicant", reason: "I will maintain official scheme sources.", requested_at: "2026-12-11T00:00:00Z" }] })
      : Promise.resolve(envelope([SELF, OTHER_ADMIN, CITIZEN])));
    await renderPage();
    await user.click(screen.getByRole("button", { name: "Admin access requests" }));
    expect(await screen.findByText("Pending Applicant")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Approve admin access" }));
    await user.click(screen.getByRole("button", { name: "Approve request" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(
      "/admin/users/admin-access-requests/req-1/decision",
      { decision: "APPROVED" }
    ));
  });

  it("disables revoking your own ADMIN role", async () => {
    await renderPage();
    const selfRow = rowFor(SELF.email);
    const button = within(selfRow).getByRole("button", { name: "Revoke admin" });

    expect(button).toBeDisabled();
    expect(within(selfRow).getByText("You")).toBeInTheDocument();

    await userEvent.click(button);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.patch).not.toHaveBeenCalled();
  });

  it("requires confirmation before revoking another admin", async () => {
    await renderPage();
    await userEvent.click(
      within(rowFor(OTHER_ADMIN.email)).getByRole("button", { name: "Revoke admin" })
    );

    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/lose ADMIN/)).toBeInTheDocument();
    // Nothing has been sent yet.
    expect(api.patch).not.toHaveBeenCalled();

    await userEvent.click(
      within(dialog).getByRole("button", { name: "Revoke admin" })
    );

    expect(api.patch).toHaveBeenCalledWith(
      `/admin/users/${OTHER_ADMIN.user_id}/roles`,
      { roles: [] }
    );
    expect(await screen.findByText(/ADMIN role removed/)).toBeInTheDocument();
  });

  it("requires confirmation before granting ADMIN", async () => {
    await renderPage();
    await userEvent.click(
      within(rowFor(CITIZEN.email)).getByRole("button", { name: "Make admin" })
    );

    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/full access/)).toBeInTheDocument();
    expect(api.patch).not.toHaveBeenCalled();

    await userEvent.click(within(dialog).getByRole("button", { name: "Grant admin" }));

    expect(api.patch).toHaveBeenCalledWith(`/admin/users/${CITIZEN.user_id}/roles`, {
      roles: ["ADMIN"],
    });
  });

  it("shows the backend denial message instead of a generic error", async () => {
    api.patch.mockRejectedValueOnce({
      response: {
        status: 409,
        data: {
          detail:
            "The last administrator cannot be revoked. Grant ADMIN to another account first.",
        },
      },
    });
    await renderPage();
    await userEvent.click(
      within(rowFor(OTHER_ADMIN.email)).getByRole("button", { name: "Revoke admin" })
    );
    await userEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Revoke admin" })
    );

    expect(
      await screen.findByText(/The last administrator cannot be revoked/)
    ).toBeInTheDocument();
    // The dialog stays open so the admin can read the denial.
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("shows an error state with retry when the list request fails", async () => {
    api.get.mockRejectedValue({
      response: { status: 403, data: { detail: "Admin access required" } },
    });
    render(<AdminUsersPage />);
    await waitFor(() =>
      expect(screen.getByText(/Admin access required/)).toBeInTheDocument()
    );
    expect(screen.getByRole("button", { name: /Try again/ })).toBeInTheDocument();
  });
});
