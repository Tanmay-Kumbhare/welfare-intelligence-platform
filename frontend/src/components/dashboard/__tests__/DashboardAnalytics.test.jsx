import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import DashboardAnalytics from "../DashboardAnalytics";

vi.mock("../../../i18n/LanguageContext", () => ({
  useLanguage: () => ({
    t: (_key, fallback, vars) => {
      let out = typeof fallback === "string" ? fallback : _key;
      if (vars && typeof vars === "object") {
        for (const [k, v] of Object.entries(vars)) {
          out = out.replace(`{${k}}`, String(v));
        }
      }
      return out;
    },
  }),
}));

describe("DashboardAnalytics", () => {
  it("renders a meaningful empty state when no eligibility assessment exists", () => {
    render(
      <MemoryRouter>
        <DashboardAnalytics recommendations={null} citizenId="cit-1" />
      </MemoryRouter>
    );

    expect(screen.getByText(/complete an eligibility check/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /check eligibility/i })).toHaveAttribute(
      "href",
      "/check-eligibility"
    );
  });

  it("renders donut breakdown and category bars from persisted tri-state recommendations", () => {
    const recommendations = {
      eligible_schemes: [
        {
          eligibility_status: "ELIGIBLE",
          scheme: { scheme_id: "s1", scheme_category: "EDUCATION" },
        },
        {
          eligibility_status: "ELIGIBLE",
          scheme: { scheme_id: "s2", scheme_category: "AGRICULTURE" },
        },
      ],
      information_needed_schemes: [
        {
          eligibility_status: "INSUFFICIENT_INFORMATION",
          scheme: { scheme_id: "s3", scheme_category: "EDUCATION" },
        },
      ],
      ineligible_schemes: [
        {
          eligibility_status: "NOT_ELIGIBLE",
          scheme: { scheme_id: "s4", scheme_category: "PENSION" },
        },
      ],
    };

    render(
      <MemoryRouter>
        <DashboardAnalytics recommendations={recommendations} citizenId="cit-1" />
      </MemoryRouter>
    );

    expect(screen.getByText("4 evaluated")).toBeInTheDocument();
    expect(screen.getByText("2 (50%)")).toBeInTheDocument();
    expect(screen.getAllByText("1 (25%)")).toHaveLength(2);
    expect(screen.getByText("Education")).toBeInTheDocument();
    expect(screen.getByText("1/2")).toBeInTheDocument();

    // Interactive focus/hover updates donut center label
    const eligLegendBtn = screen.getAllByRole("button", { name: /eligible.*2 \(50%\)/i })[1];
    fireEvent.mouseEnter(eligLegendBtn);
    expect(screen.getByText("50%")).toBeInTheDocument();
  });
});
