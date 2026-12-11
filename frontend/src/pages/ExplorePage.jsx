import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { CheckCircle2, ChevronLeft, ChevronRight, Filter, Search, SlidersHorizontal, X } from "lucide-react";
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
import { getSchemeArtwork } from "../utils/schemeArtwork";
import { DISCOVERY_FILTERS, matchesDiscoveryFilter } from "../utils/schemeInsights";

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

const PAGE_SIZE = 12;
const LENS_OPTIONS = DISCOVERY_FILTERS.filter((f) => f.kind === "lens");
const LENS_LABEL_KEYS = {
  employment_status: "ctype.worker",
  gender: "ctype.women",
  disability_status: "ctype.pwd",
  social_category: "ctype.tribal",
  area_type: "ctype.rural",
};
const PERSONA_CODES = new Set(PERSONA_OPTIONS.map((o) => o.value));
const LENS_CODES = new Set(LENS_OPTIONS.map((f) => f.value));

function readInitialDiscovery(params) {
  const discovery = params.get("discovery") || "";
  const persona = params.get("persona") || (PERSONA_CODES.has(discovery) ? discovery : "");
  const lens = params.get("lens") || (LENS_CODES.has(discovery) ? discovery : "");
  return { persona, lens };
}

export default function ExplorePage() {
  const { t, language } = useLanguage();
  const [searchParams, setSearchParams] = useSearchParams();
  const initialDisc = readInitialDiscovery(searchParams);

  // Form input state (staged until apply or direct change)
  const [searchInput, setSearchInput] = useState(searchParams.get("q") || searchParams.get("search") || "");
  const [persona, setPersona] = useState(initialDisc.persona);
  const [lens, setLens] = useState(initialDisc.lens);
  const [income, setIncome] = useState(searchParams.get("income") || "");
  const [state, setState] = useState(searchParams.get("state") || "");
  const [age, setAge] = useState(searchParams.get("age") || "");
  const [category, setCategory] = useState(searchParams.get("category") || "");
  const [sort, setSort] = useState(searchParams.get("sort") || "");

  // Validation, pagination & mobile filter visibility
  const [errors, setErrors] = useState({});
  const [currentPage, setCurrentPage] = useState(1);
  const [mobileFiltersOpen, setMobileFiltersOpen] = useState(false);

  // API & data state
  const [schemes, setSchemes] = useState([]);
  const [datasetSchemes, setDatasetSchemes] = useState(null);
  const [detailsMap, setDetailsMap] = useState({});
  const [status, setStatus] = useState("loading"); // loading | ready | error
  const requestSeqRef = useRef(0);
  const nonQCacheRef = useRef(new Map());
  const translatedSchemes = useTranslatedSchemes(datasetSchemes || schemes);

  // Sync state with URL search parameters
  useEffect(() => {
    const disc = readInitialDiscovery(searchParams);
    setSearchInput(searchParams.get("q") || searchParams.get("search") || "");
    setPersona(disc.persona);
    setLens(disc.lens);
    setIncome(searchParams.get("income") || "");
    setState(searchParams.get("state") || "");
    setAge(searchParams.get("age") || "");
    setCategory(searchParams.get("category") || "");
    setSort(searchParams.get("sort") || "");
    setCurrentPage(1);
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
    const disc = readInitialDiscovery(searchParams);
    const qParam = searchParams.get("q") || searchParams.get("search");
    const personaParam = disc.persona;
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
          if (!qParam) {
            const nonQKey = JSON.stringify(params);
            nonQCacheRef.current.set(nonQKey, data);
            setDatasetSchemes(data);
          } else {
            const nonQParams = { ...params };
            delete nonQParams.q;
            const nonQKey = JSON.stringify(nonQParams);
            const cachedNonQ = nonQCacheRef.current.get(nonQKey);
            if (cachedNonQ) {
              setDatasetSchemes(cachedNonQ);
            } else {
              schemeService
                .explore(nonQParams)
                .then((fullRes) => {
                  const fullData = Array.isArray(fullRes.data) ? fullRes.data : data;
                  nonQCacheRef.current.set(nonQKey, fullData);
                  if (seq === requestSeqRef.current) {
                    setDatasetSchemes(fullData);
                  }
                })
                .catch(() => {});
            }
          }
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

  const activeLens = readInitialDiscovery(searchParams).lens;

  // Lazy-fetch scheme rule details only when a Relevant Factor lens filter is active
  useEffect(() => {
    if (!activeLens || typeof schemeService.get !== "function") return;
    const list = datasetSchemes || schemes;
    const missingIds = list
      .map((s) => s.scheme_id)
      .filter((id) => id && !detailsMap[id]);
    if (missingIds.length === 0) return;

    let cancelled = false;
    Promise.all(
      missingIds.map((id) =>
        schemeService
          .get(id)
          .then((res) => [id, res?.data || null])
          .catch(() => [id, null])
      )
    ).then((entries) => {
      if (cancelled) return;
      setDetailsMap((prev) => {
        const next = { ...prev };
        for (const [id, detail] of entries) {
          if (detail) next[id] = detail;
        }
        return next;
      });
    });
    return () => {
      cancelled = true;
    };
  }, [activeLens, datasetSchemes, detailsMap, schemes]);

  // Apply button handler
  const handleApplyFilters = (e) => {
    if (e) e.preventDefault();
    if (!validateInputs()) return;

    const newParams = new URLSearchParams();
    if (searchInput.trim()) newParams.set("q", searchInput.trim());
    if (persona) newParams.set("persona", persona);
    if (lens) newParams.set("lens", lens);
    if (income !== "") newParams.set("income", income);
    if (state) newParams.set("state", state);
    if (age !== "") newParams.set("age", age);
    if (category) newParams.set("category", category);
    if (sort) newParams.set("sort", sort);

    setSearchParams(newParams);
  };

  // Reset / Clear all filters
  const handleClearFilters = () => {
    setSearchInput("");
    setPersona("");
    setLens("");
    setIncome("");
    setState("");
    setAge("");
    setCategory("");
    setSort("");
    setErrors({});
    setSearchParams(new URLSearchParams());
  };

  // Immediate quick-category chip toggle (synced with Category dropdown)
  const handleQuickCategory = (catValue) => {
    setCategory(catValue);
    const newParams = new URLSearchParams(searchParams);
    if (catValue) newParams.set("category", catValue);
    else newParams.delete("category");
    setSearchParams(newParams);
  };

  // Immediate sort change
  const handleSortChange = (nextSort) => {
    setSort(nextSort);
    const newParams = new URLSearchParams(searchParams);
    if (nextSort) newParams.set("sort", nextSort);
    else newParams.delete("sort");
    setSearchParams(newParams);
  };

  // Remove individual active filter
  const removeFilter = (key) => {
    const newParams = new URLSearchParams(searchParams);
    newParams.delete(key);
    if (key === "q") newParams.delete("search");
    if (key === "persona" && PERSONA_CODES.has(newParams.get("discovery") || "")) {
      newParams.delete("discovery");
    }
    if (key === "lens" && LENS_CODES.has(newParams.get("discovery") || "")) {
      newParams.delete("discovery");
    }
    setSearchParams(newParams);
  };

  // Computed active filters list for display
  const activeFilters = useMemo(() => {
    const list = [];
    const disc = readInitialDiscovery(searchParams);
    const qVal = searchParams.get("q") || searchParams.get("search");
    const pVal = disc.persona;
    const lVal = disc.lens;
    const iVal = searchParams.get("income");
    const sVal = searchParams.get("state");
    const aVal = searchParams.get("age");
    const cVal = searchParams.get("category");

    if (qVal) list.push({ key: "q", label: `${t("explore.filter_search", "Search")}: "${qVal}"` });
    if (pVal) {
      const match = PERSONA_OPTIONS.find((o) => o.value === pVal);
      list.push({ key: "persona", label: `${t("explore.filter_persona", "Persona")}: ${match ? t(`explore.persona.${match.value}`, match.label) : pVal}` });
    }
    if (lVal) {
      const match = LENS_OPTIONS.find((o) => o.value === lVal);
      const labelKey = LENS_LABEL_KEYS[lVal];
      list.push({ key: "lens", label: `${t("explore.filter_factor", "Factor")}: ${match ? (labelKey ? t(labelKey, match.label) : match.label) : lVal}` });
    }
    if (iVal !== null && iVal !== "") {
      list.push({ key: "income", label: `${t("explore.filter_income", "Income")}: \u2264 \u20b9${Number(iVal).toLocaleString("en-IN")}` });
    }
    if (sVal) list.push({ key: "state", label: `${t("explore.filter_state", "State")}: ${t(`state.${sVal}`, sVal)}` });
    if (aVal !== null && aVal !== "") list.push({ key: "age", label: `${t("explore.filter_age", "Age")}: ${aVal} ${t("explore.years_short", "yrs")}` });
    if (cVal) {
      const match = CATEGORY_OPTIONS.find((o) => o.value === cVal);
      list.push({ key: "category", label: `${t("explore.filter_category", "Category")}: ${match ? t(`explore.cat.${match.value}`, match.label) : cVal}` });
    }
    return list;
  }, [searchParams, t]);

  // Instant live filtering + lens filtering + sorting across the full relevant dataset
  const liveQuery = searchInput.trim().toLocaleLowerCase();
  const committedQuery = (searchParams.get("q") || searchParams.get("search") || "").trim().toLocaleLowerCase();
  const searchTerm = liveQuery || committedQuery;
  const activeSort = searchParams.get("sort") || sort;

  const displaySchemes = useMemo(() => {
    const source = translatedSchemes || datasetSchemes || schemes;
    let filtered = source;
    if (searchTerm) {
      filtered = filtered.filter((scheme) =>
        [
          scheme.scheme_name,
          scheme.canonical_scheme_name,
          scheme.department_name,
          scheme.benefit_description,
          scheme.description,
        ]
          .filter(Boolean)
          .some((field) => field.toLocaleLowerCase().includes(searchTerm))
      );
    }
    if (activeLens) {
      filtered = filtered.filter((scheme) =>
        matchesDiscoveryFilter(scheme, detailsMap[scheme.scheme_id] || scheme, activeLens)
      );
    }
    if (!activeSort) return filtered;
    const sorted = [...filtered];
    if (activeSort === "name") {
      sorted.sort((a, b) => (a.scheme_name || "").localeCompare(b.scheme_name || ""));
    } else if (activeSort === "category") {
      sorted.sort(
        (a, b) =>
          (a.scheme_category || "").localeCompare(b.scheme_category || "") ||
          (a.scheme_name || "").localeCompare(b.scheme_name || "")
      );
    } else if (activeSort === "verified") {
      sorted.sort(
        (a, b) =>
          new Date(b.last_verified_at || 0).getTime() - new Date(a.last_verified_at || 0).getTime()
      );
    }
    return sorted;
  }, [activeLens, activeSort, datasetSchemes, detailsMap, schemes, searchTerm, translatedSchemes]);

  return (
    <div className="max-w-6xl mx-auto">
      {/* Header */}
      <div className="mb-6">
        <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-ink mb-1.5">{t("explore.title")}</h1>
        <p className="text-sm sm:text-base text-ink-soft max-w-3xl leading-relaxed">
          {t("explore.subtitle")}
        </p>
      </div>

      {/* Filter Control Panel */}
      <section aria-label={t("explore.filters_title")} className="bg-surface-soft border border-line rounded-md p-4 sm:p-5 mb-6">
        <div className="flex items-center justify-between gap-2 mb-3 pb-3 border-b border-line">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="h-4.5 w-4.5 text-accent-ink" aria-hidden="true" />
            <h2 className="text-base sm:text-lg font-semibold text-ink mb-0">{t("explore.filters_title")}</h2>
            {activeFilters.length > 0 && (
              <span className="inline-flex items-center justify-center rounded-full bg-accent-tint text-accent-ink text-[11px] font-semibold px-2 py-0.5">
                {activeFilters.length}
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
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
            <button
              type="button"
              onClick={() => setMobileFiltersOpen((prev) => !prev)}
              className="sm:hidden inline-flex items-center gap-1 rounded-sm border border-line bg-paper-raised px-2.5 py-1 text-xs font-medium text-ink"
              aria-expanded={mobileFiltersOpen}
            >
              <Filter className="h-3.5 w-3.5" aria-hidden="true" />
              {mobileFiltersOpen ? t("chat.collapse", "Collapse") : t("explore.filters_title")}
            </button>
          </div>
        </div>

        <form onSubmit={handleApplyFilters}>
          {/* Search Row */}
          <div className="mb-4">
            <div className="relative">
              <Input
                id="explore-search"
                label={t("explore.search_label")}
                value={searchInput}
                onChange={(e) => {
                  setSearchInput(e.target.value);
                  setCurrentPage(1);
                }}
                placeholder={t("explore.search_placeholder")}
                type="search"
                className="ps-9"
              />
              <Search
                className="absolute start-3 top-[37px] h-4 w-4 text-ink-soft pointer-events-none"
                aria-hidden="true"
              />
            </div>
          </div>

          {/* Quick Category Shortcut Chips */}
          <div className="mb-4" role="group" aria-label={t("explore.quick_categories", "Quick Categories")}>
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => handleQuickCategory("")}
                aria-pressed={!category}
                className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors ${
                  !category
                    ? "bg-accent-ink text-white border-accent-ink"
                    : "bg-paper-raised text-ink-soft border-line hover:border-accent-ink/50 hover:text-ink"
                }`}
              >
                {t("explore.all_categories")}
              </button>
              {CATEGORY_OPTIONS.map((opt) => {
                const isActive = category === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => handleQuickCategory(isActive ? "" : opt.value)}
                    aria-pressed={isActive}
                    className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors ${
                      isActive
                        ? "bg-accent-ink text-white border-accent-ink"
                        : "bg-paper-raised text-ink-soft border-line hover:border-accent-ink/50 hover:text-ink"
                    }`}
                  >
                    {t(`explore.cat.${opt.value}`, opt.label)}
                  </button>
                );
              })}
            </div>
          </div>

          {/* 3x2 Filter Grid (collapsible on small mobile screens) */}
          <div className={`${mobileFiltersOpen ? "grid" : "hidden sm:grid"} grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 sm:gap-4 items-start`}>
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

            {/* 2. Relevant Factor (Rule Lens) */}
            <Select
              id="explore-lens"
              label={t("schemes.relevant_factor", "Relevant factor")}
              value={lens}
              onChange={(e) => setLens(e.target.value)}
            >
              <option value="">{t("explore.all_factors", "All Factors")}</option>
              {LENS_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {LENS_LABEL_KEYS[opt.value] ? t(LENS_LABEL_KEYS[opt.value], opt.label) : opt.label}
                </option>
              ))}
            </Select>

            {/* 3. Category */}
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

            {/* 4. Annual Income */}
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

            {/* 5. State */}
            <Select
              id="explore-state"
              label={t("explore.state_label")}
              value={state}
              onChange={(e) => setState(e.target.value)}
              className="truncate"
            >
              <option value="">{t("explore.all_states")}</option>
              {INDIAN_STATES.map((st) => (
                <option key={st} value={st}>
                  {t(`state.${st}`, st)}
                </option>
              ))}
            </Select>

            {/* 6. Age */}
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
            <span className="text-xs font-medium text-ink-soft me-1">{t("explore.active_filters")}</span>
            {activeFilters.map((f) => (
              <span
                key={f.key}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs bg-white text-ink border border-line shadow-2xs"
              >
                {f.label}
                <button
                  type="button"
                  onClick={() => removeFilter(f.key)}
                  className="p-1 -me-1 text-ink-soft hover:text-excl-ink focus:outline-none rounded-full"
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
      <div aria-live="polite" className="mb-1">
        <SectionHeader
          title={t("explore.discovered_schemes")}
          count={status === "ready" ? displaySchemes.length : undefined}
          action={
            <div className="flex items-center gap-2">
              <label htmlFor="explore-sort" className="text-xs font-medium text-ink-soft whitespace-nowrap">
                {t("schemes.sort_by", "Sort by")}
              </label>
              <select
                id="explore-sort"
                aria-label={t("schemes.sort_by", "Sort by")}
                value={activeSort}
                onChange={(e) => handleSortChange(e.target.value)}
                className="rounded-sm border border-line bg-paper-raised px-2.5 py-1.5 text-xs text-ink focus:border-accent-ink focus:outline-none"
              >
                <option value="">{t("explore.sort_default", "Default Order")}</option>
                <option value="name">{t("schemes.sort_name", "Name A-Z")}</option>
                <option value="category">{t("schemes.sort_category", "Category")}</option>
                <option value="verified">{t("schemes.sort_verified", "Last verified")}</option>
              </select>
            </div>
          }
        />
      </div>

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
      {status === "ready" && displaySchemes.length > 0 && (() => {
        const totalCount = displaySchemes.length;
        const totalPages = Math.max(1, Math.ceil(totalCount / PAGE_SIZE));
        const safePage = Math.min(currentPage, totalPages);
        const startIdx = (safePage - 1) * PAGE_SIZE + 1;
        const endIdx = Math.min(safePage * PAGE_SIZE, totalCount);
        const pagedSchemes = displaySchemes.slice(startIdx - 1, endIdx);

        return (
          <>
            <div className="flex items-center justify-between gap-2 text-xs text-ink-soft mb-4 tabular-nums">
              <span>
                {t("explore.showing_range", "Showing {start}–{end} of {total} schemes", {
                  start: startIdx,
                  end: endIdx,
                  total: totalCount,
                })}
              </span>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              {pagedSchemes.map((scheme) => {
                const levelOrPersona = scheme.scheme_level
                  ? valueLabel(scheme.scheme_level, t)
                  : scheme.target_persona
                    ? valueLabel(scheme.target_persona, t)
                    : t("val_label.GENERAL", "General");
                const categoryDisplay = categoryLabel(scheme.scheme_category, t);
                const summary = scheme.benefit_description || scheme.description;

                return (
                  <Card
                    key={scheme.scheme_id}
                    className="flex flex-col h-full hover:border-[#B4691E]/60 transition-colors duration-150"
                  >
                    <img src={getSchemeArtwork(scheme)} alt="" aria-hidden="true" loading="lazy" className="mb-4 h-40 w-full rounded-lg bg-accent-tint object-contain" />
                    {/* 1. Category & Level Badges */}
                    <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge variant="neutral">{categoryDisplay}</Badge>
                        <Badge variant="neutral">{levelOrPersona}</Badge>
                      </div>
                      <Badge variant={scheme.status === "ACTIVE" ? "ok" : "excl"}>
                        {t(`status.${scheme.status}`, scheme.status)}
                      </Badge>
                    </div>

                    {/* 2. Scheme Title (2 lines) + Implementing Ministry/Department (1 line) */}
                    <h2 className="text-lg font-semibold text-ink mb-1 leading-snug line-clamp-2">
                      <Link
                        to={`/schemes/${scheme.scheme_id}`}
                        className="hover:text-accent-ink focus:outline-none focus:underline"
                      >
                        {scheme.scheme_name}
                      </Link>
                    </h2>

                    {scheme.department_name && (
                      <p className="text-xs font-medium text-ink-soft mb-3 truncate" title={scheme.department_name}>
                        {scheme.department_name}
                      </p>
                    )}

                    {/* 3. Clean 2-line Benefit Summary */}
                    {summary && (
                      <p className="text-sm text-ink-soft mb-4 line-clamp-2 leading-relaxed">
                        {summary}
                      </p>
                    )}
                      {scheme.last_updated_at && <p className="mb-3 text-xs text-ink-soft">Updated {new Date(scheme.last_updated_at).toLocaleDateString()}</p>}

                    {/* 4. Footer Row */}
                    <div className="mt-auto pt-4 border-t border-line flex items-center justify-between gap-3">
                      <Link
                        to={`/schemes/${scheme.scheme_id}`}
                        className="text-sm font-semibold text-accent-ink hover:underline"
                      >
                        {t("home.view_details")}
                      </Link>

                      <Link to={`/check-eligibility?scheme_id=${scheme.scheme_id}`}>
                        <Button variant="secondary" size="sm" className="gap-1.5 text-xs">
                          <CheckCircle2 className="h-3.5 w-3.5 text-accent-ink" aria-hidden="true" />
                          {t("explore.check_eligibility")}
                        </Button>
                      </Link>
                    </div>
                  </Card>
                );
              })}
            </div>

            {/* Pagination Controls */}
            {totalPages > 1 && (
              <nav
                aria-label={t("explore.pagination_label", "Schemes pagination")}
                className="mt-8 pt-4 border-t border-line flex flex-wrap items-center justify-between gap-3"
              >
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={safePage <= 1}
                  onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                  className="gap-1"
                >
                  <ChevronLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
                  {t("wizard.previous", "Previous")}
                </Button>

                <div className="flex flex-wrap items-center gap-1.5 tabular-nums">
                  {Array.from({ length: totalPages }, (_, idx) => idx + 1).map((pageNum) => {
                    const isCurrent = pageNum === safePage;
                    return (
                      <button
                        key={pageNum}
                        type="button"
                        onClick={() => setCurrentPage(pageNum)}
                        aria-current={isCurrent ? "page" : undefined}
                        className={`min-w-[34px] h-[34px] px-2.5 rounded-lg text-xs font-medium border transition-colors ${
                          isCurrent
                            ? "bg-[#B4691E] text-white border-[#B4691E] font-semibold"
                            : "bg-paper-raised text-ink border-line hover:border-ink-soft"
                        }`}
                      >
                        {pageNum}
                      </button>
                    );
                  })}
                </div>

                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={safePage >= totalPages}
                  onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                  className="gap-1"
                >
                  {t("wizard.next", "Next")}
                  <ChevronRight className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
                </Button>
              </nav>
            )}
          </>
        );
      })()}
    </div>
  );
}
