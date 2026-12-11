import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import AdminAccessRequestPage from "./AdminAccessRequestPage";
import { authService } from "../../services/api";

vi.mock("../../services/api", () => ({ authService: { requestAdminAccess: vi.fn() } }));

describe("AdminAccessRequestPage", () => {
  beforeEach(() => vi.clearAllMocks());

  it("submits an admin request without signing the requester in", async () => {
    const user = userEvent.setup();
    authService.requestAdminAccess.mockResolvedValue({ data: { status: "PENDING" } });
    render(<MemoryRouter><AdminAccessRequestPage /></MemoryRouter>);
    await user.type(screen.getByLabelText(/Full name/), "Applicant Name");
    await user.type(screen.getByLabelText(/Email/), "applicant@example.com");
    await user.type(screen.getByLabelText(/Password/), "secure-password-123");
    await user.type(screen.getByLabelText(/Why do you need administrator access/), "I will review official scheme data.");
    await user.click(screen.getByRole("button", { name: "Submit for review" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Request submitted");
    expect(authService.requestAdminAccess).toHaveBeenCalledWith({
      full_name: "Applicant Name",
      email: "applicant@example.com",
      password: "secure-password-123",
      reason: "I will review official scheme data.",
    });
  });
});
