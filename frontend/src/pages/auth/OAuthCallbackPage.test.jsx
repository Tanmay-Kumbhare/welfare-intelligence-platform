import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import OAuthCallbackPage from "./OAuthCallbackPage";
import { authService } from "../../services/api";
import { saveToken, saveUser } from "../../services/auth";

vi.mock("../../services/api", () => ({
  authService: {
    googleCallback: vi.fn(),
    digilockerCallback: vi.fn(),
  },
}));

vi.mock("../../services/auth", () => ({
  saveToken: vi.fn(),
  saveUser: vi.fn(),
}));

function renderCallback() {
  return render(
    <MemoryRouter initialEntries={["/auth/callback?code=code&state=state"]}>
      <Routes>
        <Route path="/auth/callback" element={<OAuthCallbackPage />} />
        <Route path="/admin" element={<h1>Admin portal</h1>} />
        <Route path="/profile" element={<h1>Citizen profile</h1>} />
      </Routes>
    </MemoryRouter>
  );
}

describe("OAuthCallbackPage", () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.clearAllMocks();
    sessionStorage.setItem("oauth_provider", "GOOGLE");
  });

  it("sends an admin who signed in with Google to the admin portal", async () => {
    sessionStorage.setItem("oauth_redirect_path", "/");
    authService.googleCallback.mockResolvedValue({
      data: {
        token: "session-token",
        user_id: "admin-id",
        email: "admin@example.com",
        roles: ["CITIZEN", "ADMIN"],
      },
    });

    renderCallback();

    expect(await screen.findByRole("heading", { name: "Admin portal" })).toBeInTheDocument();
    expect(saveUser).toHaveBeenCalledWith({
      user_id: "admin-id",
      email: "admin@example.com",
      roles: ["CITIZEN", "ADMIN"],
    });
  });

  it("keeps citizen Google sign-in on its requested profile page", async () => {
    sessionStorage.setItem("oauth_redirect_path", "/profile");
    authService.googleCallback.mockResolvedValue({
      data: {
        token: "session-token",
        user_id: "citizen-id",
        email: "citizen@example.com",
        roles: ["CITIZEN"],
      },
    });

    renderCallback();

    expect(await screen.findByRole("heading", { name: "Citizen profile" })).toBeInTheDocument();
  });

  it("does not sign a non-admin into the admin flow", async () => {
    sessionStorage.setItem("oauth_redirect_path", "/admin");
    sessionStorage.setItem("oauth_admin_mode", "true");
    authService.googleCallback.mockResolvedValue({
      data: {
        token: "session-token",
        user_id: "citizen-id",
        email: "citizen@example.com",
        roles: ["CITIZEN"],
      },
    });

    renderCallback();

    expect(
      await screen.findByText(
        "This account does not have administrator privileges. Use Citizen Login instead."
      )
    ).toBeInTheDocument();
    expect(saveToken).not.toHaveBeenCalled();
    expect(saveUser).not.toHaveBeenCalled();
  });
});
