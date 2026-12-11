import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Header from "../../components/layout/Header";
import LanguageSelector from "../../components/layout/LanguageSelector";
import { clearAuth, saveToken, saveUser } from "../../services/auth";
import { translationService } from "../../services/api";
import { DEFAULT_UI_CATALOG, UI_CATALOG_KEYS } from "../defaultCatalog";
import { LanguageProvider, useLanguage } from "../LanguageContext";
import { LANGUAGE_STORAGE_KEY, SUPPORTED_LANGUAGES } from "../languages";
import { useTranslatedForm, useTranslatedSchemes } from "../useTranslatedData";
import fs from "node:fs";
import path from "node:path";

vi.mock("../../services/api", async () => {
  const actual = await vi.importActual("../../services/api");
  return {
    ...actual,
    authService: {
      ...actual.authService,
      logout: vi.fn().mockResolvedValue({}),
    },
    translationService: {
      getLanguages: vi.fn(),
      resolve: vi.fn(),
    },
  };
});

function TestLanguageProvider(props) {
  return <LanguageProvider preferStaticBundles={false} {...props} />;
}

function NavigationHarness() {
  const navigate = useNavigate();
  const { language, direction, t, translatePublicSchemes } = useLanguage();

  return (
    <div>
      <Header />
      <div data-testid="lang-state">{`${language}:${direction}`}</div>
      <div data-testid="nav-sample">{t("nav.schemes")}</div>
      <button type="button" onClick={() => navigate("/schemes")}>
        Go Schemes
      </button>
      <button type="button" onClick={() => navigate("/help")}>
        Go Help
      </button>
      <button
        type="button"
        onClick={() => translatePublicSchemes({ schemeIds: ["00000000-0000-0000-0000-000000000001"] })}
      >
        Translate Scheme
      </button>
      <Routes>
        <Route path="/" element={<div>Home Route</div>} />
        <Route path="/schemes" element={<div>Schemes Route</div>} />
        <Route path="/help" element={<div>Help Route</div>} />
      </Routes>
    </div>
  );
}

describe("Multilingual Foundation", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.lang = "en";
    document.documentElement.dir = "ltr";
    vi.clearAllMocks();
    translationService.resolve.mockImplementation(async ({ target_lang, keys = [] }) => {
      const translations = {};
      for (const k of keys) {
        translations[k] = `${target_lang.toUpperCase()}:${k}`;
      }
      if (keys.includes("nav.schemes") && target_lang === "hi") {
        translations["nav.schemes"] = "योजनाएं";
      }
      return {
        data: {
          target_lang,
          direction: target_lang === "ur" ? "rtl" : "ltr",
          provider: "google_cloud",
          fallback_used: false,
          fallback_reason: null,
          cache_hits: 0,
          cache_misses: keys.length,
          translations,
          schemes: {},
          form: null,
        },
      };
    });
  });

  afterEach(() => {
    window.localStorage.clear();
  });

  it("exposes all 13 required languages in the global selector", () => {
    render(
      <MemoryRouter>
        <LanguageProvider>
          <LanguageSelector />
        </LanguageProvider>
      </MemoryRouter>
    );

    const select = screen.getByLabelText("Select language");
    const options = Array.from(select.querySelectorAll("option")).map((o) => o.value);
    expect(options).toHaveLength(13);
    expect(options).toEqual(SUPPORTED_LANGUAGES.map((l) => l.code));
    expect(options).toEqual([
      "en", "hi", "mr", "gu", "bn", "as", "kn", "ml", "or", "pa", "ta", "te", "ur",
    ]);
  });

  it("supports Urdu RTL and restores LTR for other languages", async () => {
    render(
      <MemoryRouter>
        <TestLanguageProvider>
          <NavigationHarness />
        </TestLanguageProvider>
      </MemoryRouter>
    );

    const select = screen.getByLabelText("Select language");
    fireEvent.change(select, { target: { value: "ur" } });

    await waitFor(() => {
      expect(document.documentElement.lang).toBe("ur");
      expect(document.documentElement.dir).toBe("rtl");
      expect(screen.getByTestId("lang-state")).toHaveTextContent("ur:rtl");
    });

    fireEvent.change(select, { target: { value: "hi" } });
    await waitFor(() => {
      expect(document.documentElement.lang).toBe("hi");
      expect(document.documentElement.dir).toBe("ltr");
      expect(screen.getByTestId("nav-sample")).toHaveTextContent("योजनाएं");
    });
  });

  it("persists selected language across navigation, login/logout, and remount (refresh)", async () => {
    const { unmount } = render(
      <MemoryRouter initialEntries={["/"]}>
        <TestLanguageProvider>
          <NavigationHarness />
        </TestLanguageProvider>
      </MemoryRouter>
    );

    const select = screen.getByLabelText("Select language");
    fireEvent.change(select, { target: { value: "mr" } });

    await waitFor(() => {
      expect(window.localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("mr");
    });

    // Survives route changes
    fireEvent.click(screen.getByText("Go Schemes"));
    expect(screen.getByText("Schemes Route")).toBeInTheDocument();
    expect(screen.getByRole("combobox")).toHaveValue("mr");

    fireEvent.click(screen.getByText("Go Help"));
    expect(screen.getByText("Help Route")).toBeInTheDocument();
    expect(screen.getByRole("combobox")).toHaveValue("mr");

    // Survives login and logout (clearAuth)
    act(() => {
      saveToken("tok_123");
      saveUser({ user_id: "u1", email: "citizen@example.com", roles: ["CITIZEN"] });
      clearAuth();
    });
    expect(window.localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("mr");
    expect(screen.getByRole("combobox")).toHaveValue("mr");

    // Survives simulated page refresh (unmount + fresh mount)
    unmount();
    render(
      <MemoryRouter initialEntries={["/"]}>
        <TestLanguageProvider>
          <NavigationHarness />
        </TestLanguageProvider>
      </MemoryRouter>
    );
    expect(screen.getByRole("combobox")).toHaveValue("mr");
    expect(document.documentElement.lang).toBe("mr");
  });

  it("falls back safely to English when backend translation fails", async () => {
    translationService.resolve.mockRejectedValue(new Error("Network offline"));

    render(
      <MemoryRouter>
        <TestLanguageProvider>
          <NavigationHarness />
        </TestLanguageProvider>
      </MemoryRouter>
    );

    fireEvent.change(screen.getByLabelText("Select language"), { target: { value: "gu" } });

    await waitFor(() => {
      expect(translationService.resolve).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByTestId("nav-sample")).toHaveTextContent("Schemes");
  });

  it("never transmits citizen PII or arbitrary texts in translation requests", async () => {
    saveUser({ user_id: "u-pii", email: "secret.citizen@example.com", roles: ["CITIZEN"] });

    render(
      <MemoryRouter>
        <TestLanguageProvider>
          <NavigationHarness />
        </TestLanguageProvider>
      </MemoryRouter>
    );

    fireEvent.change(screen.getByLabelText("Select language"), { target: { value: "bn" } });
    await waitFor(() => expect(translationService.resolve).toHaveBeenCalled());

    fireEvent.click(screen.getByText("Translate Scheme"));
    await waitFor(() => expect(translationService.resolve).toHaveBeenCalledTimes(2));

    for (const [payload] of translationService.resolve.mock.calls) {
      const serialized = JSON.stringify(payload);
      expect(serialized).not.toContain("secret.citizen@example.com");
      expect(serialized).not.toContain("u-pii");
      expect(payload).not.toHaveProperty("texts");
      expect(payload).not.toHaveProperty("q");
    }
  });

  it("ignores stale responses during rapid language switching and keeps private interpolation local", async () => {
    let resolveSlowHi;
    const slowHiPromise = new Promise((res) => {
      resolveSlowHi = res;
    });

    translationService.resolve.mockImplementation(({ target_lang, keys = [] }) => {
      if (target_lang === "hi") return slowHiPromise;
      const translations = {};
      for (const k of keys) translations[k] = `${target_lang.toUpperCase()}:${k}`;
      if (keys.includes("dash.welcome_back")) {
        translations["dash.welcome_back"] = "TA_WELCOME {name}";
      }
      return Promise.resolve({
        data: {
          target_lang,
          direction: "ltr",
          provider: "google_cloud",
          fallback_used: false,
          fallback_reason: null,
          cache_hits: 0,
          cache_misses: keys.length,
          translations,
          schemes: {},
          form: null,
        },
      });
    });

    function WelcomeHarness() {
      const { t, setLanguage, language } = useLanguage();
      return (
        <div>
          <span data-testid="active-lang">{language}</span>
          <span data-testid="greeting">{t("dash.welcome_back", { name: "Aarav Sharma" })}</span>
          <button type="button" onClick={() => setLanguage("hi")}>Pick HI</button>
          <button type="button" onClick={() => setLanguage("ta")}>Pick TA</button>
        </div>
      );
    }

    render(
      <MemoryRouter>
        <TestLanguageProvider>
          <WelcomeHarness />
        </TestLanguageProvider>
      </MemoryRouter>
    );

    fireEvent.click(screen.getByText("Pick HI"));
    fireEvent.click(screen.getByText("Pick TA"));

    await waitFor(() => {
      expect(screen.getByTestId("greeting")).toHaveTextContent("TA_WELCOME Aarav Sharma");
    });

    // Resolve slow Hindi response AFTER Tamil succeeded; Tamil UI must NOT be overwritten
    await act(async () => {
      resolveSlowHi({
        data: {
          target_lang: "hi",
          direction: "ltr",
          provider: "google_cloud",
          fallback_used: false,
          fallback_reason: null,
          translations: { "dash.welcome_back": "STALE_HI {name}" },
          schemes: {},
          form: null,
        },
      });
    });

    expect(screen.getByTestId("active-lang")).toHaveTextContent("ta");
    expect(screen.getByTestId("greeting")).toHaveTextContent("TA_WELCOME Aarav Sharma");

    for (const [payload] of translationService.resolve.mock.calls) {
      expect(JSON.stringify(payload)).not.toContain("Aarav Sharma");
    }
  });

  it("translates dynamic public schemes and forms while preserving canonical fields", async () => {
    const schemeId = "11111111-1111-1111-1111-111111111111";
    const sampleSchemes = [
      {
        scheme_id: schemeId,
        scheme_name: "Post Matric Scholarship",
        department_name: "Social Justice Dept",
        scheme_category: "EDUCATION",
        target_persona: "STUDENT",
        status: "ACTIVE",
        description: "Scholarship for students",
        benefit_description: "Tuition fee reimbursement",
      },
    ];
    const sampleForm = {
      form_code: "GENERAL_CITIZEN_PROFILE",
      form_name: "Citizen Intake Form",
      description: "Core questionnaire",
      sections: [
        {
          section_id: "s1",
          section_name: "Education",
          description: "Academic background",
          questions: [
            {
              question_id: "q1",
              question_code: "EDU_LEVEL",
              profile_field: "education_level",
              question_text: "Highest qualification?",
              options: [{ option_id: "o1", option_code: "GRADUATE", option_label: "Graduate" }],
            },
          ],
        },
      ],
    };

    translationService.resolve.mockImplementation(async ({ target_lang, scheme_ids, form_code }) => ({
      data: {
        target_lang,
        direction: "ltr",
        provider: "google_cloud",
        fallback_used: false,
        fallback_reason: null,
        translations: {},
        schemes: scheme_ids?.length
          ? {
              [schemeId]: {
                scheme_name: "पोस्ट मैट्रिक छात्रवृत्ति",
                department_name: "सामाजिक न्याय विभाग",
                benefit_description: "शिक्षण शुल्क प्रतिपूर्ति",
              },
            }
          : {},
        form: form_code
          ? {
              form_code,
              form_name: "नागरिक प्रोफ़ाइल प्रपत्र",
              sections: [
                {
                  section_id: "s1",
                  section_name: "शिक्षा",
                  questions: [
                    {
                      question_id: "q1",
                      question_text: "उच्चतम योग्यता?",
                      options: [{ option_id: "o1", option_label: "स्नातक" }],
                    },
                  ],
                },
              ],
            }
          : null,
      },
    }));

    function DynamicDataHarness() {
      const { setLanguage } = useLanguage();
      const translatedSchemes = useTranslatedSchemes(sampleSchemes);
      const translatedForm = useTranslatedForm(sampleForm);
      return (
        <div>
          <button type="button" onClick={() => setLanguage("hi")}>Switch HI</button>
          <span data-testid="scheme-name">{translatedSchemes[0].scheme_name}</span>
          <span data-testid="canonical-scheme-name">{translatedSchemes[0].canonical_scheme_name}</span>
          <span data-testid="scheme-cat">{translatedSchemes[0].scheme_category}</span>
          <span data-testid="form-q">{translatedForm.sections[0].questions[0].question_text}</span>
          <span data-testid="form-opt-code">{translatedForm.sections[0].questions[0].options[0].option_code}</span>
          <span data-testid="form-opt-label">{translatedForm.sections[0].questions[0].options[0].option_label}</span>
        </div>
      );
    }

    render(
      <MemoryRouter>
        <TestLanguageProvider>
          <DynamicDataHarness />
        </TestLanguageProvider>
      </MemoryRouter>
    );

    fireEvent.click(screen.getByText("Switch HI"));

    await waitFor(() => {
      expect(screen.getByTestId("scheme-name")).toHaveTextContent("पोस्ट मैट्रिक छात्रवृत्ति");
      expect(screen.getByTestId("form-q")).toHaveTextContent("उच्चतम योग्यता?");
      expect(screen.getByTestId("form-opt-label")).toHaveTextContent("स्नातक");
    });

    // Canonical enums/codes must never be translated
    expect(screen.getByTestId("canonical-scheme-name")).toHaveTextContent("Post Matric Scholarship");
    expect(screen.getByTestId("scheme-cat")).toHaveTextContent("EDUCATION");
    expect(screen.getByTestId("form-opt-code")).toHaveTextContent("GRADUATE");
  });

  it("invalidates stale localStorage catalog cache when UI_CATALOG_VERSION differs", async () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "hi");
    window.localStorage.setItem(
      "vidyasetu.i18n_cache.hi",
      JSON.stringify({
        version: "v2-stale-old-version",
        expiresAt: Date.now() + 60_000,
        data: { "nav.schemes": "STALE_VALUE" },
      })
    );

    render(
      <MemoryRouter>
        <TestLanguageProvider>
          <NavigationHarness />
        </TestLanguageProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(translationService.resolve).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId("nav-sample")).toHaveTextContent("योजनाएं");
    });
  });

  it("translates UI and seeded schemes from lazy static JSON bundles with zero backend calls", async () => {
    const schemeId = "22222222-2222-2222-2222-222222222222";
    const seededSchemes = [
      {
        scheme_id: schemeId,
        scheme_name: "PM Kisan Samman Nidhi (PM-KISAN)",
        department_name: "Ministry of Agriculture & Farmers Welfare",
        scheme_category: "AGRICULTURE",
        target_persona: "FARMER",
        status: "ACTIVE",
      },
    ];

    function StaticHarness() {
      const { t, setLanguage } = useLanguage();
      const translatedSchemes = useTranslatedSchemes(seededSchemes);
      return (
        <div>
          <button type="button" onClick={() => setLanguage("hi")}>Load HI Static</button>
          <span data-testid="hero-title">{t("home.hero_title")}</span>
          <span data-testid="seeded-scheme">{translatedSchemes[0].scheme_name}</span>
        </div>
      );
    }

    render(
      <MemoryRouter>
        <LanguageProvider>
          <StaticHarness />
        </LanguageProvider>
      </MemoryRouter>
    );

    fireEvent.click(screen.getByText("Load HI Static"));

    await waitFor(() => {
      expect(screen.getByTestId("hero-title")).toHaveTextContent(
        "जानें कौन-सी सरकारी योजनाएँ आपके लिए हैं।"
      );
      expect(screen.getByTestId("seeded-scheme")).not.toHaveTextContent(
        "PM Kisan Samman Nidhi (PM-KISAN)"
      );
    });
    expect(translationService.resolve).not.toHaveBeenCalled();
  });

  it("ships valid lazy JSON locale bundles with full UI key parity and intact placeholders", () => {
    const localesDir = path.resolve(__dirname, "..", "locales");
    const nonEnglishCodes = SUPPORTED_LANGUAGES.map((l) => l.code).filter((c) => c !== "en");
    for (const code of nonEnglishCodes) {
      const bundlePath = path.join(localesDir, `${code}.json`);
      expect(fs.existsSync(bundlePath), `Missing bundle ${code}.json`).toBe(true);
      const parsed = JSON.parse(fs.readFileSync(bundlePath, "utf-8"));
      expect(parsed.lang).toBe(code);
      for (const key of UI_CATALOG_KEYS) {
        expect(typeof parsed.ui?.[key]).toBe("string");
        expect(parsed.ui[key].length).toBeGreaterThan(0);
        const placeholders = DEFAULT_UI_CATALOG[key].match(/\{[a-zA-Z0-9_]+\}/g) || [];
        for (const token of placeholders) {
          expect(parsed.ui[key]).toContain(token);
        }
      }
    }
  });
});
