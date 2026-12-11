import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import AdminOverviewPage from "../AdminOverviewPage";
import { adminService } from "../../../services/api";
import { httpError } from "../../../test/adminFixtures";

vi.mock("../../../services/api", () => ({
  adminService: {
    stats: vi.fn(),
    analytics: vi.fn(),
    listSchemes: vi.fn(),
  },
}));

function statsPayload(overrides = {}) {
  return {
    data: {
      counts: {
        users: 3,
        citizens: 2,
        schemes: 4,
        submissions: 0,
        assessments: 4,
      },
      schemes: {
        total: 4,
        active: 3,
        inactive: 1,
        verified: 2,
        unverified: 2,
        active_without_rules: 1,
      },
      recent_registrations: [
        { email: "a@x.test", created_at: "2026-10-01T00:00:00Z" },
      ],
      recent_activity: [
        {
          action: "scheme.verify",
          entity_type: "scheme",
          outcome: "SUCCESS",
          actor_email: "admin@x.test",
          created_at: "2026-10-02T00:00:00Z",
        },
      ],
      ...overrides,
    },
  };
}

function renderPage() {
  return render(
    <MemoryRouter>
      <AdminOverviewPage />
    </MemoryRouter>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  adminService.stats.mockResolvedValue(statsPayload());
  adminService.analytics.mockResolvedValue({ data: {
    active_sources: 2, snapshots: 8, discovery_candidates: 3,
    pending_metadata_reviews: 1, pending_rule_reviews: 2, pending_extraction_reviews: 1,
    active_jobs: 1, failed_jobs: 0, recent_scheme_updates: [], recent_extraction_activity: [],
  } });
});

describe("AdminOverviewPage", () => {
  it("shows loading then the headline counts", async () => {
    renderPage();
    expect(screen.getByText(/Loading platform statistics/i)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("User accounts")).toBeInTheDocument());
    expect(screen.getAllByText("4").length).toBeGreaterThan(0);
  });

  it("labels the scheme breakdown from real stats, not a state dimension", async () => {
    renderPage();
    await waitFor(() =>
      expect(screen.getByText("Scheme catalogue")).toBeInTheDocument()
    );
    expect(screen.queryByText(/Schemes by state/i)).not.toBeInTheDocument();
    expect(screen.getByText("Active")).toBeInTheDocument();
    expect(screen.getByText("Inactive / archived")).toBeInTheDocument();
    expect(screen.getByText("Verified against sources")).toBeInTheDocument();
    expect(screen.getByText("Unverified")).toBeInTheDocument();
    expect(screen.getByText(/Active without rules/)).toBeInTheDocument();
  });

  it("renders recent registrations and recent admin activity", async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText("a@x.test")).toBeInTheDocument());
    expect(screen.getByText(/scheme.verify/)).toBeInTheDocument();
    expect(screen.getByText(/admin@x.test/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /View full audit log/i })).toHaveAttribute(
      "href",
      "/admin/audit"
    );
  });

  it("renders honest empty states on an empty database", async () => {
    adminService.stats.mockResolvedValue(
      statsPayload({
        counts: { users: 0, citizens: 0, schemes: 0, submissions: 0, assessments: 0 },
        schemes: {
          total: 0,
          active: 0,
          inactive: 0,
          verified: 0,
          unverified: 0,
          active_without_rules: 0,
        },
        recent_registrations: [],
        recent_activity: [],
      })
    );
    renderPage();
    await waitFor(() =>
      expect(screen.getByText(/No schemes in the catalogue yet/i)).toBeInTheDocument()
    );
    expect(screen.getByText(/No registrations yet/i)).toBeInTheDocument();
    expect(screen.getByText(/No admin activity recorded yet/i)).toBeInTheDocument();
  });

  it("shows the safe server error with retry, never a stack trace", async () => {
    adminService.stats.mockRejectedValue(
      httpError(500, { detail: "Platform statistics could not be loaded." })
    );
    renderPage();
    await waitFor(() =>
      expect(
        screen.getByText("Platform statistics could not be loaded.")
      ).toBeInTheDocument()
    );
    expect(screen.getByText(/Unable to load overview/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Try again/ })).toBeInTheDocument();
  });
});
