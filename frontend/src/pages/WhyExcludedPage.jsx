import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import Button from "../components/ui/Button";
import Card from "../components/ui/Card";
import { EmptyState, ErrorState, LoadingState } from "../components/ui/StatusStates";
import AlternativeSchemesCard from "../components/eligibility/AlternativeSchemesCard";
import GapAnalysisCard from "../components/eligibility/GapAnalysisCard";
import RuleEvaluationDetails from "../components/eligibility/RuleEvaluationDetails";
import { recommendationService } from "../services/api";
import { useLanguage } from "../i18n/LanguageContext";
import { useTranslatedSchemes } from "../i18n/useTranslatedData";
import { categoryLabel } from "../utils/ruleFormat";
import { eligibilityReasonLabel } from "../utils/eligibilityReason";

export default function WhyExcludedPage() {
  const { t } = useLanguage();
  const { citizenId, schemeId } = useParams();
  const [item, setItem] = useState(null);
  const [status, setStatus] = useState("loading");

  useEffect(() => {
    if (!citizenId || !schemeId) return;
    let cancelled = false;

    recommendationService.getForCitizen(citizenId)
      .then((response) => {
        if (cancelled) return;
        const recommendations = response.data;
        if (!recommendations || !Array.isArray(recommendations.ineligible_schemes)) {
          throw new Error("Malformed recommendations response");
        }

        const found = recommendations.ineligible_schemes.find((candidate) => candidate.scheme.scheme_id === schemeId);
        if (!found) {
          setStatus("not-found");
          return;
        }

        setItem(found);
        setStatus("ready");
      })
      .catch((error) => {
        if (cancelled) return;
        if (error?.response?.status === 404) {
          setStatus("not-found");
          return;
        }
        setStatus("error");
      });

    return () => {
      cancelled = true;
    };
  }, [citizenId, schemeId]);

  const rawSchemeObjects = useMemo(() => {
    if (!item) return [];
    return [item.scheme, ...(item.alternative_schemes || [])].filter(Boolean);
  }, [item]);
  const translatedSchemeObjects = useTranslatedSchemes(rawSchemeObjects);
  const translatedById = useMemo(
    () => new Map((translatedSchemeObjects || []).map((s) => [String(s.scheme_id), s])),
    [translatedSchemeObjects]
  );

  if (!citizenId || !schemeId) {
    return (
      <ErrorState
        title={t("why_excluded.missing_info_title", "Missing result information")}
        message={t("why_excluded.missing_info_msg", "A citizen ID and scheme ID are required to explain an exclusion.")}
      />
    );
  }
  if (status === "loading") return <LoadingState label={t("why_excluded.loading", "Loading eligibility explanation...")} />;
  if (status === "not-found") {
    return (
      <ErrorState
        title={t("why_excluded.not_found_title", "Scheme not found in results")}
        message={t("why_excluded.not_found_msg", "This scheme is not present in the citizen’s ineligible recommendation list.")}
      />
    );
  }
  if (status === "error") {
    return (
      <ErrorState
        title={t("why_excluded.error_title", "Unable to load exclusion details")}
        message={t("why_excluded.error_msg", "We couldn't load the backend eligibility explanation for this scheme.")}
      />
    );
  }
  if (!item) return <EmptyState title={t("why_excluded.empty_title", "No exclusion details available")} />;

  const scheme = translatedById.get(String(item.scheme?.scheme_id)) || item.scheme;
  const alternatives = Array.isArray(item.alternative_schemes)
    ? item.alternative_schemes.map((alt) => translatedById.get(String(alt.scheme_id)) || alt)
    : item.alternative_schemes;

  return (
    <div>
      <Link to={`/results/${citizenId}`} className="inline-flex items-center gap-2 text-sm mb-7">
        <ArrowLeft className="h-4 w-4" aria-hidden="true" /> {t("why_excluded.back", "Back to results")}
      </Link>
      <header className="border-b border-line pb-7 mb-8">
        <p className="font-mono text-xs text-accent-ink mb-2">{t("why_excluded.kicker", "V1 ELIGIBILITY EXPLANATION")}</p>
        <h1 className="text-[2rem] leading-tight mb-3">{t("why_excluded.title", "Why excluded?")}</h1>
        <p className="max-w-[68ch] mb-0">
          {t("why_excluded.subtitle", "This explains eligibility-rule exclusion only. It does not diagnose application status or document discrepancies.")}
        </p>
      </header>
      <Card className="mb-7">
        <h2 className="text-xl mb-2">{scheme.scheme_name}</h2>
        {scheme.department_name && <p className="text-sm mb-2">{scheme.department_name}</p>}
        {scheme.scheme_category && <p className="text-sm mb-2">{categoryLabel(scheme.scheme_category, t)}</p>}
        <p className="text-sm text-excl-ink mb-0">
          {t("why_excluded.not_eligible_banner", "You are not currently eligible because this eligibility condition was not satisfied.")}
        </p>
      </Card>
      {item.reason && <p className="text-sm mb-5">{eligibilityReasonLabel(item.reason, t)}</p>}
      {item.gap_analysis && <GapAnalysisCard gapAnalysis={item.gap_analysis} className="mb-7" />}
      {alternatives && alternatives.length > 0 && (
        <AlternativeSchemesCard alternatives={alternatives} targetSchemeId={scheme.scheme_id} className="mb-7" />
      )}
      {item.evaluation_details ? (
        <RuleEvaluationDetails details={item.evaluation_details} failedOnly />
      ) : (
        <EmptyState
          title={t("why_excluded.no_rule_details_title", "No rule details available")}
          message={t("why_excluded.no_rule_details_msg", "The backend returned no evaluation details for this assessment.")}
        />
      )}
      <div className="flex flex-wrap gap-3 border-t border-line pt-6 mt-8">
        <Button to={`/schemes/${schemeId}`} variant="secondary">{t("results.view_scheme", "View scheme")}</Button>
        <Button to={`/results/${citizenId}`} variant="ghost">{t("why_excluded.back", "Back to results")}</Button>
      </div>
    </div>
  );
}
