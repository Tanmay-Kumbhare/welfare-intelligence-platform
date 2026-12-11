import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { BrowserRouter, MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { schemeService } from "../../services/api";
import * as LanguageContext from "../../i18n/LanguageContext";
import ExplorePage from "../ExplorePage";

// Mock schemeService
vi.mock("../../services/api", () => ({
  schemeService: {
    explore: vi.fn(),
    getAll: vi.fn(),
    get: vi.fn(),
  },
  __esModule: true,
  default: {
    get: vi.fn(),
  },
}));

const MOCK_SCHEMES = [
  {
    scheme_id: "sch-1111-1111",
    scheme_name: "PM Kisan Samman Nidhi",
    department_name: "Ministry of Agriculture & Farmers Welfare",
    scheme_category: "AGRICULTURE",
    target_persona: "FARMER",
    description: "Income support scheme for farmer families.",
    benefit_description: "Rs.6,000 per year directly to DBT bank account.",
    status: "ACTIVE",
    official_source_url: "https://pmkisan.gov.in",
    application_url: "https://pmkisan.gov.in/register",
  },
  {
    scheme_id: "sch-2222-2222",
    scheme_name: "NSP Post-Matric Scholarship",
    department_name: "Ministry of Social Justice",
    scheme_category: "EDUCATION",
    target_persona: "STUDENT",
    description: "Financial assistance for post-matriculation courses.",
    benefit_description: "Full tuition fee waiver and maintenance allowance.",
    status: "ACTIVE",
    official_source_url: "https://scholarships.gov.in",
    application_url: "https://scholarships.gov.in/apply",
  },
  {
    scheme_id: "sch-3333-3333",
    scheme_name: "National Old Age Pension Scheme",
    department_name: "Ministry of Rural Development",
    scheme_category: "PENSION",
    target_persona: "SENIOR",
    description: "Monthly pension support for senior citizens aged 60 and above.",
    benefit_description: "Rs.500 per month pension deposit.",
    status: "ACTIVE",
    official_source_url: "https://nsap.nic.in",
    application_url: null,
  },
];

describe("ExplorePage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
    schemeService.explore.mockResolvedValue({
      data: MOCK_SCHEMES,
      status: 200,
    });
  });

  const renderPage = (initialEntries = ["/explore"]) => {
    return render(
      <MemoryRouter initialEntries={initialEntries}>
        <ExplorePage />
      </MemoryRouter>
    );
  };

  it("renders page heading, description, filter controls and scheme cards", async () => {
    renderPage();

    expect(screen.getByRole("heading", { name: /explore schemes/i })).toBeInTheDocument();
    expect(screen.getByText(/discover central and state government schemes/i)).toBeInTheDocument();

    // Verify filter inputs
    expect(screen.getByLabelText(/search keywords/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/target persona/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/annual income/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/state \/ domicile/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/applicant age/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/scheme category/i)).toBeInTheDocument();

    // Wait for cards to populate
    await waitFor(() => {
      expect(screen.getByText("PM Kisan Samman Nidhi")).toBeInTheDocument();
      expect(screen.getByText("NSP Post-Matric Scholarship")).toBeInTheDocument();
      expect(screen.getByText("National Old Age Pension Scheme")).toBeInTheDocument();
    });
  });

  it("matches translated and canonical scheme names for non-English searches", async () => {
    vi.spyOn(LanguageContext, "useLanguage").mockReturnValue({
      language: "hi",
      t: (key, fallback) => {
        if (key === "state.Maharashtra") return "महाराष्ट्र";
        return typeof fallback === "string" ? fallback : key;
      },
      schemeTranslations: {
        "sch-1111-1111": { scheme_name: "पीएम किसान सम्मान निधि" },
      },
      translatePublicSchemes: vi.fn(),
    });

    const translatedView = renderPage(["/explore?q=किसान&state=Maharashtra"]);
    await waitFor(() => {
      expect(screen.getByText("पीएम किसान सम्मान निधि")).toBeInTheDocument();
      expect(screen.queryByText("NSP Post-Matric Scholarship")).not.toBeInTheDocument();
    });
    expect(screen.getByRole("option", { name: "महाराष्ट्र" })).toHaveValue("Maharashtra");
    expect(screen.getByText("State: महाराष्ट्र")).toBeInTheDocument();
    expect(schemeService.explore).toHaveBeenCalledWith({ state: "Maharashtra" });

    translatedView.unmount();
    schemeService.explore.mockClear();
    renderPage(["/explore?q=PM%20Kisan"]);
    await waitFor(() => expect(screen.getByText("पीएम किसान सम्मान निधि")).toBeInTheDocument());
    expect(schemeService.explore).toHaveBeenCalledWith({});
  });

  it("dispatches API request with correct query parameters when filters applied", async () => {
    renderPage();

    await waitFor(() => {
      expect(screen.getByText("PM Kisan Samman Nidhi")).toBeInTheDocument();
    });

    // Enter search keyword
    fireEvent.change(screen.getByLabelText(/search keywords/i), { target: { value: "kisan" } });

    // Select persona
    fireEvent.change(screen.getByLabelText(/target persona/i), { target: { value: "FARMER" } });

    // Enter income
    fireEvent.change(screen.getByLabelText(/annual income/i), { target: { value: "180000" } });

    // Select state
    fireEvent.change(screen.getByLabelText(/state \/ domicile/i), { target: { value: "Maharashtra" } });

    // Enter age
    fireEvent.change(screen.getByLabelText(/applicant age/i), { target: { value: "32" } });

    // Select category
    fireEvent.change(screen.getByLabelText(/scheme category/i), { target: { value: "AGRICULTURE" } });

    // Click Apply Filters
    fireEvent.click(screen.getByRole("button", { name: /apply filters/i }));

    await waitFor(() => {
      expect(schemeService.explore).toHaveBeenCalledWith(
        expect.objectContaining({
          q: "kisan",
          persona: "FARMER",
          income: 180000,
          state: "Maharashtra",
          age: 32,
          category: "AGRICULTURE",
        })
      );
    });
  });

  it("displays active filter badges and allows removing individual filters", async () => {
    renderPage(["/explore?persona=STUDENT&category=EDUCATION"]);

    await waitFor(() => {
      expect(screen.getByText(/Persona: Student \/ Youth/i)).toBeInTheDocument();
      expect(screen.getByText(/Category: Education & Scholarships/i)).toBeInTheDocument();
    });

    // Remove the persona filter badge
    const removePersonaBtn = screen.getByRole("button", { name: /remove filter persona/i });
    fireEvent.click(removePersonaBtn);

    await waitFor(() => {
      expect(schemeService.explore).toHaveBeenCalledWith(
        expect.objectContaining({
          category: "EDUCATION",
        })
      );
    });
  });

  it("clears all filters when 'Clear' or 'Reset all' is clicked", async () => {
    renderPage(["/explore?q=pension&persona=SENIOR&age=65"]);

    await waitFor(() => {
      expect(screen.getByText(/Search: "pension"/i)).toBeInTheDocument();
    });

    // Click Clear button
    const clearBtn = screen.getByRole("button", { name: /^clear$/i });
    fireEvent.click(clearBtn);

    await waitFor(() => {
      expect(schemeService.explore).toHaveBeenCalledWith({});
    });
  });

  it("validates age and income inputs and shows error messages", async () => {
    renderPage();

    await waitFor(() => {
      expect(screen.getByText("PM Kisan Samman Nidhi")).toBeInTheDocument();
    });

    // Invalid negative age
    fireEvent.change(screen.getByLabelText(/applicant age/i), { target: { value: "-10" } });
    fireEvent.click(screen.getByRole("button", { name: /apply filters/i }));

    expect(screen.getByText(/age must be an integer between 0 and 130/i)).toBeInTheDocument();

    // Invalid negative income
    fireEvent.change(screen.getByLabelText(/applicant age/i), { target: { value: "25" } });
    fireEvent.change(screen.getByLabelText(/annual income/i), { target: { value: "-500" } });
    fireEvent.click(screen.getByRole("button", { name: /apply filters/i }));

    expect(screen.getByText(/income must be a valid positive amount/i)).toBeInTheDocument();
  });

  it("shows empty state when no schemes match", async () => {
    schemeService.explore.mockResolvedValueOnce({
      data: [],
      status: 200,
    });

    renderPage(["/explore?q=nonexistent"]);

    await waitFor(() => {
      expect(screen.getByText(/no schemes match your selected criteria/i)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /reset all filters/i })).toBeInTheDocument();
    });
  });

  it("shows error state when API fails and retries upon clicking Retry", async () => {
    schemeService.explore.mockRejectedValueOnce(new Error("Network Error"));

    renderPage();

    await waitFor(() => {
      expect(screen.getByText(/unable to load schemes/i)).toBeInTheDocument();
    });

    // Mock successful retry
    schemeService.explore.mockResolvedValueOnce({
      data: MOCK_SCHEMES,
      status: 200,
    });

    const retryBtn = screen.getByRole("button", { name: /try again/i });
    fireEvent.click(retryBtn);

    await waitFor(() => {
      expect(screen.getByText("PM Kisan Samman Nidhi")).toBeInTheDocument();
    });
  });

  it("renders scheme card details, external links, and check eligibility actions", async () => {
    renderPage();

    await waitFor(() => {
      expect(screen.getByText("PM Kisan Samman Nidhi")).toBeInTheDocument();
    });

    // Check detail navigation link
    const detailLinks = screen.getAllByRole("link", { name: /view details/i });
    expect(detailLinks[0]).toHaveAttribute("href", "/schemes/sch-1111-1111");

    // Check eligibility action link
    const checkBtns = screen.getAllByRole("button", { name: /check eligibility/i });
    expect(checkBtns[0].closest("a")).toHaveAttribute("href", "/check-eligibility?scheme_id=sch-1111-1111");
  });

  it("paginates results to 12 schemes per page with Previous/Next controls", async () => {
    const manySchemes = Array.from({ length: 15 }, (_, idx) => ({
      scheme_id: `sch-p-${idx + 1}`,
      scheme_name: `Scheme Item ${idx + 1}`,
      department_name: "Ministry of Welfare",
      scheme_category: "EDUCATION",
      target_persona: "STUDENT",
      benefit_description: `Benefit ${idx + 1}`,
      status: "ACTIVE",
    }));
    schemeService.explore.mockResolvedValueOnce({ data: manySchemes, status: 200 });

    renderPage();

    await waitFor(() => {
      expect(screen.getByText(/showing 1–12 of 15 schemes/i)).toBeInTheDocument();
      expect(screen.getByText("Scheme Item 1")).toBeInTheDocument();
      expect(screen.queryByText("Scheme Item 13")).not.toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /next/i }));
    expect(screen.getByText(/showing 13–15 of 15 schemes/i)).toBeInTheDocument();
    expect(screen.getByText("Scheme Item 13")).toBeInTheDocument();
  });

  it("supports quick category chips, sorting, and relevant factor lens filtering", async () => {
    schemeService.get.mockImplementation((id) => {
      if (id === "sch-2222-2222") {
        return Promise.resolve({
          data: {
            scheme_id: id,
            rule_groups: [
              {
                rules: [
                  { parameter_name: "disability_status", required_value: "PHYSICALLY_DISABLED" },
                ],
              },
            ],
          },
        });
      }
      return Promise.resolve({ data: { scheme_id: id, rule_groups: [] } });
    });

    renderPage(["/explore?discovery=disability_status"]);

    await waitFor(() => {
      expect(screen.getByText("NSP Post-Matric Scholarship")).toBeInTheDocument();
      expect(screen.queryByText("PM Kisan Samman Nidhi")).not.toBeInTheDocument();
    });

    // Clear and test sorting A-Z
    fireEvent.click(screen.getByRole("button", { name: /^reset all$/i }));
    await waitFor(() => {
      expect(screen.getByText("PM Kisan Samman Nidhi")).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/sort by/i), { target: { value: "name" } });
    await waitFor(() => {
      const cardTitles = screen
        .getAllByRole("heading", { level: 2 })
        .map((el) => el.textContent)
        .filter((text) => text !== "Search & Filter Criteria" && !text.startsWith("Discovered Schemes"));
      expect(cardTitles).toEqual([
        "National Old Age Pension Scheme",
        "NSP Post-Matric Scholarship",
        "PM Kisan Samman Nidhi",
      ]);
    });

    // Test quick category chip synchronization
    fireEvent.click(screen.getByRole("button", { name: /education & scholarships/i }));
    expect(screen.getByLabelText(/scheme category/i)).toHaveValue("EDUCATION");
    await waitFor(() => {
      expect(schemeService.explore).toHaveBeenCalledWith({ category: "EDUCATION" });
    });
  });
});
