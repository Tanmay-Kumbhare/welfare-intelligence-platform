import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ArrowUpRight, CheckCircle2, Filter, Search, SlidersHorizontal, X } from "lucide-react";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";
import Card from "../components/ui/Card";
import Input from "../components/ui/Input";
import SectionHeader from "../components/ui/SectionHeader";
import Select from "../components/ui/Select";
import { EmptyState, ErrorState, LoadingState } from "../components/ui/StatusStates";
import { useLanguage } from "../i18n/LanguageContext";
import { useTranslatedSchemes } from "../i18n/useTranslatedData";
import { schemeService } from "../services/api";
import { categoryLabel, valueLabel } from "../utils/ruleFormat";

const INDIAN_STATES = [
  "Andhra Pradesh",
  "Arunachal Pradesh",
  "Assam",
  "Bihar",
  "Chhattisgarh",
  "Goa",
  "Gujarat",
  "Haryana",
  "Himachal Pradesh",
  "Jharkhand",
  "Karnataka",
  "Kerala",
  "Madhya Pradesh",
  "Maharashtra",
  "Manipur",
  "Meghalaya",
  "Mizoram",
  "Nagaland",
  "Odisha",
  "Punjab",
  "Rajasthan",
  "Sikkim",
  "Tamil Nadu",
  "Telangana",
  "Tripura",
  "Uttar Pradesh",
  "Uttarakhand",
  "West Bengal",
  "Andaman and Nicobar Islands",
  "Chandigarh",
  "Dadra and Nagar Haveli and Daman and Diu",
  "Delhi",
  "Jammu and Kashmir",
  "Ladakh",
  "Lakshadweep",
  "Puducherry",
];

const PERSONA_OPTIONS = [
  { value: "FARMER", label: "Farmer / Agriculture" },
  { value: "STUDENT", label: "Student / Youth" },
  { value: "SENIOR", label: "Senior Citizen (60+)" },
  { value: "BUSINESS", label: "Self-Employed / Vendor" },
  { value: "PWD", label: "Person with Disability (PWD)" },
  { value: "GENERAL", label: "General Citizen" },
];

const CATEGORY_OPTIONS = [
  { value: "AGRICULTURE", label: "Agriculture & Rural" },
  { value: "EDUCATION", label: "Education & Scholarships" },
  { value: "HEALTHCARE", label: "Healthcare & Insurance" },
  { value: "HOUSING", label: "Housing & Shelter" },
  { value: "PENSION", label: "Pension & Social Security" },
  { value: "ENERGY", label: "Energy & Utilities" },
  { value: "EMPLOYMENT", label: "Employment & Skilling" },
];

export default function ExplorePage() {
  const { t, language } = useLanguage();
  const [searchParams, setSearchParams] = useSearchParams();

  // Form input state (staged until apply or direct change)
  const [searchInput, setSearchInput] = useState(searchParams.get("q") || "");
  const [persona, setPersona] = useState(searchParams.get("persona") || "");
  const [income, setIncome] = useState(searchParams.get("income") || "");
  const [state, setState] = useState(searchParams.get("state") || "");
  const [age, setAge] = useState(searchParams.get("age") || "");
  const [category, setCategory] = useState(searchParams.get("category") || "");

  // Validation errors
  const [errors, setErrors] = useState({});

  // API & data state
  const [schemes, setSchemes] = useState([]);
  const [status, setStatus] = useState("loading"); // loading | ready | error
  const requestSeqRef = useRef(0);
  const translatedSchemes = useTranslatedSchemes(schemes);

  // Sync state with URL search parameters
  useEffect(() => {
    setSearchInput(searchParams.get("q") || "");
    setPersona(searchParams.get("persona") || "");
    setIncome(searchParams.get("income") || "");
    setState(searchParams.get("state") || "");
    setAge(searchParams.get("age") || "");
    setCategory(searchParams.get("category") || "");
  }, [searchParams]);

  // Validate numeric inputs
  const validateInputs = () => {
    const errs = {};
    if (age !== "") {
      const numAge = Number(age);
      if (Number.isNaN(numAge) || !Number.isInteger(numAge) || numAge < 0 || numAge > 130) {
        errs.age = t("explore.err_age");
      }
    }
    if (income !== "") {
      const numIncome = Number(income);
      if (Number.isNaN(numIncome) || numIncome < 0) {
        errs.income = t("explore.err_income");
      }
    }
    setErrors(errs);
    return Object.keys(errs).length === 0;
  };

  // Fetch schemes from backend with active filters
  const fetchSchemes = useCallback(() => {
    const seq = ++requestSeqRef.current;
    setStatus("loading");

    const params = {};
    const qParam = searchParams.get("q");
    const personaParam = searchParams.get("persona");
    const incomeParam = searchParams.get("income");
    const stateParam = searchParams.get("state");
    const ageParam = searchParams.get("age");
    const catParam = searchParams.get("category");

    // The API searches canonical English fields. Match translated names locally
    // for non-English searches while retaining its other server-side filters.
    if (qParam && language === "en") params.q = qParam;
    if (personaParam) params.persona = personaParam;
    if (incomeParam !== null && incomeParam !== "") params.income = Number(incomeParam);
    if (stateParam) params.state = stateParam;
    if (ageParam !== null && ageParam !== "") params.age = Number(ageParam);
    if (catParam) params.category = catParam;

    schemeService
      .explore(params)
      .then((res) => {
        // Prevent stale responses from overwriting newer requests
        if (seq === requestSeqRef.current) {
          const data = Array.isArray(res.data) ? res.data : [];
          setSchemes(data);
          setStatus("ready");
        }
      })
      .catch((err) => {
        if (seq === requestSeqRef.current) {
          console.error("Explore fetch error:", err);
          setStatus("error");
        }
      });
  }, [language, searchParams]);

  useEffect(() => {
    fetchSchemes();
  }, [fetchSchemes]);

  // Apply button handler
  const handleApplyFilters = (e) => {
    if (e) e.preventDefault();
    if (!validateInputs()) return;

    const newParams = new URLSearchParams();
    if (searchInput.trim()) newParams.set("q", searchInput.trim());
    if (persona) newParams.set("persona", persona);
    if (income !== "") newParams.set("income", income);
    if (state) newParams.set("state", state);
    if (age !== "") newParams.set("age", age);
    if (category) newParams.set("category", category);

    setSearchParams(newParams);
  };

  // Reset / Clear all filters
  const handleClearFilters = () => {
    setSearchInput("");
    setPersona("");
    setIncome("");
    setState("");
    setAge("");
    setCategory("");
    setErrors({});
    setSearchParams(new URLSearchParams());
  };

  // Remove individual active filter
  const removeFilter = (key) => {
    const newParams = new URLSearchParams(searchParams);
    newParams.delete(key);
    setSearchParams(newParams);
  };

  // Computed active filters list for display
  const activeFilters = useMemo(() => {
    const list = [];
    const qVal = searchParams.get("q");
    const pVal = searchParams.get("persona");
    const iVal = searchParams.get("income");
    const sVal = searchParams.get("state");
    const aVal = searchParams.get("age");
    const cVal = searchParams.get("category");

    if (qVal) list.push({ key: "q", label: `${t("explore.filter_search", "Search")}: "${qVal}"` });
    if (pVal) {
      const match = PERSONA_OPTIONS.find((o) => o.value === pVal);
      list.push({ key: "persona", label: `${t("explore.filter_persona", "Persona")}: ${match ? t(`explore.persona.${match.value}`, match.label) : pVal}` });
    }
    if (iVal !== null && iVal !== "") {
      list.push({ key: "income", label: `${t("explore.filter_income", "Income")}: \u2264 \u20b9${Number(iVal).toLocaleString("en-IN")}` });
    }
    if (sVal) list.push({ key: "state", label: `${t("explore.filter_state", "State")}: ${sVal}` });
    if (aVal !== null && aVal !== "") list.push({ key: "age", label: `${t("explore.filter_age", "Age")}: ${aVal} ${t("explore.years_short", "yrs")}` });
    if (cVal) {
      const match = CATEGORY_OPTIONS.find((o) => o.value === cVal);
      list.push({ key: "category", label: `${t("explore.filter_category", "Category")}: ${match ? t(`explore.cat.${match.value}`, match.label) : cVal}` });
    }
    return list;
  }, [searchParams, t]);

  const searchTerm = (searchParams.get("q") || "").trim().toLocaleLowerCase();
  const displaySchemes = useMemo(() => {
    const source = translatedSchemes || schemes;
    if (!searchTerm || language === "en") return source;
    return source.filter((scheme) =>
      [scheme.scheme_name, scheme.canonical_scheme_name]
        .filter(Boolean)
        .some((name) => name.toLocaleLowerCase().includes(searchTerm))
    );
  }, [language, schemes, searchTerm, translatedSchemes]);

  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
      {/* Header */}
      <div className="mb-8">
        <h1 className="text-3xl font-bold tracking-tight text-ink mb-2">{t("explore.title")}</h1>
        <p className="text-ink-soft max-w-3xl leading-relaxed">
          {t("explore.subtitle")}
        </p>
      </div>

      {/* Filter Control Panel */}
      <section aria-label={t("explore.filters_title")} className="bg-canvas-subtle border border-line rounded-lg p-5 mb-8">
        <div className="flex items-center justify-between gap-2 mb-4 pb-3 border-b border-line">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="h-5 w-5 text-accent-ink" aria-hidden="true" />
            <h2 className="text-lg font-semibold text-ink mb-0">{t("explore.filters_title")}</h2>
          </div>
          {activeFilters.length > 0 && (
            <Button
              variant="ghost"
              size="sm"
              onClick={handleClearFilters}
              className="text-xs text-ink-soft hover:text-excl-ink px-2"
            >
              {t("explore.reset_all")}
            </Button>
          )}
        </div>

        <form onSubmit={handleApplyFilters}>
          {/* Search Row */}
          <div className="mb-4">
            <div className="relative">
              <Input
                id="explore-search"
                label={t("explore.search_label")}
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder={t("explore.search_placeholder")}
                type="search"
                className="pl-9"
              />
              <Search
                className="absolute left-3 top-[37px] h-4 w-4 text-ink-soft pointer-events-none"
                aria-hidden="true"
              />
            </div>
          </div>

          {/* 5-Column Filter Grid */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
            {/* 1. Persona */}
            <Select
              id="explore-persona"
              label={t("explore.persona_label")}
              value={persona}
              onChange={(e) => setPersona(e.target.value)}
            >
              <option value="">{t("explore.all_personas")}</option>
              {PERSONA_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {t(`explore.persona.${opt.value}`, opt.label)}
                </option>
              ))}
            </Select>

            {/* 2. Annual Income */}
            <Input
              id="explore-income"
              label={t("explore.income_label")}
              type="text"
              inputMode="numeric"
              value={income}
              onChange={(e) => {
                setIncome(e.target.value);
                if (errors.income) setErrors((prev) => ({ ...prev, income: null }));
              }}
              placeholder={t("explore.income_placeholder")}
              error={errors.income}
            />

            {/* 3. State */}
            <Select
              id="explore-state"
              label={t("explore.state_label")}
              value={state}
              onChange={(e) => setState(e.target.value)}
            >
              <option value="">{t("explore.all_states")}</option>
              {INDIAN_STATES.map((st) => (
                <option key={st} value={st}>
                  {st}
                </option>
              ))}
            </Select>

            {/* 4. Age */}
            <Input
              id="explore-age"
              label={t("explore.age_label")}
              type="text"
              inputMode="numeric"
              value={age}
              onChange={(e) => {
                setAge(e.target.value);
                if (errors.age) setErrors((prev) => ({ ...prev, age: null }));
              }}
              placeholder={t("explore.age_placeholder")}
              error={errors.age}
            />

            {/* 5. Category */}
            <Select
              id="explore-category"
              label={t("explore.category_label")}
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            >
              <option value="">{t("explore.all_categories")}</option>
              {CATEGORY_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {t(`explore.cat.${opt.value}`, opt.label)}
                </option>
              ))}
            </Select>
          </div>

          {/* Action Row */}
          <div className="flex flex-wrap items-center justify-between gap-3 mt-4 pt-3 border-t border-line">
            <span className="text-xs text-ink-soft">
              {t("explore.central_note")}
            </span>
            <div className="flex items-center gap-3">
              <Button type="button" variant="ghost" size="sm" onClick={handleClearFilters}>
                {t("explore.clear")}
              </Button>
              <Button type="submit" variant="primary" size="sm" className="gap-1.5">
                <Filter className="h-4 w-4" aria-hidden="true" />
                {t("explore.apply_filters")}
              </Button>
            </div>
          </div>
        </form>

        {/* Active Filter Indicators */}
        {activeFilters.length > 0 && (
          <div className="mt-4 pt-3 border-t border-line flex flex-wrap items-center gap-2">
            <span className="text-xs font-medium text-ink-soft mr-1">{t("explore.active_filters")}</span>
            {activeFilters.map((f) => (
              <span
                key={f.key}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs bg-white text-ink border border-line shadow-2xs"
              >
                {f.label}
                <button
                  type="button"
                  onClick={() => removeFilter(f.key)}
                  className="text-ink-soft hover:text-excl-ink focus:outline-none"
                  aria-label={t("explore.remove_filter", "Remove filter {filter}", { filter: f.label })}
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              </span>
            ))}
          </div>
        )}
      </section>

      {/* Results Header */}
      <SectionHeader
        title={t("explore.discovered_schemes")}
        count={status === "ready" ? displaySchemes.length : undefined}
      />

      {/* Loading State */}
      {status === "loading" && <LoadingState label={t("explore.filtering")} />}

      {/* Error State */}
      {status === "error" && (
        <ErrorState
          title={t("schemes.error_title")}
          message={t("explore.error_msg")}
          onRetry={fetchSchemes}
        />
      )}

      {/* Empty State */}
      {status === "ready" && displaySchemes.length === 0 && (
        <EmptyState
          title={t("explore.empty_title")}
          message={t("explore.empty_msg")}
          action={
            <Button variant="secondary" size="sm" onClick={handleClearFilters}>
              {t("explore.reset_all_filters")}
            </Button>
          }
        />
      )}

      {/* Scheme Cards Grid */}
      {status === "ready" && displaySchemes.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {displaySchemes.map((scheme) => {
            const personaLabel = scheme.target_persona
              ? valueLabel(scheme.target_persona, t)
              : t("val_label.GENERAL", "General");
            const categoryDisplay = categoryLabel(scheme.scheme_category, t);

            return (
              <Card
                key={scheme.scheme_id}
                className="flex flex-col h-full hover:border-accent-ink/40 transition-colors duration-150"
              >
                {/* Badges Bar */}
                <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge variant="neutral">{categoryDisplay}</Badge>
                    <Badge variant="neutral" className="text-xs">
                      {personaLabel}
                    </Badge>
                  </div>
                  <Badge variant={scheme.status === "ACTIVE" ? "ok" : "excl"}>
                    {t(`status.${scheme.status}`, scheme.status)}
                  </Badge>
                </div>

                {/* Scheme Title */}
                <h2 className="text-xl font-bold text-ink mb-1.5 leading-snug">
                  <Link
                    to={`/schemes/${scheme.scheme_id}`}
                    className="hover:text-accent-ink focus:outline-none focus:underline"
                  >
                    {scheme.scheme_name}
                  </Link>
                </h2>

                {/* Department / Ministry */}
                {scheme.department_name && (
                  <p className="text-xs font-medium text-ink-soft mb-3">
                    {scheme.department_name}
                  </p>
                )}

                {/* Benefit Summary */}
                {scheme.benefit_description && (
                  <div className="bg-canvas-subtle p-3 rounded-sm border border-line/60 mb-3 text-sm text-ink leading-relaxed">
                    <span className="font-semibold text-xs block text-ink-soft uppercase tracking-wider mb-0.5">
                      {t("explore.direct_benefit")}
                    </span>
                    {scheme.benefit_description}
                  </div>
                )}

                {/* Description */}
                {scheme.description && (
                  <p className="text-sm text-ink-soft mb-4 line-clamp-3 leading-relaxed">
                    {scheme.description}
                  </p>
                )}

                {/* Card Action Footer */}
                <div className="mt-auto pt-4 border-t border-line flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-3">
                    <Link
                      to={`/schemes/${scheme.scheme_id}`}
                      className="text-sm font-semibold text-accent-ink hover:underline"
                    >
                      {t("home.view_details")}
                    </Link>
                    {scheme.official_source_url && (
                      <a
                        href={scheme.official_source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-xs text-ink-soft hover:text-ink inline-flex items-center gap-1"
                      >
                        {t("explore.official_portal")} <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                      </a>
                    )}
                  </div>

                  <Link to={`/check-eligibility?scheme_id=${scheme.scheme_id}`}>
                    <Button variant="secondary" size="sm" className="gap-1 text-xs">
                      <CheckCircle2 className="h-3.5 w-3.5 text-accent-ink" aria-hidden="true" />
                      {t("explore.check_eligibility")}
                    </Button>
                  </Link>
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
