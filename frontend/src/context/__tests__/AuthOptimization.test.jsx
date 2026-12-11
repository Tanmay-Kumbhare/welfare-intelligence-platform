import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, act, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "../AuthContext";
import AuthGate from "../../components/auth/AuthGate";
import AdminGate from "../../components/auth/AdminGate";
import Header from "../../components/layout/Header";
import ProfileCompletionGate from "../../pages/auth/ProfileCompletionGate";
import DashboardPage from "../../pages/DashboardPage";
import DocumentsPage from "../../pages/DocumentsPage";
import ProfilePage from "../../pages/ProfilePage";
import CheckEligibilityPage from "../../pages/CheckEligibilityPage";
import ResultsPage from "../../pages/ResultsPage";
import * as apiModule from "../../services/api";
import {
  clearAuth,
  getToken,
  getUser,
  saveToken,
  saveUser,
} from "../../services/auth";
import { getStoredCitizenId, setStoredCitizenId } from "../../utils/citizenStorage";
import { CITIZEN, FORM_DETAIL } from "../../test/fixtures";

// Spy/mock helper on services/api while keeping real services/auth storage behavior
vi.mock("../../services/api", async () => {
  const actual = await vi.importActual("../../services/api");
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
      update: vi.fn(),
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
    eligibilityService: {
      ...actual.eligibilityService,
      evaluate: vi.fn(),
    },
  };
});

const {
  authService,
  citizenService,
  recommendationService,
  documentService,
  formService,
  eligibilityService,
} = apiModule;

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("Phase 4C P1D-A — AuthContext & Request Optimization", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    sessionStorage.clear();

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
        total_schemes_evaluated: 1,
        eligible_count: 1,
        ineligible_count: 0,
        eligible_schemes: [
          {
            scheme: { scheme_id: "sch-1", scheme_name: "Merit Scholarship", status: "ACTIVE" },
            eligibility_status: "ELIGIBLE",
            document_status: "COMPLETE",
          },
        ],
        ineligible_schemes: [],
        information_needed_schemes: [],
      },
    });
    documentService.getRequirements.mockResolvedValue({
      data: {
        STUDENT: [
          {
            type: "AADHAAR_CARD",
            name: "Aadhaar Card",
            required: true,
            document: {
              document_id: "d-1",
              original_filename: "aadhaar.pdf",
              detected_type: "AADHAAR_CARD",
              validation_status: "VALID",
            },
          },
        ],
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

  it("makes 0 /auth/me calls and purges orphaned localStorage when token is missing", async () => {
    // Seed orphaned user + citizen pointer without a token
    saveUser({ user_id: "u-stale", email: "stale@example.com", roles: ["ADMIN"] });
    setStoredCitizenId("cit-stale");

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/dashboard"]}>
          <Routes>
            <Route
              path="/dashboard"
              element={
                <AuthGate allowPublic={false}>
                  <div>Protected Dashboard</div>
                </AuthGate>
              }
            />
            <Route path="/login" element={<div>Login Page</div>} />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    );

    expect(await screen.findByText("Login Page")).toBeInTheDocument();
    expect(authService.me).not.toHaveBeenCalled();
    expect(getUser()).toBeNull();
    expect(getStoredCitizenId()).toBeNull();
  });

  it("executes only 1 /auth/me and 1 citizenService.get across Header + AuthGate + ProfileCompletionGate + DashboardPage", async () => {
    saveToken("valid-token-123");
    saveUser({ user_id: "u-1", email: "student@example.com", roles: ["CITIZEN"] });

    authService.me.mockResolvedValue({
      data: {
        user_id: "u-1",
        email: "student@example.com",
        full_name: "Asha Rao",
        citizen_id: "cit-1",
        citizen_name: "Asha Rao",
      },
    });
    citizenService.get.mockResolvedValue({
      data: {
        citizen_id: "cit-1",
        full_name: "Asha Rao",
        profile_types: ["STUDENT"],
        profile_status: "COMPLETE",
      },
    });

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/dashboard"]}>
          <Header />
          <Routes>
            <Route
              element={
                <AuthGate allowPublic={false}>
                  <ProfileCompletionGate />
                </AuthGate>
              }
            >
              <Route path="/dashboard" element={<DashboardPage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    );

    expect(await screen.findByText(/Welcome back, Asha Rao/i)).toBeInTheDocument();
    expect(authService.me).toHaveBeenCalledTimes(1);
    expect(citizenService.get).toHaveBeenCalledTimes(1);
    expect(recommendationService.getForCitizen).toHaveBeenCalledTimes(1);
    expect(documentService.getRequirements).toHaveBeenCalledTimes(1);
  });

  it("never renders protected children while initial /auth/me check is still pending", async () => {
    saveToken("valid-token-pending");
    const pendingMe = deferred();
    authService.me.mockReturnValue(pendingMe.promise);

    const protectedSpy = vi.fn();
    function ProtectedChild() {
      protectedSpy();
      return <div>Secret Content</div>;
    }

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/protected"]}>
          <Routes>
            <Route
              path="/protected"
              element={
                <AuthGate allowPublic={false}>
                  <ProtectedChild />
                </AuthGate>
              }
            />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    );

    expect(screen.getByText(/Loading account/i)).toBeInTheDocument();
    expect(protectedSpy).not.toHaveBeenCalled();

    await act(async () => {
      pendingMe.resolve({
        data: { user_id: "u-1", email: "user@example.com", citizen_id: "cit-1" },
      });
    });

    expect(await screen.findByText("Secret Content")).toBeInTheDocument();
    expect(protectedSpy).toHaveBeenCalledTimes(1);
  });

  it("preserves ADMIN role across /auth/me hydration and denies AdminGate on 401/expired session", async () => {
    // 1. Valid admin session survives /auth/me response that omits roles
    saveToken("admin-token");
    saveUser({ user_id: "admin-1", email: "admin@example.com", roles: ["ADMIN"] });
    authService.me.mockResolvedValueOnce({
      data: {
        user_id: "admin-1",
        email: "admin@example.com",
        full_name: "Platform Admin",
        citizen_id: null,
      },
    });

    const { unmount } = render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/admin"]}>
          <Routes>
            <Route
              path="/admin"
              element={
                <AdminGate>
                  <div>Admin Portal Active</div>
                </AdminGate>
              }
            />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    );

    expect(await screen.findByText("Admin Portal Active")).toBeInTheDocument();
    expect(getUser()?.roles).toEqual(["ADMIN"]);
    expect(authService.me).toHaveBeenCalledTimes(1);
    unmount();

    // 2. Forged/expired localStorage ADMIN role MUST NOT bypass AdminGate when backend returns 401
    clearAuth();
    saveToken("expired-token");
    saveUser({ user_id: "admin-1", email: "admin@example.com", roles: ["ADMIN"] });
    setStoredCitizenId("cit-leaked");
    authService.me.mockRejectedValueOnce({ response: { status: 401 } });

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/admin"]}>
          <Routes>
            <Route
              path="/admin"
              element={
                <AdminGate>
                  <div>Admin Portal Active</div>
                </AdminGate>
              }
            />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    );

    expect(await screen.findByText(/Sign in required/i)).toBeInTheDocument();
    expect(screen.queryByText("Admin Portal Active")).not.toBeInTheDocument();
    expect(getToken()).toBeNull();
    expect(getUser()).toBeNull();
    expect(getStoredCitizenId()).toBeNull();
  });

  it("cancels/ignores stale in-flight /auth/me response if user logs out before it resolves", async () => {
    saveToken("token-before-logout");
    const slowMe = deferred();
    authService.me.mockReturnValue(slowMe.promise);

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/"]}>
          <Header />
        </MemoryRouter>
      </AuthProvider>
    );

    // User logs out before /auth/me finishes
    await act(async () => {
      clearAuth();
    });

    // Stale /auth/me resolves afterwards — must NOT restore user state!
    await act(async () => {
      slowMe.resolve({
        data: { user_id: "u-1", email: "late@example.com", citizen_id: "cit-1" },
      });
    });

    expect(getToken()).toBeNull();
    expect(getUser()).toBeNull();
    expect(screen.getByRole("button", { name: /Login/i })).toBeInTheDocument();
  });

  it("DocumentsPage inside AuthProvider avoids redundant /auth/me and skips blocking citizenService.get", async () => {
    saveToken("doc-token");
    saveUser({ user_id: "u-1", email: "doc@example.com", roles: ["CITIZEN"] });

    authService.me.mockResolvedValue({
      data: {
        user_id: "u-1",
        email: "doc@example.com",
        citizen_id: "cit-1",
        citizen_name: "Doc User",
      },
    });

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/documents"]}>
          <Routes>
            <Route
              path="/documents"
              element={
                <AuthGate allowPublic={false}>
                  <DocumentsPage />
                </AuthGate>
              }
            />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    );

    expect(await screen.findByText("Your Documents")).toBeInTheDocument();
    expect(authService.me).toHaveBeenCalledTimes(1);
    expect(citizenService.get).not.toHaveBeenCalled();
    expect(documentService.getRequirements).toHaveBeenCalledTimes(1);
    expect(documentService.getRequirements).toHaveBeenCalledWith("cit-1");
  });

  it("ProfilePage inside AuthProvider parallelizes form, citizen, education, and saved-answers after 1 /auth/me", async () => {
    saveToken("prof-token");
    saveUser({ user_id: "u-1", email: "prof@example.com", roles: ["CITIZEN"] });

    const citDef = deferred();
    const eduDef = deferred();
    const formDef = deferred();
    const savedDef = deferred();

    authService.me.mockResolvedValue({
      data: {
        user_id: "u-1",
        email: "prof@example.com",
        citizen_id: "cit-1",
      },
    });
    citizenService.get.mockReturnValue(citDef.promise);
    citizenService.getEducation.mockReturnValue(eduDef.promise);
    formService.getActive.mockReturnValue(formDef.promise);
    formService.getSavedAnswers.mockReturnValue(savedDef.promise);

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/profile"]}>
          <Routes>
            <Route
              path="/profile"
              element={
                <AuthGate allowPublic={false}>
                  <ProfilePage />
                </AuthGate>
              }
            />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    );

    // All 4 secondary calls should have been initiated simultaneously without sequential blocking
    await waitFor(() => {
      expect(citizenService.get).toHaveBeenCalledTimes(1);
      expect(citizenService.getEducation).toHaveBeenCalledTimes(1);
      expect(formService.getActive).toHaveBeenCalledTimes(1);
      expect(formService.getSavedAnswers).toHaveBeenCalledTimes(1);
    });
    expect(authService.me).toHaveBeenCalledTimes(1);

    await act(async () => {
      citDef.resolve({
        data: {
          ...CITIZEN,
          citizen_id: "cit-1",
          full_name: "Profile User",
          profile_types: ["STUDENT"],
          demographic: {},
          financial: {},
          location: {},
        },
      });
      eduDef.resolve({ data: [] });
      formDef.resolve({ data: FORM_DETAIL });
      savedDef.resolve({ data: { values: {} } });
    });

    expect(await screen.findByText("Profile User")).toBeInTheDocument();
  });

  it("CheckEligibilityPage skips form schema in clean mode and deduplicates rapid evaluation clicks", async () => {
    saveToken("elig-token");
    saveUser({ user_id: "u-1", email: "elig@example.com", roles: ["CITIZEN"] });

    authService.me.mockResolvedValue({
      data: { user_id: "u-1", email: "elig@example.com", citizen_id: "cit-1" },
    });
    citizenService.get.mockResolvedValue({
      data: {
        ...CITIZEN,
        citizen_id: "cit-1",
        full_name: "Ready Citizen",
        profile_status: "COMPLETE",
        profile_types: ["STUDENT"],
      },
    });
    const evalDef = deferred();
    eligibilityService.evaluate.mockReturnValue(evalDef.promise);

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={["/check-eligibility"]}>
          <CheckEligibilityPage />
        </MemoryRouter>
      </AuthProvider>
    );

    const checkBtn = await screen.findByRole("button", { name: /check my eligibility/i });
    expect(authService.me).toHaveBeenCalledTimes(1);
    expect(citizenService.get).toHaveBeenCalledTimes(1);
    // No wasted form schema request in clean mode
    expect(formService.getActive).not.toHaveBeenCalled();

    // Rapid double click should dispatch only 1 evaluate request and 0 extra citizen.get calls
    await userEvent.click(checkBtn);
    await userEvent.click(checkBtn);

    expect(eligibilityService.evaluate).toHaveBeenCalledTimes(1);
    expect(citizenService.get).toHaveBeenCalledTimes(1);

    await act(async () => {
      evalDef.resolve({ data: { message: "ok" } });
    });
    await waitFor(() => expect(recommendationService.getForCitizen).toHaveBeenCalledTimes(1));
  });

  it("ResultsPage prevents duplicate concurrent re-evaluation clicks", async () => {
    const evalDef = deferred();
    citizenService.get.mockResolvedValue({
      data: { citizen_id: "cit-1", full_name: "Result Citizen", citizen_type: "STUDENT" },
    });
    eligibilityService.evaluate.mockReturnValue(evalDef.promise);

    render(
      <MemoryRouter initialEntries={["/results/cit-1"]}>
        <Routes>
          <Route path="/results/:citizenId" element={<ResultsPage />} />
        </Routes>
      </MemoryRouter>
    );

    const reevalBtn = await screen.findByRole("button", { name: /re-evaluate all/i });
    await userEvent.click(reevalBtn);
    await userEvent.click(reevalBtn);

    expect(eligibilityService.evaluate).toHaveBeenCalledTimes(1);

    await act(async () => {
      evalDef.resolve({ data: {} });
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /re-evaluate all/i })).not.toBeDisabled()
    );
  });

  it("re-hydrates HttpOnly cookie session on page reload when session marker exists without in-memory token", async () => {
    // Simulate a reloaded browser tab: HttpOnly cookie exists server-side and non-secret
    // session marker is in localStorage, while in-memory bearer token is null.
    window.localStorage.setItem("vidyasetu.session_active", "1");
    expect(getToken()).toBeNull();

    authService.me.mockResolvedValue({
      data: { user_id: "u-cookie", email: "cookie@example.com", citizen_id: "cit-cookie" },
    });

    render(
      <MemoryRouter initialEntries={["/dashboard"]}>
        <AuthProvider>
          <AuthGate>
            <div>Authenticated Cookie Child</div>
          </AuthGate>
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Authenticated Cookie Child")).toBeInTheDocument();
    expect(authService.me).toHaveBeenCalledTimes(1);
    expect(getStoredCitizenId()).toBe("cit-cookie");
  });
});
