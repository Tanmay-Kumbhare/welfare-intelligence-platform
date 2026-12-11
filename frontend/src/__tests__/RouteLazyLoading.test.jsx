import { lazy, Suspense, useState } from "react";
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, screen, act, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import App from "../App";
import LazyRouteBoundary from "../components/ui/LazyRouteBoundary";
import { LoadingState } from "../components/ui/StatusStates";
import * as apiModule from "../services/api";
import { clearAuth, saveToken, saveUser } from "../services/auth";

vi.mock("../services/api", async () => {
  const actual = await vi.importActual("../services/api");
  return {
    ...actual,
    authService: {
      ...actual.authService,
      me: vi.fn(),
      logout: vi.fn().mockResolvedValue({ data: { message: "Logged out" } }),
    },
    citizenService: {
      ...actual.citizenService,
      get: vi.fn(),
      getEducation: vi.fn(),
      audit: vi.fn(),
    },
    schemeService: {
      ...actual.schemeService,
      getAll: vi.fn(),
      get: vi.fn(),
      explore: vi.fn(),
    },
    recommendationService: {
      ...actual.recommendationService,
      getForCitizen: vi.fn(),
    },
    documentService: {
      ...actual.documentService,
      getRequirements: vi.fn(),
    },
    formService: {
      ...actual.formService,
      getActive: vi.fn(),
      getSavedAnswers: vi.fn(),
    },
    adminService: {
      ...actual.adminService,
      stats: vi.fn(),
    },
  };
});

const {
  authService,
  citizenService,
  schemeService,
  recommendationService,
  documentService,
  formService,
  adminService,
} = apiModule;

describe("Phase 4C P1D-B — Route Lazy Loading, Guards & Error Boundary", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    sessionStorage.clear();

    schemeService.getAll.mockResolvedValue({ data: [] });
    citizenService.audit.mockResolvedValue({
      data: {
        citizen_id: "cit-1",
        summary: {
          total_issues: 0,
          confirmed_conflicts_count: 0,
          possible_conflicts_count: 0,
          stale_facts_count: 0,
          missing_information_count: 0,
          is_healthy: true,
        },
        issues: [],
      },
    });
    recommendationService.getForCitizen.mockResolvedValue({
      data: {
        citizen_id: "cit-1",
        total_schemes_evaluated: 0,
        eligible_count: 0,
        ineligible_count: 0,
        eligible_schemes: [],
        ineligible_schemes: [],
        information_needed_schemes: [],
      },
    });
    documentService.getRequirements.mockResolvedValue({ data: {} });
    adminService.stats.mockResolvedValue({
      data: {
        counts: { users: 1, citizens: 1, schemes: 1, submissions: 0, assessments: 0 },
        schemes: {
          total: 1,
          active: 1,
          inactive: 0,
          verified: 1,
          unverified: 0,
          active_without_rules: 0,
        },
        recent_registrations: [],
        recent_activity: [],
      },
    });
  });

  afterEach(() => {
    cleanup();
    act(() => {
      clearAuth();
    });
    localStorage.clear();
  });

  it("renders HomePage via App lazy route for unauthenticated direct URL access", async () => {
    window.history.pushState({}, "", "/");
    render(<App />);

    expect(
      await screen.findByRole("heading", { name: /Discover government schemes that are right for you/i })
    ).toBeInTheDocument();
    expect(authService.me).not.toHaveBeenCalled();
    expect(adminService.stats).not.toHaveBeenCalled();
  });

  it("supports direct URL access to /login and /register without triggering admin or auth/me", async () => {
    window.history.pushState({}, "", "/login");
    const { unmount } = render(<App />);

    expect(
      await screen.findByRole("heading", { name: /Sign in/i })
    ).toBeInTheDocument();
    unmount();

    window.history.pushState({}, "", "/register");
    render(<App />);
    expect(
      await screen.findByRole("heading", { name: /Create your account/i })
    ).toBeInTheDocument();
    expect(authService.me).not.toHaveBeenCalled();
  });

  it("redirects unauthenticated direct access to protected /dashboard route to /login", async () => {
    window.history.pushState({}, "", "/dashboard");
    render(<App />);

    expect(
      await screen.findByRole("heading", { name: /Sign in/i })
    ).toBeInTheDocument();
    expect(authService.me).not.toHaveBeenCalled();
  });

  it("loads authenticated citizen dashboard directly on refresh with shared Layout and single /auth/me", async () => {
    saveToken("cit-token");
    saveUser({ user_id: "u-1", email: "asha@example.com", roles: ["CITIZEN"] });
    authService.me.mockResolvedValue({
      data: {
        user_id: "u-1",
        email: "asha@example.com",
        citizen_id: "cit-1",
        citizen_name: "Asha",
      },
    });
    citizenService.get.mockResolvedValue({
      data: {
        citizen_id: "cit-1",
        full_name: "Asha",
        profile_types: ["STUDENT"],
        profile_status: "COMPLETE",
      },
    });

    window.history.pushState({}, "", "/dashboard");
    render(<App />);

    expect(await screen.findByText(/Welcome back, Asha/i)).toBeInTheDocument();
    expect(authService.me).toHaveBeenCalledTimes(1);
    expect(adminService.stats).not.toHaveBeenCalled();
  });

  it("supports direct URL access to /admin for verified ADMIN and blocks non-admin", async () => {
    // Verified ADMIN session
    saveToken("admin-token");
    saveUser({ user_id: "adm-1", email: "admin@example.com", roles: ["ADMIN"] });
    authService.me.mockResolvedValueOnce({
      data: { user_id: "adm-1", email: "admin@example.com", citizen_id: null },
    });

    window.history.pushState({}, "", "/admin");
    const { unmount } = render(<App />);

    expect(await screen.findByText(/Admin Console/i)).toBeInTheDocument();
    expect(await screen.findByText("User accounts")).toBeInTheDocument();
    unmount();

    // Non-admin citizen denied on direct /admin access
    act(() => {
      clearAuth();
    });
    saveToken("cit-token");
    saveUser({ user_id: "u-1", email: "citizen@example.com", roles: ["CITIZEN"] });
    authService.me.mockResolvedValueOnce({
      data: { user_id: "u-1", email: "citizen@example.com", citizen_id: "cit-1" },
    });

    window.history.pushState({}, "", "/admin");
    render(<App />);

    expect(await screen.findByText(/Not authorized/i)).toBeInTheDocument();
    expect(screen.queryByText(/Admin Console/i)).not.toBeInTheDocument();
  });

  it("renders NotFoundPage lazy fallback for unknown routes", async () => {
    window.history.pushState({}, "", "/some-nonexistent-route");
    render(<App />);

    expect(await screen.findByRole("heading", { name: /404|not found/i })).toBeInTheDocument();
  });

  it("shows loading fallback while lazy route module resolves", async () => {
    let resolveChunk;
    const SlowLazyRoute = lazy(
      () =>
        new Promise((resolve) => {
          resolveChunk = resolve;
        })
    );

    render(
      <MemoryRouter initialEntries={["/slow"]}>
        <LazyRouteBoundary>
          <Suspense fallback={<LoadingState label="Loading page…" />}>
            <Routes>
              <Route path="/slow" element={<SlowLazyRoute />} />
            </Routes>
          </Suspense>
        </LazyRouteBoundary>
      </MemoryRouter>
    );

    expect(screen.getByText("Loading page…")).toBeInTheDocument();

    await act(async () => {
      resolveChunk({ default: () => <div>Loaded Slow Module</div> });
    });

    expect(await screen.findByText("Loaded Slow Module")).toBeInTheDocument();
  });

  it("catches lazy-loaded chunk errors cleanly in LazyRouteBoundary and recovers on retry", async () => {
    const consoleErr = vi.spyOn(console, "error").mockImplementation(() => {});

    const FlakyLazyRoute = lazy(() =>
      Promise.reject(new Error("Failed to fetch dynamically imported module"))
    );

    function RetryHarness() {
      const [failing, setFailing] = useState(true);
      return (
        <LazyRouteBoundary
          onRetry={() => {
            setFailing(false);
          }}
        >
          <Suspense fallback={<LoadingState label="Loading page…" />}>
            {failing ? <FlakyLazyRoute /> : <div>Recovered Route Content</div>}
          </Suspense>
        </LazyRouteBoundary>
      );
    }

    render(
      <MemoryRouter initialEntries={["/flaky"]}>
        <RetryHarness />
      </MemoryRouter>
    );

    expect(await screen.findByText("Unable to load this section")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /try again/i }));
    expect(await screen.findByText("Recovered Route Content")).toBeInTheDocument();

    consoleErr.mockRestore();
  });
});
