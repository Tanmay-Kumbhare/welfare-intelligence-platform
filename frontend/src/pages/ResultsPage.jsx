import { useEffect, useRef, useState } from "react";
import { useParams, useOutletContext, Link } from "react-router-dom";
import { AlertTriangle, CheckCircle, HelpCircle, RefreshCw, XCircle, FileText, ArrowRight } from "lucide-react";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";
import Card from "../components/ui/Card";
import { EmptyState, ErrorState, LoadingState } from "../components/ui/StatusStates";
import AlternativeSchemesCard from "../components/eligibility/AlternativeSchemesCard";
import EligibilitySimulation from "../components/eligibility/EligibilitySimulation";
import GapAnalysisCard from "../components/eligibility/GapAnalysisCard";
import RuleEvaluationDetails from "../components/eligibility/RuleEvaluationDetails";
import { useLanguage } from "../i18n/LanguageContext";
import { useTranslatedSchemes } from "../i18n/useTranslatedData";
import { eligibilityReasonLabel } from "../utils/eligibilityReason";
import { citizenService, eligibilityService, recommendationService } from "../services/api";
import { categoryLabel, parameterLabel } from "../utils/ruleFormat";

function validRecommendations(value) {
  return value && Array.isArray(value.eligible_schemes) && Array.isArray(value.ineligible_schemes);
}

function countRecommendationItems(rec) {
  if (!rec) return 0;
  return (
    (rec.eligible_schemes?.length || 0) +
    (rec.ineligible_schemes?.length || 0) +
    (rec.information_needed_schemes?.length || 0)
  );
}

function needsBackendEvaluation(rec) {
  if (!rec) return true;
  const itemsCount = countRecommendationItems(rec);
  const evaluatedCount = rec.total_schemes_evaluated ?? itemsCount;
  if (evaluatedCount === 0 && itemsCount === 0) return true;
  if (rec.requires_reevaluation === true || rec.is_stale === true) return true;
  const allItems = [
    ...(rec.eligible_schemes || []),
    ...(rec.ineligible_schemes || []),
    ...(rec.information_needed_schemes || []),
  ];
  return allItems.some((item) => item?.is_stale === true);
}

function countFailedRules(details) {
  if (!details || !Array.isArray(details.groups)) return 0;

  return details.groups.reduce((count, group) => {
    const failed = Array.isArray(group.rules) ? group.rules.filter((rule) => rule && rule.passed === false).length : 0;
    return count + failed;
  }, 0);
}

function isTechnicalEvaluationError(item) {
  if (!item) return false;
  const details = item.evaluation_details;
  if (details && Array.isArray(details.ast_diagnostics) && details.ast_diagnostics.length > 0) {
    return true;
  }
  if (details?.rule_tree_outcome?.status === "MALFORMED") {
    return true;
  }
  const reason = (item.reason || "").toLowerCase();
  return (
    reason.includes("malformed") ||
    reason.includes("could not be loaded") ||
    reason.includes("not active") ||
    reason.includes("not published") ||
    reason.includes("system evaluation error")
  );
}

function SchemeMeta({ scheme, item, t }) {
  const versionNum = item?.scheme_version_number || scheme?.scheme_version;

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-ink-soft">
      {scheme.department_name && <span>{scheme.department_name}</span>}
      {scheme.scheme_category && <Badge variant="neutral">{categoryLabel(scheme.scheme_category, t)}</Badge>}
      <Badge variant={scheme.status === "ACTIVE" ? "ok" : "excl"}>{t(`status.${scheme.status}`, scheme.status)}</Badge>
      {versionNum && (
        <span className="font-mono text-[11px] text-ink-soft bg-canvas-subtle px-1.5 py-0.5 rounded border border-line" title={`Rule version ${versionNum}`}>
          v{versionNum}
        </span>
      )}
    </div>
  );
}

function SchemeDocuments({ item, t }) {
  if (!item.scheme_documents || item.scheme_documents.length === 0) return null;

  const missingCount = item.scheme_documents.filter(d => d.required && d.status !== "VALID").length;

  return (
    <div className="mt-4 pt-4 border-t border-line">
      <h4 className="text-sm font-semibold mb-2 flex items-center gap-2">
        <FileText className="h-4 w-4 text-accent-ink" aria-hidden="true" />
        {t("results.doc_readiness")}
        {item.document_status === "COMPLETE" ? (
          <Badge variant="ok">{t("results.doc_complete")}</Badge>
        ) : (
          <Badge variant="excl">{t("results.doc_missing")}</Badge>
        )}
      </h4>
      <ul className="space-y-1 mb-3">
        {item.scheme_documents.map(d => (
          <li key={d.document_type} className="text-sm flex items-center gap-2">
            {d.status === "VALID" ? <CheckCircle className="h-4 w-4 text-ok" /> : <XCircle className="h-4 w-4 text-excl" />}
            <span className={d.status === "VALID" ? "text-ink" : "text-excl-ink font-medium"}>
              {d.name} {!d.required && <span className="text-ink-soft font-normal">({t("common.optional")})</span>}
            </span>
          </li>
        ))}
      </ul>
      {missingCount > 0 && (
        <p className="text-sm text-excl-ink mb-3">{missingCount} required document{missingCount !== 1 ? 's' : ''} pending</p>
      )}
      <Button to="/documents" variant="secondary" size="sm">
        {missingCount > 0 ? t("results.upload_docs") : t("results.view_docs")}
      </Button>
    </div>
  );
}

function RuleMatchScoreIndicator({ score, t }) {
  if (score === null || score === undefined || Number.isNaN(Number(score))) return null;
  const numericScore = Math.max(0, Math.min(100, Math.round(Number(score))));
  return (
    <div
      className="inline-flex items-center gap-1.5 font-mono text-xs text-ink bg-paper px-2 py-0.5 rounded border border-line"
      title={t("results.disclaimer")}
    >
      <span className="text-ink-soft">{t("results.match_score")}</span>
      <span className="font-semibold text-ink">{numericScore}%</span>
    </div>
  );
}

function RecommendationExplanation({ explanation, t }) {
  if (!explanation || !explanation.trim()) return null;
  return (
    <div className="mt-3 p-3 bg-paper rounded border border-line text-xs text-ink">
      <strong className="font-medium text-ink block mb-0.5">{t("results.why_recommended")}</strong>
      <span className="text-ink-soft">{explanation}</span>
    </div>
  );
}

function StaleEligibilityWarning({ t }) {
  return (
    <div
      role="alert"
      className="mt-4 p-3.5 bg-accent-tint/40 border border-accent/40 rounded flex items-start gap-3 text-xs"
    >
      <AlertTriangle className="h-4 w-4 text-accent-ink shrink-0 mt-0.5" aria-hidden="true" />
      <div>
        <div className="flex items-center gap-2 mb-1">
          <Badge variant="neutral" className="font-semibold">
            {t("results.stale_badge")}
          </Badge>
        </div>
        <p className="text-accent-ink font-medium mb-0 leading-relaxed">
          {t("results.stale_msg")}
        </p>
      </div>
    </div>
  );
}

export default function ResultsPage() {
  const { t } = useLanguage();
  const { citizenId } = useParams();
  const outletContext = useOutletContext() || null;
  const gateCitizen = outletContext?.citizen || null;
  const [data, setData] = useState(null);
  const [citizen, setCitizen] = useState(() =>
    gateCitizen && gateCitizen.citizen_id === citizenId ? gateCitizen : null
  );
  const [status, setStatus] = useState("loading");
  const [incompleteProfile, setIncompleteProfile] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [isReevaluating, setIsReevaluating] = useState(false);
  const [reevalError, setReevalError] = useState("");
  const [activeTab, setActiveTab] = useState("ALL"); // ALL | ELIGIBLE | NEEDED | NOT_ELIGIBLE
  const reevalInFlightRef = useRef(false);

  const rawSchemeList = [
    ...(data?.eligible_schemes || []),
    ...(data?.information_needed_schemes || []),
    ...(data?.ineligible_schemes || []),
  ]
    .map((item) => item?.scheme)
    .filter(Boolean);
  const translatedSchemes = useTranslatedSchemes(rawSchemeList);
  const translatedSchemeMap = new Map((translatedSchemes || []).map((s) => [s.scheme_id, s]));

  const handleReevaluate = async () => {
    if (!citizenId || isReevaluating || reevalInFlightRef.current) return;
    reevalInFlightRef.current = true;
    const currentlyStale = needsBackendEvaluation(data);
    setIsReevaluating(true);
    setReevalError("");
    try {
      await eligibilityService.evaluate(citizenId);
      setReloadKey(k => k + 1);
    } catch (err) {
      if (err?.response?.status === 422) {
        setIncompleteProfile(err.response.data?.detail || {});
        setStatus("incomplete-profile");
      } else if (currentlyStale) {
        // Stale results cannot remain displayed as current if manual refresh fails.
        setData(null);
        setStatus("error");
      } else {
        setReevalError("Re-evaluation failed. Please try again.");
      }
    } finally {
      reevalInFlightRef.current = false;
      setIsReevaluating(false);
    }
  };

  useEffect(() => {
    if (!citizenId) return;

    let cancelled = false;
    setStatus("loading");
    setReevalError("");

    if (gateCitizen && gateCitizen.citizen_id === citizenId) {
      setCitizen(gateCitizen);
    } else if (citizenService.get) {
      const getPromise = citizenService.get(citizenId);
      if (getPromise && typeof getPromise.then === "function") {
        getPromise
          .then((response) => {
            if (!cancelled) setCitizen(response?.data || null);
          })
          .catch(() => {
            if (!cancelled) setCitizen(null);
          });
      }
    }

    const loadResults = async () => {
      try {
        const recResponse = await recommendationService.getForCitizen(citizenId);
        if (cancelled) return;
        const recData = recResponse?.data;

        if (!needsBackendEvaluation(recData)) {
          if (!validRecommendations(recData)) {
            throw new Error("Malformed recommendations response");
          }
          setData(recData);
          setStatus("ready");
          return;
        }

        if (!eligibilityService?.evaluate) {
          if (!validRecommendations(recData)) {
            throw new Error("Malformed recommendations response");
          }
          setData(recData);
          setStatus("ready");
          return;
        }

        try {
          await eligibilityService.evaluate(citizenId);
        } catch (evalError) {
          if (cancelled) return;
          const evalStatus = evalError?.response?.status;
          if (evalStatus === 404) {
            setStatus("not-found");
            return;
          }
          if (evalStatus === 422) {
            const detail = evalError.response.data?.detail || evalError.response.data || {};
            setIncompleteProfile(detail);
            setStatus("incomplete-profile");
            return;
          }
          setStatus("error");
          return;
        }

        if (cancelled) return;
        const freshResponse = await recommendationService.getForCitizen(citizenId);
        if (cancelled) return;
        if (!validRecommendations(freshResponse?.data)) {
          throw new Error("Malformed recommendations response");
        }
        setData(freshResponse.data);
        setStatus("ready");
      } catch (error) {
        if (cancelled) return;
        const apiStatus = error?.response?.status;
        if (apiStatus === 404) {
          setStatus("not-found");
        } else {
          setStatus("error");
        }
      }
    };

    loadResults();

    return () => {
      cancelled = true;
    };
  }, [citizenId, reloadKey]);

  if (!citizenId) return <ErrorState title={t("results.err_missing_citizen_title", "Missing citizen ID")} message={t("results.err_missing_citizen_msg", "We need a citizen profile ID to load eligibility results.")} />;
  if (status === "loading") return <LoadingState label={t("results.loading")} />;
  if (status === "not-found") return <ErrorState title={t("results.err_not_found_title", "Citizen not found")} message={t("results.err_not_found_msg", "No citizen profile exists for this evaluation result.")} onRetry={() => setReloadKey((value) => value + 1)} />;
  if (status === "incomplete-profile") {
    const missingLabels = incompleteProfile?.missing_field_labels || incompleteProfile?.missing_fields || [];
    const message = incompleteProfile?.message || t("results.incomplete_default_msg", "Your citizen profile is incomplete. Please complete all required profile fields before running eligibility evaluation.");
    const completionRate = incompleteProfile?.profile_completion || 0;

    return (
      <div className="max-w-2xl mx-auto py-8 space-y-6">
        <div>
          <h1 className="text-3xl font-bold text-ink mb-1">{t("results.profile_incomplete_title", "Profile Incomplete")}</h1>
          <p className="text-ink-soft text-sm">
            {message}
          </p>
        </div>

        <Card className="p-6 border-l-4 border-l-amber-500">
          <div className="space-y-4">
            <div className="flex items-center gap-3">
              <AlertTriangle className="h-6 w-6 text-amber-500 shrink-0" />
              <div>
                <h2 className="text-lg font-semibold text-ink">{t("results.eval_paused", "Evaluation Paused: Missing Information")}</h2>
                <p className="text-xs text-ink-soft">
                  {t("results.eval_paused_desc", "The eligibility engine requires the following mandatory profile fields to accurately determine scheme qualifications.")}
                </p>
              </div>
            </div>

            {completionRate > 0 && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs font-medium">
                  <span className="text-ink font-semibold">{t("elig.profile_completion")}</span>
                  <span className="text-amber-700 font-bold">{completionRate}%</span>
                </div>
                <div className="w-full bg-line/80 h-2 rounded-full overflow-hidden">
                  <div
                    className="h-full rounded-full bg-amber-500 transition-all duration-500"
                    style={{ width: `${Math.min(Math.max(completionRate, 0), 100)}%` }}
                  />
                </div>
              </div>
            )}

            {missingLabels.length > 0 && (
              <div className="bg-surface-soft p-4 rounded-lg border border-line space-y-2">
                <p className="text-xs font-semibold text-ink-soft uppercase tracking-wider">
                  {t("results.missing_required_fields", "Missing Required Fields:")}
                </p>
                <div className="flex flex-wrap gap-2">
                  {missingLabels.map((field, idx) => (
                    <Badge key={idx} variant="excl" className="flex items-center gap-1.5 py-1 px-2.5">
                      <AlertTriangle className="h-3 w-3 text-excl shrink-0" />
                      <span>{field}</span>
                    </Badge>
                  ))}
                </div>
              </div>
            )}

            <div className="pt-2 flex flex-wrap items-center gap-3">
              <Button to="/check-eligibility" variant="primary" size="md">
                {t("results.complete_questionnaire", "Complete Profile Questionnaire")}
              </Button>
              <Button to="/profile" variant="secondary" size="md">
                {t("results.view_profile_details", "View Profile Details")}
              </Button>
            </div>
          </div>
        </Card>
      </div>
    );
  }
  if (status === "error") return <ErrorState title={t("results.err_load_title", "Unable to load your eligibility results.")} message={t("results.err_load_msg", "The backend recommendation service could not be loaded. Please try again.")} onRetry={() => setReloadKey((value) => value + 1)} />;
  if (!data) return <EmptyState title={t("results.empty_title", "No evaluated schemes currently match...")} message={t("results.empty_msg", "The backend returned no eligibility results for this citizen.")} />;

  // ---------------------------------------------------------------------------
  // Authoritative Tri-State Categorization:
  // Always use item.eligibility_status first.
  // Legacy boolean overall_result must NEVER override INSUFFICIENT_INFORMATION.
  // ---------------------------------------------------------------------------
  const rawEligible = data.eligible_schemes || [];
  const rawIneligible = data.ineligible_schemes || [];
  const rawInfoNeeded = data.information_needed_schemes || [];

  // Deduplicate all evaluated items by scheme_id
  const seenIds = new Set();
  const allEvaluatedItems = [];
  for (const item of [...rawEligible, ...rawInfoNeeded, ...rawIneligible]) {
    const id = item?.scheme?.scheme_id;
    if (id && !seenIds.has(id)) {
      seenIds.add(id);
      allEvaluatedItems.push(item);
    }
  }

  const eligible = [];
  const informationNeeded = [];
  const ineligible = [];

  for (const item of allEvaluatedItems) {
    const itemStatus = (item.eligibility_status || (item.eligibility_result ? "ELIGIBLE" : "NOT_ELIGIBLE")).toUpperCase();
    if (itemStatus === "ELIGIBLE") {
      eligible.push(item);
    } else if (itemStatus === "INSUFFICIENT_INFORMATION") {
      informationNeeded.push(item);
    } else {
      ineligible.push(item);
    }
  }

  const total = allEvaluatedItems.length > 0
    ? allEvaluatedItems.length
    : (data.total_schemes_evaluated ?? 0);

  return (
    <div>
      {/* Header */}
      <header className="border-b border-line pb-7 mb-8">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-[32px] leading-tight mb-2">{t("results.title")}</h1>
            <p className="max-w-[68ch] mb-2 text-ink-soft">
              {t("results.subtitle")}
            </p>
            {citizen && (
              <p className="text-sm mb-0">
                {t("results.for_citizen")} <strong className="text-ink notranslate" translate="no">{citizen.full_name}</strong> · {citizen.citizen_type}
              </p>
            )}
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={handleReevaluate}
            disabled={isReevaluating}
            className="gap-1.5"
          >
            <RefreshCw className={`h-4 w-4 ${isReevaluating ? "animate-spin" : ""}`} aria-hidden="true" />
            {isReevaluating ? t("results.reevaluating") : t("results.reevaluate_all")}
          </Button>
        </div>
        {reevalError && (
          <div role="alert" className="mt-4 p-3 rounded border border-excl/40 bg-excl-tint/30 text-sm text-excl-ink">
            {reevalError}
          </div>
        )}
      </header>

      {/* Summary Scorecard with Interactive Filter Tabs */}
      <Card className="mb-8">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
          <button
            type="button"
            onClick={() => setActiveTab("ALL")}
            className={`text-start p-3 rounded-md transition-colors ${
              activeTab === "ALL" ? "bg-accent-tint/50 border border-accent/40" : "hover:bg-canvas-subtle"
            }`}
          >
            <p className="font-mono text-xs text-ink-soft mb-1 uppercase tracking-wider">{t("results.total_evaluated_tab")}</p>
            <p className="text-2xl font-bold text-ink mb-0">{total}</p>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab("ELIGIBLE")}
            className={`text-start p-3 rounded-md transition-colors ${
              activeTab === "ELIGIBLE" ? "bg-ok-tint/50 border border-ok/40" : "hover:bg-canvas-subtle"
            }`}
          >
            <p className="font-mono text-xs text-ink-soft mb-1 uppercase tracking-wider flex items-center gap-1">
              <CheckCircle className="h-3 w-3 text-ok" aria-hidden="true" />
              {t("results.eligible_tab")}
            </p>
            <p className="text-2xl font-bold text-ok-ink mb-0">{eligible.length}</p>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab("NEEDED")}
            className={`text-start p-3 rounded-md transition-colors ${
              activeTab === "NEEDED" ? "bg-amber-500/15 border border-amber-500/40" : "hover:bg-canvas-subtle"
            }`}
          >
            <p className="font-mono text-xs text-ink-soft mb-1 uppercase tracking-wider flex items-center gap-1">
              <HelpCircle className="h-3 w-3 text-amber-500" aria-hidden="true" />
              {t("results.info_needed_tab")}
            </p>
            <p className="text-2xl font-bold text-amber-600 mb-0">{informationNeeded.length}</p>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab("NOT_ELIGIBLE")}
            className={`text-start p-3 rounded-md transition-colors ${
              activeTab === "NOT_ELIGIBLE" ? "bg-excl-tint/50 border border-excl/40" : "hover:bg-canvas-subtle"
            }`}
          >
            <p className="font-mono text-xs text-ink-soft mb-1 uppercase tracking-wider flex items-center gap-1">
              <XCircle className="h-3 w-3 text-excl" aria-hidden="true" />
              {t("results.not_eligible_tab")}
            </p>
            <p className="text-2xl font-bold text-excl-ink mb-0">{ineligible.length}</p>
          </button>
        </div>
      </Card>

      {/* Advisory Disclaimer */}
      <div className="mb-6 p-3.5 bg-paper rounded border border-line text-xs text-ink-soft">
        <p className="mb-0 leading-relaxed font-sans">{t("results.disclaimer")}</p>
      </div>

      {/* Simulation Component */}
      {citizenId && (
        <div className="mb-10">
          <EligibilitySimulation citizenId={citizenId} />
        </div>
      )}

      {/* 1. ELIGIBLE SCHEMES SECTION */}
      {(activeTab === "ALL" || activeTab === "ELIGIBLE") && (
        <section className="mb-10" aria-labelledby="eligible-heading">
          <div className="flex items-center gap-2 border-b border-line pb-2.5 mb-4.5">
            <CheckCircle className="h-5 w-5 text-ok" aria-hidden="true" />
            <h2 id="eligible-heading" className="text-2xl mb-0">
              {t("results.eligible_heading")} <span className="font-sans text-sm font-normal text-ink-soft">({eligible.length})</span>
            </h2>
          </div>
          {eligible.length === 0 ? (
            <EmptyState
              title="No evaluated schemes currently match..."
              message="No evaluated schemes currently match your information."
            />
          ) : (
            <div className="space-y-4">
              {eligible.map((item) => {
                const displayScheme = translatedSchemeMap.get(item.scheme.scheme_id) || item.scheme;
                return (
                <Card
                  key={item.scheme.scheme_id}
                  eligible={!item.is_stale}
                  className={item.is_stale ? "border-l-4 border-l-accent" : ""}
                >
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div>
                      <div className="flex flex-wrap items-center gap-2 mb-2">
                        <h3 className="text-xl mb-0">{displayScheme.scheme_name}</h3>
                        <RuleMatchScoreIndicator score={item.rule_match_score} t={t} />
                        <Badge variant="ok">{t("results.eligible")}</Badge>
                        {item.is_stale && <Badge variant="neutral" className="font-semibold">STALE</Badge>}
                      </div>
                      <SchemeMeta scheme={displayScheme} item={item} t={t} />
                    </div>
                    <Button to={`/schemes/${item.scheme.scheme_id}`} variant="secondary" size="sm">
                      {t("elig.view_scheme")}
                    </Button>
                  </div>
                  {item.is_stale ? (
                    <StaleEligibilityWarning t={t} />
                  ) : (
                    <p className="text-sm mt-4 mb-0">{t("results.eligible_meets_req", "Your information meets the stored eligibility requirements.")}</p>
                  )}
                  {(displayScheme.benefit_description || displayScheme.description) && (
                    <p className="text-sm mt-2 mb-0">{displayScheme.benefit_description || displayScheme.description}</p>
                  )}
                  <RecommendationExplanation explanation={item.recommendation_explanation} t={t} />
                  {item.gap_analysis && <GapAnalysisCard gapAnalysis={item.gap_analysis} className="mt-4" />}
                  <SchemeDocuments item={item} t={t} />
                </Card>
                );
              })}
            </div>
          )}
        </section>
      )}

      {/* 2. INFORMATION NEEDED SECTION */}
      {(activeTab === "ALL" || activeTab === "NEEDED") && (
        <section className="mb-10" aria-labelledby="info-needed-heading">
          <div className="flex items-center gap-2 border-b border-line pb-2.5 mb-4.5">
            <HelpCircle className="h-5 w-5 text-amber-500" aria-hidden="true" />
            <h2 id="info-needed-heading" className="text-2xl mb-0">
              {t("results.info_needed_heading")} <span className="font-sans text-sm font-normal text-ink-soft">({informationNeeded.length})</span>
            </h2>
          </div>
          {informationNeeded.length === 0 ? (
            <EmptyState
              title={t("results.no_info_needed_title", "No information needed for other schemes")}
              message={t("results.no_info_needed_msg", "Your profile has sufficient information to evaluate all available schemes.")}
            />
          ) : (
            <div className="space-y-4">
              {informationNeeded.map((item) => {
                const displayScheme = translatedSchemeMap.get(item.scheme.scheme_id) || item.scheme;
                return (
                <Card key={item.scheme.scheme_id} className="border-l-4 border-l-amber-500">
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div>
                      <div className="flex flex-wrap items-center gap-2 mb-2">
                        <h3 className="text-xl mb-0">{displayScheme.scheme_name}</h3>
                        <RuleMatchScoreIndicator score={item.rule_match_score} t={t} />
                        <Badge variant="neutral" className="bg-amber-100 text-amber-800 border-amber-300 font-medium">
                          {t("results.info_needed")}
                        </Badge>
                        {item.is_stale && <Badge variant="neutral" className="font-semibold">STALE</Badge>}
                      </div>
                      <SchemeMeta scheme={displayScheme} item={item} t={t} />
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button to="/check-eligibility" variant="primary" size="sm">
                        {t("results.provide_missing")}
                      </Button>
                      <Button to={`/schemes/${item.scheme.scheme_id}`} variant="secondary" size="sm">
                        {t("elig.view_scheme")}
                      </Button>
                    </div>
                  </div>
                  <div className="mt-4 p-3.5 bg-amber-50/80 dark:bg-amber-950/20 rounded border border-amber-200 dark:border-amber-800 text-xs">
                    <p className="font-semibold text-amber-900 dark:text-amber-200 mb-1 flex items-center gap-1.5">
                      <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0" />
                      {t("results.additional_info")}
                    </p>
                    <p className="text-ink-soft mb-2.5 leading-relaxed">
                      {eligibilityReasonLabel(item.reason, t) || t("results.reason_missing_info", "More profile information is needed to determine eligibility.")}
                    </p>
                    {item.missing_critical_facts && item.missing_critical_facts.length > 0 && (
                      <div>
                        <span className="font-semibold text-xs text-ink-soft block mb-1">
                          {t("gap.missing_info")}:
                        </span>
                        <div className="flex flex-wrap gap-1.5">
                          {item.missing_critical_facts.map((fact, idx) => (
                            <Badge key={idx} variant="neutral" className="bg-white text-ink border border-line text-xs font-sans inline-flex items-center gap-1">
                              <span>{parameterLabel(fact, t)}</span>
                              {parameterLabel(fact).toLowerCase() !== fact.replace(/_/g, " ").toLowerCase() && (
                                <span className="text-ink-soft text-[11px] font-mono inline-flex items-center">
                                  <span>(</span><span>{fact.replace(/_/g, " ")}</span><span>)</span>
                                </span>
                              )}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                  {(displayScheme.benefit_description || displayScheme.description) && (
                    <p className="text-sm mt-3 mb-0">{displayScheme.benefit_description || displayScheme.description}</p>
                  )}
                  <RecommendationExplanation explanation={item.recommendation_explanation} t={t} />
                  {item.gap_analysis && <GapAnalysisCard gapAnalysis={item.gap_analysis} className="mt-4" />}
                  <SchemeDocuments item={item} t={t} />
                </Card>
                );
              })}
            </div>
          )}
        </section>
      )}

      {/* 3. NOT CURRENTLY ELIGIBLE SECTION */}
      {(activeTab === "ALL" || activeTab === "NOT_ELIGIBLE") && (
        <section className="mb-10" aria-labelledby="excluded-heading">
          <div className="flex items-center gap-2 border-b border-line pb-2.5 mb-4.5">
            <XCircle className="h-5 w-5 text-excl" aria-hidden="true" />
            <h2 id="excluded-heading" className="text-2xl mb-0">
              {t("results.not_eligible_heading")} <span className="font-sans text-sm font-normal text-ink-soft">({ineligible.length})</span>
            </h2>
          </div>
          {ineligible.length === 0 ? (
            <EmptyState title={t("results.no_ineligible_title", "All evaluated schemes match your current information.")} />
          ) : (
            <div className="space-y-4">
              {ineligible.map((item) => {
                const isTechError = isTechnicalEvaluationError(item);
                const displayScheme = translatedSchemeMap.get(item.scheme.scheme_id) || item.scheme;

                return (
                  <Card key={item.scheme.scheme_id} className={item.is_stale ? "border-l-4 border-l-accent" : ""}>
                    <div className="flex flex-wrap items-start justify-between gap-4">
                      <div>
                        <div className="flex flex-wrap items-center gap-2 mb-2">
                          <h3 className="text-xl mb-0">{displayScheme.scheme_name}</h3>
                          <RuleMatchScoreIndicator score={item.rule_match_score} t={t} />
                          {isTechError ? (
                            <Badge variant="neutral" className="bg-amber-100 text-amber-800 border-amber-300 font-medium">
                              {t("elig.eval_error_title")}
                            </Badge>
                          ) : (
                            <Badge variant="excl">{t("results.not_eligible")}</Badge>
                          )}
                          {item.is_stale && <Badge variant="neutral" className="font-semibold">STALE</Badge>}
                        </div>
                        <SchemeMeta scheme={displayScheme} item={item} t={t} />
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {!isTechError && (
                          <Button to={`/why-excluded/${citizenId}/${item.scheme.scheme_id}`} variant="secondary" size="sm">
                            {t("results.why_excluded")}
                          </Button>
                        )}
                        <Button to={`/schemes/${item.scheme.scheme_id}`} variant="ghost" size="sm">
                          {t("elig.view_scheme")}
                        </Button>
                      </div>
                    </div>

                    {/* Technical Diagnostic vs Disqualification Presentation */}
                    {isTechError ? (
                      <div className="mt-4 p-3.5 bg-amber-50/80 dark:bg-amber-950/20 rounded border border-amber-200 dark:border-amber-800 text-xs">
                        <div className="flex items-center gap-1.5 mb-1 text-amber-800 font-semibold">
                          <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0" />
                          {t("results.system_notice_title", "System Evaluation Notice:")}
                        </div>
                        <p className="text-ink-soft mb-2 leading-relaxed">
                          {t("results.system_notice_body", "Evaluation could not be completed due to a rule configuration or diagnostic issue. This is a technical system notice and does not indicate you are disqualified.")}
                        </p>
                        {item.reason && (
                          <p className="text-xs text-ink font-mono bg-paper p-2 rounded border border-line mb-2">
                            {item.reason}
                          </p>
                        )}
                        <Button variant="secondary" size="sm" onClick={handleReevaluate} className="text-xs">
                          {t("results.retry_evaluation", "Retry Evaluation")}
                        </Button>
                      </div>
                    ) : item.is_stale ? (
                      <>
                        <StaleEligibilityWarning t={t} />
                        <p className="text-sm text-ink-soft mt-4 mb-2">
                          {t("results.stale_ineligible_msg", "Your previous evaluation found that you did not meet the stored eligibility requirements. Because the scheme rules have changed, this result may no longer be accurate.")}
                        </p>
                      </>
                    ) : (
                      <p className="text-sm text-excl-ink mt-4 mb-2">
                        {t("why_excluded.not_eligible_banner", "You are not currently eligible because this eligibility condition was not satisfied.")}
                      </p>
                    )}

                    {!isTechError && item.reason && <p className="text-sm mb-3">{eligibilityReasonLabel(item.reason, t)}</p>}
                    <RecommendationExplanation explanation={item.recommendation_explanation} t={t} />
                    {item.gap_analysis && <GapAnalysisCard gapAnalysis={item.gap_analysis} className="mt-4 mb-2" />}
                    {item.alternative_schemes && item.alternative_schemes.length > 0 && (
                      <AlternativeSchemesCard
                        alternatives={item.alternative_schemes}
                        targetSchemeId={item.scheme.scheme_id}
                        className="mt-4 mb-2"
                      />
                    )}

                    {!isTechError && (
                      <>
                        <div className="flex flex-wrap items-center gap-2 text-xs text-ink-soft border-t border-line pt-3 mt-3">
                          <span>{t("results.failed_rule_count")} {countFailedRules(item.evaluation_details)}</span>
                        </div>
                        <details className="border-t border-line pt-3">
                          <summary className="cursor-pointer text-sm font-medium text-ink">
                            {t("results.show_failed_rules")}
                          </summary>
                          <div className="mt-3">
                            <RuleEvaluationDetails details={item.evaluation_details} failedOnly />
                          </div>
                        </details>
                      </>
                    )}
                  </Card>
                );
              })}
            </div>
          )}
        </section>
      )}

      {/* Footer Navigation */}
      <div className="flex flex-wrap gap-3 border-t border-line pt-6">
        <Button to="/check-eligibility" variant="primary">
          {t("results.check_again")}
        </Button>
        <Button to="/profile" variant="secondary">
          {t("nav.profile")}
        </Button>
        {citizen?.location?.state && (
          <span className="text-xs text-ink-soft self-center notranslate" translate="no">{t("profile.state")}: {citizen.location.state}</span>
        )}
      </div>
    </div>
  );
}
