import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import AdminSubmissionsPage from "../AdminSubmissionsPage";
import { api } from "../../../services/api";
import { httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
}));

function submission(overrides = {}) {
  return {
    submission_id: "s0000000-0000-0000-0000-000000000001",
    citizen_id: "c0000000-0000-0000-0000-000000000001",
    citizen_name: "Asha Patil",
    form_code: "GENERAL_CITIZEN_PROFILE",
    form_version: 3,
    status: "COMPLETED",
    completion_percentage: 100,
    started_at: "2026-10-01T00:00:00Z",
    completed_at: "2026-10-01T00:10:00Z",
    updated_at: "2026-10-01T00:10:00Z",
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
      submission(),
      submission({
        submission_id: "s0000000-0000-0000-0000-000000000002",
        citizen_name: "Ravi Deshmukh",
        status: "IN_PROGRESS",
        completion_percentage: 40,
        completed_at: null,
      }),
    ])
  );
});

describe("AdminSubmissionsPage", () => {
  it("lists the page with status, citizen and completion columns", async () => {
    render(<AdminSubmissionsPage />);
    await screen.findByText("Asha Patil");
    expect(screen.getByText("Ravi Deshmukh")).toBeInTheDocument();
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(screen.getByText("40%")).toBeInTheDocument();
    expect(screen.getByTestId("pagination-summary")).toHaveTextContent(
      "Showing 1–2 of 2"
    );
    expect(lastParams()).toMatchObject({
      page: 1,
      page_size: 25,
      sort_by: "updated_at",
      sort_order: "desc",
    });
  });

  it("filters by status on the server and drops the param for ALL", async () => {
    const user = userEvent.setup();
    render(<AdminSubmissionsPage />);
    await screen.findByText("Asha Patil");
    await user.selectOptions(screen.getByLabelText(/^Status/), "COMPLETED");
    await waitFor(() => expect(lastParams().status).toBe("COMPLETED"));
    await user.selectOptions(screen.getByLabelText(/^Status/), "ALL");
    await waitFor(() => expect(lastParams().status).toBeUndefined());
  });

  it("searches by citizen name on the server", async () => {
    const user = userEvent.setup();
    render(<AdminSubmissionsPage />);
    await screen.findByText("Asha Patil");
    await user.type(screen.getByLabelText(/Search by citizen name/), "ravi");
    await waitFor(() => expect(lastParams().search).toBe("ravi"));
    expect(lastParams().page).toBe(1);
  });

  it("sorts by status through the whitelisted header", async () => {
    const user = userEvent.setup();
    render(<AdminSubmissionsPage />);
    await screen.findByText("Asha Patil");
    await user.click(screen.getByRole("button", { name: /Status/ }));
    await waitFor(() => expect(lastParams().sort_by).toBe("status"));
    expect(lastParams().sort_order).toBe("asc");
  });

  it("opens the read-only answers panel for a submission", async () => {
    api.get.mockImplementation((path) =>
      path.startsWith("/admin/submissions/") && path !== "/admin/submissions"
        ? Promise.resolve({
            data: {
              submission_id: "s0000000-0000-0000-0000-000000000001",
              form_code: "GENERAL_CITIZEN_PROFILE",
              form_version: 3,
              completed_at: "2026-10-01T00:10:00Z",
              answers: [
                {
                  question_code: "Q_NAME",
                  question_text: "Full name",
                  value: "Asha Patil",
                  source: "USER_INPUT",
                },
              ],
            },
          })
        : Promise.resolve(envelope([submission()]))
    );
    const user = userEvent.setup();
    render(<AdminSubmissionsPage />);
    await screen.findByText("Asha Patil");
    await user.click(screen.getByRole("button", { name: "View answers" }));
    expect(await screen.findByText("Full name")).toBeInTheDocument();
    expect(screen.getAllByText(/Read-only/).length).toBeGreaterThan(0);
  });

  it("renders an empty state explaining the filter", async () => {
    api.get.mockResolvedValue(envelope([]));
    render(<AdminSubmissionsPage />);
    await waitFor(() =>
      expect(screen.getByText("No submissions yet")).toBeInTheDocument()
    );
  });

  it("renders a safe error state with retry", async () => {
    api.get.mockRejectedValue(httpError(500, { detail: "Could not load submissions." }));
    render(<AdminSubmissionsPage />);
    await waitFor(() =>
      expect(screen.getByText("Could not load submissions.")).toBeInTheDocument()
    );
    expect(screen.getByRole("button", { name: /Try again/ })).toBeInTheDocument();
  });
});
