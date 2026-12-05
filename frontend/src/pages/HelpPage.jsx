import {
  CheckCircle,
  HelpCircle,
  XCircle,
  Search,
  FileText,
  ShieldCheck,
  UserCheck,
  ClipboardList,
  AlertTriangle,
  ArrowRight,
} from "lucide-react";
import Card from "../components/ui/Card";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";
import { useLanguage } from "../i18n/LanguageContext";

export default function HelpPage() {
  const { t } = useLanguage();
  return (
    <div className="max-w-4xl mx-auto space-y-10 pb-12">
      {/* Header */}
      <header className="border-b border-line pb-6">
        <h1 className="text-[32px] font-bold text-ink mb-3">{t("help.title")}</h1>
        <p className="text-base text-ink-soft max-w-[70ch] leading-relaxed">
          {t("help.intro")}
        </p>
      </header>

      {/* Core Principles */}
      <section aria-labelledby="principles-heading">
        <h2 id="principles-heading" className="text-xl font-semibold text-ink mb-4 flex items-center gap-2">
          <ShieldCheck className="h-5 w-5 text-accent" aria-hidden="true" />
          {t("help.principles_title")}
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <Card className="h-full">
            <h3 className="text-base font-semibold text-ink mb-2">{t("help.principle1_title")}</h3>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              {t("help.principle1_body")}
            </p>
          </Card>
          <Card className="h-full">
            <h3 className="text-base font-semibold text-ink mb-2">{t("help.principle2_title")}</h3>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              {t("help.principle2_body")}
            </p>
          </Card>
          <Card className="h-full">
            <h3 className="text-base font-semibold text-ink mb-2">{t("help.principle3_title")}</h3>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              {t("help.principle3_body")}
            </p>
          </Card>
        </div>
      </section>

      {/* Tri-State Eligibility Model */}
      <section aria-labelledby="tristate-heading">
        <h2 id="tristate-heading" className="text-xl font-semibold text-ink mb-3 flex items-center gap-2">
          <ClipboardList className="h-5 w-5 text-accent" aria-hidden="true" />
          {t("help.tristate_title")}
        </h2>
        <p className="text-sm text-ink-soft mb-4 max-w-[75ch] leading-relaxed">
          {t("help.tristate_intro")}
        </p>

        <div className="space-y-4">
          {/* ELIGIBLE */}
          <div className="p-4 bg-paper-raised rounded-lg border border-line border-l-4 border-l-ok">
            <div className="flex items-center gap-2 mb-2">
              <CheckCircle className="h-5 w-5 text-ok shrink-0" aria-hidden="true" />
              <h3 className="text-base font-semibold text-ink mb-0">{t("results.eligible")}</h3>
              <Badge variant="ok" className="ml-auto">{t("help.qualified_badge", "Qualified")}</Badge>
            </div>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              {t("help.eligible_desc")}
            </p>
          </div>

          {/* INSUFFICIENT INFORMATION */}
          <div className="p-4 bg-paper-raised rounded-lg border border-line border-l-4 border-l-amber-500">
            <div className="flex items-center gap-2 mb-2">
              <HelpCircle className="h-5 w-5 text-amber-500 shrink-0" aria-hidden="true" />
              <h3 className="text-base font-semibold text-ink mb-0">{t("help.insufficient_heading", "INSUFFICIENT INFORMATION")}</h3>
              <Badge variant="neutral" className="bg-amber-100 text-amber-800 border-amber-300 ml-auto font-medium">
                {t("results.info_needed_heading")}
              </Badge>
            </div>
            <p className="text-sm text-ink-soft mb-2 leading-relaxed">
              {t("help.insufficient_desc")}
            </p>
            <p className="text-xs text-amber-800 dark:text-amber-300 mb-0 font-medium">
              {t("help.insufficient_action")}
            </p>
          </div>

          {/* NOT ELIGIBLE */}
          <div className="p-4 bg-paper-raised rounded-lg border border-line border-l-4 border-l-excl">
            <div className="flex items-center gap-2 mb-2">
              <XCircle className="h-5 w-5 text-excl shrink-0" aria-hidden="true" />
              <h3 className="text-base font-semibold text-ink mb-0">{t("results.not_eligible")}</h3>
              <Badge variant="excl" className="ml-auto">{t("help.disqualified_badge", "Disqualified")}</Badge>
            </div>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              {t("help.not_eligible_desc")}
            </p>
          </div>
        </div>
      </section>

      {/* Accounts & Dynamic Questionnaires */}
      <section aria-labelledby="accounts-heading">
        <h2 id="accounts-heading" className="text-xl font-semibold text-ink mb-3 flex items-center gap-2">
          <UserCheck className="h-5 w-5 text-accent" aria-hidden="true" />
          {t("help.accounts_title")}
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <Card>
            <h3 className="text-base font-semibold text-ink mb-2">{t("help.auth_card_title")}</h3>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              {t("help.auth_card_body")}
            </p>
          </Card>
          <Card>
            <h3 className="text-base font-semibold text-ink mb-2">{t("help.dynamic_forms_title")}</h3>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              {t("help.dynamic_forms_body")}
            </p>
          </Card>
        </div>
      </section>

      {/* Explore Schemes */}
      <section aria-labelledby="explore-heading">
        <h2 id="explore-heading" className="text-xl font-semibold text-ink mb-3 flex items-center gap-2">
          <Search className="h-5 w-5 text-accent" aria-hidden="true" />
          {t("help.explore_title")}
        </h2>
        <Card>
          <p className="text-sm text-ink-soft mb-4 leading-relaxed">
            {t("help.explore_intro")}
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3 text-xs mb-4">
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">{t("explore.search_label")}</strong>
              <span className="text-ink-soft">{t("help.explore_search_desc", "Search scheme names, descriptions, and official program codes.")}</span>
            </div>
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">{t("explore.persona_label")}</strong>
              <span className="text-ink-soft">{t("help.explore_persona_desc", "Filter schemes tailored for Farmers, Students, Women, Seniors, and more.")}</span>
            </div>
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">{t("help.annual_income_title", "Annual Income")}</strong>
              <span className="text-ink-soft">{t("help.explore_income_desc", "Match schemes where your annual family income falls within the threshold.")}</span>
            </div>
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">{t("explore.state_label")}</strong>
              <span className="text-ink-soft">{t("help.explore_state_desc", "Find schemes specific to your state as well as nationwide Central schemes.")}</span>
            </div>
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">{t("explore.age_label")}</strong>
              <span className="text-ink-soft">{t("help.explore_age_desc", "Ensure your age satisfies the minimum and maximum eligibility limits.")}</span>
            </div>
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">{t("explore.category_label")}</strong>
              <span className="text-ink-soft">{t("help.explore_cat_desc", "Browse by sector: Agriculture, Education, Health, Social Welfare, and Housing.")}</span>
            </div>
          </div>
          <Button to="/explore" variant="secondary" size="sm" className="gap-1.5">
            {t("home.cta_explore")} <ArrowRight className="h-3.5 w-3.5" />
          </Button>
        </Card>
      </section>

      {/* What-If Eligibility Simulation */}
      <section aria-labelledby="simulation-heading">
        <h2 id="simulation-heading" className="text-xl font-semibold text-ink mb-3 flex items-center gap-2">
          <HelpCircle className="h-5 w-5 text-accent" aria-hidden="true" />
          {t("help.sim_title")}
        </h2>
        <Card>
          <p className="text-sm text-ink-soft mb-3 leading-relaxed">
            {t("help.sim_body1")}
          </p>
          <p className="text-xs text-ink-soft mb-0">
            {t("help.sim_body2")}
          </p>
        </Card>
      </section>

      {/* Document Readiness */}
      <section aria-labelledby="docs-heading">
        <h2 id="docs-heading" className="text-xl font-semibold text-ink mb-3 flex items-center gap-2">
          <FileText className="h-5 w-5 text-accent" aria-hidden="true" />
          {t("help.docs_title")}
        </h2>
        <Card>
          <p className="text-sm text-ink-soft mb-3 leading-relaxed">
            {t("help.docs_intro", "In VidyaSetu, eligibility facts and document readiness are strictly separate:")}
          </p>
          <ul className="space-y-2 text-sm text-ink-soft mb-4">
            <li className="flex items-start gap-2">
              <span className="text-accent font-bold">•</span>
              <span>
                <strong className="text-ink">{t("help.docs_facts_label", "Eligibility Facts:")}</strong>{" "}
                {t("help.docs_facts_body", "Criteria such as income, age, land ownership, and state residence that determine whether you qualify under the published scheme rules.")}
              </span>
            </li>
            <li className="flex items-start gap-2">
              <span className="text-accent font-bold">•</span>
              <span>
                <strong className="text-ink">{t("help.docs_readiness_label", "Document Readiness:")}</strong>{" "}
                {t("help.docs_readiness_body", "Uploading the required physical proofs (e.g. Aadhaar card, 7/12 Land Record, Income Certificate) at the Document Center to ensure you are ready when applying.")}
              </span>
            </li>
          </ul>
          <p className="text-xs text-ink-soft mb-0">
            {t("help.docs_eligible_note_pre", "A scheme marked")} <Badge variant="ok" className="text-[11px] py-0 px-1.5">{t("results.eligible")}</Badge>{" "}
            {t("help.docs_eligible_note_post", "indicates that your profile qualifies. You may still need to gather or verify mandatory documents before final submission.")}
          </p>
        </Card>
      </section>

      {/* Important Disclaimer */}
      <section aria-labelledby="disclaimer-heading">
        <div className="p-4 bg-accent-tint/30 rounded-lg border border-accent/40 flex items-start gap-3">
          <AlertTriangle className="h-5 w-5 text-accent-ink shrink-0 mt-0.5" aria-hidden="true" />
          <div className="space-y-1.5 text-xs text-ink-soft">
            <h3 id="disclaimer-heading" className="text-sm font-semibold text-ink mb-0">
              {t("help.disclaimer_title")}
            </h3>
            <p className="leading-relaxed mb-0">
              {t("help.disclaimer_body")}
            </p>
          </div>
        </div>
      </section>

      {/* Quick Navigation Footer */}
      <div className="pt-6 border-t border-line flex flex-wrap gap-3">
        <Button to="/explore" variant="primary">
          {t("help.explore_all_schemes", "Explore All Schemes")}
        </Button>
        <Button to="/check-eligibility" variant="secondary">
          {t("nav.check_eligibility")}
        </Button>
        <Button to="/documents" variant="secondary">
          {t("nav.documents")}
        </Button>
        <Button to="/profile" variant="secondary">
          {t("nav.profile")}
        </Button>
      </div>
    </div>
  );
}
