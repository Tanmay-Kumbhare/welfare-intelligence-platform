import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import HelpPage from "../HelpPage";

describe("HelpPage Modernization", () => {
  it("renders modern HelpPage with tri-state model, accounts, and features", () => {
    render(
      <MemoryRouter>
        <HelpPage />
      </MemoryRouter>
    );

    // Title and introduction
    expect(screen.getByText("Help & About VidyaSetu")).toBeInTheDocument();
    expect(
      screen.getByText(/deterministic welfare intelligence platform/i)
    ).toBeInTheDocument();

    // Tri-state eligibility section
    expect(screen.getByText("Understanding Your Eligibility Results")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "ELIGIBLE" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "INSUFFICIENT INFORMATION" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "NOT ELIGIBLE" })).toBeInTheDocument();

    // Accounts and Questionnaires
    expect(
      screen.getByText("Accounts & Dynamic Profile Questionnaires")
    ).toBeInTheDocument();
    expect(screen.getByText("User Authentication & Identity")).toBeInTheDocument();
    expect(screen.getByText("Dynamic Questionnaires")).toBeInTheDocument();

    // Explore schemes
    expect(
      screen.getByText("Explore Schemes & Multi-Dimensional Filtering")
    ).toBeInTheDocument();
    expect(screen.getByText("Target Persona")).toBeInTheDocument();
    expect(screen.getByText("Annual Income")).toBeInTheDocument();

    // Document readiness
    expect(
      screen.getByText("Document Readiness vs. Eligibility Facts")
    ).toBeInTheDocument();

    // Official Disclaimer
    expect(
      screen.getByText("Official Disclaimer & Advisory Scope")
    ).toBeInTheDocument();
    expect(
      screen.getByText(/We do not process government applications, disburse funds/i)
    ).toBeInTheDocument();

    // Navigation buttons
    expect(screen.getByRole("link", { name: /explore all schemes/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /check eligibility/i })).toBeInTheDocument();
  });

  it("does NOT contain obsolete claims about missing login/account system", () => {
    render(
      <MemoryRouter>
        <HelpPage />
      </MemoryRouter>
    );

    // Obsolete text assertions
    expect(screen.queryByText(/no account\/login system/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/browser remembers which profile/i)).not.toBeInTheDocument();
    expect(
      screen.queryByText(/does not diagnose stuck or rejected applications/i)
    ).not.toBeInTheDocument();
  });
});
