import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, ClipboardList, Lightbulb, Scale, ShieldCheck } from "lucide-react";
import Button from "../components/ui/Button";
import Card from "../components/ui/Card";
import Badge from "../components/ui/Badge";
import SectionHeader from "../components/ui/SectionHeader";
import { LoadingState, ErrorState, EmptyState } from "../components/ui/StatusStates";
import CitizenTypeSelector from "../components/CitizenTypeSelector";
import CategoryCardSection from "../components/CategoryCardSection";
import { useLanguage } from "../i18n/LanguageContext";
import { useTranslatedSchemes } from "../i18n/useTranslatedData";
import { schemeService } from "../services/api";
import { deriveCategoryCounts } from "../utils/schemeInsights";
import { categoryLabel } from "../utils/ruleFormat";

const FEATURED_LIMIT = 3;

const HOW_IT_WORKS = [
  {
    icon: ClipboardList,
    titleKey: "home.step1_title",
    bodyKey: "home.step1_body",
    title: "Tell us about yourself",
    body: "Answer a short structured profile -- the same fields the eligibility engine actually checks.",
  },
  {
    icon: Scale,
    titleKey: "home.step2_title",
    bodyKey: "home.step2_body",
    title: "Match against scheme rules",
    body: "Your profile is evaluated against every active scheme's stored rules, deterministically.",
  },
  {
    icon: Lightbulb,
    titleKey: "home.step3_title",
    bodyKey: "home.step3_body",
    title: "Understand why you qualify (or don't)",
    body: "See the exact rule, your value, and the required value -- for every eligible and excluded scheme.",
  },
  {
    icon: ArrowUpRight,
    titleKey: "home.step4_title",
    bodyKey: "home.step4_body",
    title: "Continue to official application",
    body: "Apply directly through the scheme's real government portal, with the required documents in hand.",
  },
];

export default function HomePage() {
  const { t } = useLanguage();
  const [schemes, setSchemes] = useState(null);
  const [schemeDetails, setSchemeDetails] = useState(null);
  const [status, setStatus] = useState("loading"); // loading | ready | error
  const translatedSchemes = useTranslatedSchemes(schemes);

  const mountedRef = useRef(true);

  const loadSchemes = () => {
    schemeService
      .getAll()
      .then(async (res) => {
        if (!mountedRef.current) return;
        const list = res.data || [];
        setSchemes(list);
        setStatus("ready");
        // Fetch full rule detail for each scheme so citizen-type discovery
        // cards can show real, rule-grounded counts. Best-effort: if this
        // fails, the page still works, just without per-card counts.
        try {
          const details = await Promise.all(list.map((s) => schemeService.get(s.scheme_id)));
          if (mountedRef.current) {
            setSchemeDetails(details.map((r) => r.data));
          }
        } catch {
          if (mountedRef.current) setSchemeDetails(null);
        }
      })
      .catch(() => {
        if (mountedRef.current) setStatus("error");
      });
  };

  useEffect(() => {
    mountedRef.current = true;
    loadSchemes();
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const displaySchemes = translatedSchemes || schemes;
  const categoryCounts = schemes ? deriveCategoryCounts(schemes) : [];
  const featured = displaySchemes ? displaySchemes.slice(0, FEATURED_LIMIT) : [];
  const officialSources = schemes
    ? [...new Set(schemes.map((s) => s.official_source_url).filter(Boolean))].slice(0, 4)
    : [];

  return (
    <div>
      {/* HERO */}
      <div className="grid lg:grid-cols-12 gap-8 items-center pb-8 border-b border-line mb-8">
        <div className="lg:col-span-7">
          <h1 className="text-3xl sm:text-[2.375rem] leading-tight max-w-[18ch] mb-4">
            {t("home.hero_title")}
          </h1>
          <p className="max-w-[58ch] text-[0.9375rem] mb-6">
            {t("home.hero_body")}
          </p>
          <div className="flex gap-3 flex-wrap">
            <Button to="/check-eligibility" variant="primary" size="lg">
              {t("home.cta_check")}
            </Button>
            <Button to="/explore" variant="secondary" size="lg">
              {t("home.cta_explore")}
            </Button>
          </div>
        </div>

        <aside
          aria-label={t("home.highlights_title", "Platform Highlights")}
          className="lg:col-span-5 bg-paper-raised border border-line rounded-xl p-6 shadow-[0_1px_3px_rgba(15,30,54,0.04)]"
        >
          <div className="mb-4 overflow-hidden rounded-lg bg-[#20a4e3] flex items-center justify-center">
            <img
              src="/education-spotlight.webp"
              alt={t("home.hero_illustration_alt", "Education, scholarships, and welfare scheme intelligence")}
              className="h-44 w-full object-contain"
              loading="eager"
            />
          </div>
          <p className="text-xs font-semibold uppercase tracking-wider text-accent-ink mb-4">
            {t("home.highlights_title", "Platform Highlights")}
          </p>
          <ul className="space-y-4">
            <li className="flex items-start gap-3">
              <span className="font-mono text-xs font-semibold text-accent-ink tabular-nums pt-0.5 shrink-0">
                01
              </span>
              <div className="min-w-0 border-s-2 border-accent/40 ps-3">
                <p className="text-sm font-semibold text-ink mb-0.5 tabular-nums">
                  {schemes ? `${schemes.length} ` : ""}
                  {t("home.highlights_schemes_title", "Verified Welfare Schemes")}
                </p>
                <p className="text-xs text-ink-soft mb-0">
                  {t("home.highlights_schemes_desc", "Central and state schemes checked against stored rules.")}
                </p>
              </div>
            </li>
            <li className="flex items-start gap-3">
              <span className="font-mono text-xs font-semibold text-accent-ink tabular-nums pt-0.5 shrink-0">
                02
              </span>
              <div className="min-w-0 border-s-2 border-accent/40 ps-3">
                <p className="text-sm font-semibold text-ink mb-0.5">
                  {t("home.highlights_rules_title", "Instant Rule-Based Matching")}
                </p>
                <p className="text-xs text-ink-soft mb-0">
                  {t("home.highlights_rules_desc", "Clear reasons for every eligible or missing requirement.")}
                </p>
              </div>
            </li>
            <li className="flex items-start gap-3">
              <span className="font-mono text-xs font-semibold text-accent-ink tabular-nums pt-0.5 shrink-0">
                03
              </span>
              <div className="min-w-0 border-s-2 border-accent/40 ps-3">
                <p className="text-sm font-semibold text-ink mb-0.5">
                  {t("home.highlights_privacy_title", "Citizen-Controlled Privacy")}
                </p>
                <p className="text-xs text-ink-soft mb-0">
                  {t("home.highlights_privacy_desc", "Your profile facts and documents stay under your account.")}
                </p>
              </div>
            </li>
          </ul>
        </aside>
      </div>

      {/* VISUAL CATEGORY SECTION */}
      <CategoryCardSection schemes={displaySchemes} schemesWithRules={schemeDetails} />

      {/* CITIZEN TYPE DISCOVERY */}
      <div className="mb-11">
        <SectionHeader title={t("home.citizen_type_title")} />
        <CitizenTypeSelector schemesWithRules={schemeDetails} />
        <p className="text-xs text-ink-soft mt-3 mb-0">
          {t("home.citizen_type_note")}
        </p>
      </div>

      {/* FEATURED SCHEMES */}
      <div className="mb-11">
        <SectionHeader
          title={t("home.available_schemes")}
          count={schemes ? schemes.length : undefined}
          action={
            <Button to="/explore" variant="ghost" size="sm">
              {t("home.view_all_schemes")}
            </Button>
          }
        />

        {status === "loading" && <LoadingState label={t("home.loading_schemes")} />}

        {status === "error" && (
          <ErrorState
            title={t("home.load_error_title")}
            message={t("home.load_error_msg")}
            onRetry={loadSchemes}
          />
        )}

        {status === "ready" && featured.length === 0 && (
          <EmptyState
            title={t("home.no_active_title")}
            message={t("home.no_active_msg")}
          />
        )}

        {status === "ready" && featured.length > 0 && (
          <div className="grid sm:grid-cols-3 gap-4">
            {featured.map((s) => (
              <Card key={s.scheme_id} className="flex flex-col">
                <Badge variant="neutral" className="mb-3 self-start">
                  {categoryLabel(s.scheme_category, t)}
                </Badge>
                <h3 className="mb-1 text-base">{s.scheme_name}</h3>
                {s.department_name && (
                  <p className="text-xs text-ink-soft mb-3">{s.department_name}</p>
                )}
                <p className="text-sm mb-4 flex-1">{s.benefit_description || s.description}</p>
                <Button to={`/schemes/${s.scheme_id}`} variant="secondary" size="sm">
                  {t("home.view_details")}
                </Button>
              </Card>
            ))}
          </div>
        )}
      </div>

      {/* WELFARE PILLARS & EMPOWERMENT SHOWCASE */}
      <section className="mb-11">
        <div className="grid md:grid-cols-3 gap-4">
          <Card className="flex flex-col overflow-hidden p-0">
            <div className="bg-white border-b border-line p-4 flex items-center justify-center h-44">
              <img
                src="/education-balance.webp"
                alt={t("cat.EDUCATION", "Education")}
                loading="lazy"
                className="max-h-36 w-auto object-contain"
              />
            </div>
            <div className="p-4 flex flex-col flex-1">
              <h3 className="text-sm font-semibold text-ink mb-1">
                {t("cat.EDUCATION", "Education & Scholarships")}
              </h3>
              <p className="text-xs text-ink-soft mb-3 flex-1">
                {t("home.cat.college_student_desc", "Higher education, scholarships & course assistance")}
              </p>
              <Button to="/explore?category=EDUCATION" variant="ghost" size="sm" className="self-start px-0">
                {t("home.cta_explore", "Explore Schemes")}
              </Button>
            </div>
          </Card>

          <Card className="flex flex-col overflow-hidden p-0">
            <div className="bg-white border-b border-line p-4 flex items-center justify-center h-44">
              <img
                src="/welfare-pillars.webp"
                alt={t("home.trust_title", "Official welfare coverage")}
                loading="lazy"
                className="max-h-36 w-full object-contain"
              />
            </div>
            <div className="p-4 flex flex-col flex-1">
              <h3 className="text-sm font-semibold text-ink mb-1">
                {t("home.highlights_schemes_title", "Verified Welfare Schemes")}
              </h3>
              <p className="text-xs text-ink-soft mb-3 flex-1">
                {t("home.cat.other_desc", "General welfare, employment, health & family support")}
              </p>
              <Button to="/explore" variant="ghost" size="sm" className="self-start px-0">
                {t("home.view_all_schemes", "View all schemes")}
              </Button>
            </div>
          </Card>

          <Card className="flex flex-col overflow-hidden p-0">
            <div className="bg-[#f8fafc] border-b border-line p-4 flex items-center justify-center h-44">
              <img
                src="/womens-spotlight.webp"
                alt={t("ctype.women", "Women")}
                loading="lazy"
                className="max-h-36 w-auto object-contain"
              />
            </div>
            <div className="p-4 flex flex-col flex-1">
              <h3 className="text-sm font-semibold text-ink mb-1">
                {t("ctype.women", "Women & Empowerment")}
              </h3>
              <p className="text-xs text-ink-soft mb-3 flex-1">
                {t("ctype.women_blurb", "Schemes that consider gender and livelihood support")}
              </p>
              <Button to="/explore?lens=gender" variant="ghost" size="sm" className="self-start px-0">
                {t("home.cta_explore", "Explore Schemes")}
              </Button>
            </div>
          </Card>
        </div>
      </section>

      {/* HOW IT WORKS */}
      <div className="mb-11">
        <SectionHeader title={t("home.how_it_works")} />
        <div className="grid sm:grid-cols-2 gap-4">
          {HOW_IT_WORKS.map((step, i) => {
            const Icon = step.icon;
            return (
              <Card key={step.titleKey} className="flex gap-4">
                <div className="shrink-0 h-9 w-9 rounded-full bg-accent-tint flex items-center justify-center font-mono text-sm text-accent-ink">
                  {i + 1}
                </div>
                <div>
                  <h3 className="text-sm mb-1 flex items-center gap-2">
                    <Icon className="h-4 w-4 text-accent-ink" />
                    {t(step.titleKey, step.title)}
                  </h3>
                  <p className="text-sm mb-0">{t(step.bodyKey, step.body)}</p>
                </div>
              </Card>
            );
          })}
        </div>
      </div>

      {/* TRUST / SOURCE */}
      <div>
        <SectionHeader title={t("home.trust_title")} />
        <Card>
          <div className="flex gap-4">
            <ShieldCheck className="h-6 w-6 text-ok shrink-0" />
            <div>
              <p className="mb-3">
                {t("home.trust_body")}
              </p>
              {categoryCounts.length > 0 && (
                <p className="text-sm mb-3">
                  {t("home.trust_span", {
                    categories: categoryCounts
                      .map((c) => categoryLabel(c.category, t).toLowerCase())
                      .join(", "),
                  })}
                </p>
              )}
              {officialSources.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {officialSources.map((url) => {
                    let hostname = url;
                    try {
                      hostname = new URL(url).hostname;
                    } catch {
                      // Malformed URL from data -- fall back to showing it as-is
                    }
                    return (
                      <a
                        key={url}
                        href={url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-xs inline-flex items-center gap-1 border border-line rounded-full px-2.5 py-1 text-ink-soft hover:border-ink-soft"
                      >
                        {hostname}
                        <ArrowUpRight className="h-3 w-3" />
                      </a>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        </Card>
      </div>
    </div>
  );
}
