import { useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { User, FileText, CheckCircle, Clock, AlertCircle, Search, Settings, XCircle, ArrowRight } from "lucide-react";
import Card from "../components/ui/Card";
import Button from "../components/ui/Button";
import Badge from "../components/ui/Badge";
import ProfileAuditAlert from "../components/dashboard/ProfileAuditAlert";
import DashboardAnalytics from "../components/dashboard/DashboardAnalytics";
import { LoadingState, ErrorState } from "../components/ui/StatusStates";
import { useAuth } from "../context/AuthContext";
import { useLanguage } from "../i18n/LanguageContext";
import { useTranslatedSchemes } from "../i18n/useTranslatedData";
import { valueLabel } from "../utils/ruleFormat";
import { authService, citizenService, documentService, recommendationService } from "../services/api";

export default function DashboardPage() {
  const { t } = useLanguage();
  const auth = useAuth();
  const resolveCurrentUser = auth?.resolveCurrentUser;
  const outletContext = useOutletContext() || null;
  const gateCitizen = outletContext?.citizen || null;
  const [data, setData] = useState({
    citizen: null,
    recommendations: null,
    requirements: null
  });
  const [status, setStatus] = useState("loading"); // loading | ready | error | no-citizen
  const previewSchemesRaw = (data.recommendations?.eligible_schemes || []).slice(0, 3).map((item) => item.scheme);
  const translatedPreviewSchemes = useTranslatedSchemes(previewSchemesRaw);

  useEffect(() => {
    let cancelled = false;

    const loadDashboard = async () => {
      try {
        const meData = resolveCurrentUser
          ? await resolveCurrentUser()
          : (await authService.me())?.data;
        if (cancelled) return;

        const citizenId = meData?.citizen_id;
        if (!citizenId) {
          setStatus("no-citizen");
          return;
        }

        const hasGateCitizen = gateCitizen && gateCitizen.citizen_id === citizenId;
        const [citRes, recRes, reqRes] = await Promise.allSettled([
          hasGateCitizen
            ? Promise.resolve({ data: gateCitizen })
            : citizenService.get(citizenId),
          recommendationService.getForCitizen(citizenId),
          documentService.getRequirements(citizenId)
        ]);

        if (cancelled) return;

        if (citRes.status === "rejected") {
          const citErrStatus = citRes.reason?.response?.status;
          if (citErrStatus === 404) {
            setStatus("no-citizen");
          } else {
            setStatus("error");
          }
          return;
        }

        const citizen = citRes.value.data;
        // 404 is fine for recommendations if they haven't evaluated yet
        const recommendations = recRes.status === "fulfilled" ? recRes.value.data : null;
        const requirements = reqRes.status === "fulfilled" ? reqRes.value.data : null;

        if (!citizen) {
          setStatus("no-citizen");
          return;
        }

        setData({ citizen, recommendations, requirements });
        setStatus("ready");
      } catch (err) {
        if (!cancelled) setStatus("error");
      }
    };

    loadDashboard();

    return () => {
      cancelled = true;
    };
  }, [resolveCurrentUser, gateCitizen]);

  if (status === "loading") return <LoadingState label={t("dash.loading")} />;
  if (status === "error") return <ErrorState title={t("dash.error_title")} message={t("dash.error_msg")} />;
  if (status === "no-citizen") {
    return (
      <div className="max-w-[800px] py-8">
        <h1 className="text-3xl mb-4">{t("dash.welcome_new")}</h1>
        <Card>
          <h2 className="text-xl mb-2">{t("gate.complete_profile")}</h2>
          <p className="text-sm text-ink-soft mb-4">{t("dash.complete_profile_prompt")}</p>
          <Button to="/check-eligibility" variant="primary">{t("dash.start_profile")}</Button>
        </Card>
      </div>
    );
  }

  const { citizen, recommendations, requirements } = data;
  
  const isProfileComplete = citizen?.profile_status === "COMPLETE";
  
  // Doc stats
  let reqDocs = 0, validDocs = 0, invalidDocs = 0, reviewDocs = 0, notUploaded = 0;
  let missingRequiredDocs = [];
  
  if (requirements) {
    Object.values(requirements).forEach(reqs => {
      reqs.forEach(req => {
        if (req.required) {
          reqDocs++;
          if (!req.document) {
            notUploaded++;
            missingRequiredDocs.push(req.name);
          } else if (req.document.validation_status === "VALID") {
            validDocs++;
          } else if (req.document.validation_status === "INVALID") {
            invalidDocs++;
            missingRequiredDocs.push(req.name);
          } else if (req.document.validation_status === "REVIEW_REQUIRED") {
            reviewDocs++;
            missingRequiredDocs.push(req.name);
          } else {
            notUploaded++;
            missingRequiredDocs.push(req.name);
          }
        }
      });
    });
  }
  missingRequiredDocs = [...new Set(missingRequiredDocs)];

  const previewSchemeMap = new Map((translatedPreviewSchemes || []).map((s) => [s.scheme_id, s]));
  const docProgressPct = reqDocs > 0 ? Math.round((validDocs / reqDocs) * 100) : 0;
  const profileStepScore = (isProfileComplete ? 50 : 25) + (recommendations ? 25 : 0) + Math.round((docProgressPct / 100) * 25);
  const eligibleCount = recommendations?.eligible_count ?? recommendations?.eligible_schemes?.length ?? 0;
  const needsInfoCount = recommendations?.information_needed_count ?? recommendations?.information_needed_schemes?.length ?? 0;
  const ineligibleCount = recommendations?.ineligible_count ?? recommendations?.ineligible_schemes?.length ?? 0;

  return (
    <div className="max-w-6xl mx-auto">
      <header className="mb-5 flex flex-col sm:flex-row sm:items-end sm:justify-between gap-5 rounded-xl bg-[#0B2C52] text-white px-5 py-6 sm:px-7 sm:py-7 shadow-sm">
        <div>
          <p className="text-xs font-semibold uppercase tracking-[0.16em] text-amber-200 mb-2">{t("dash.dashboard_label", "Your welfare overview")}</p>
          <h1 className="text-2xl sm:text-3xl font-semibold text-white mb-1">
            {t("dash.welcome_back", { name: citizen.full_name || t("dash.citizen_fallback") })}
          </h1>
          <p className="text-sm text-white/80 mb-0">{t("dash.summary_sub")}</p>
        </div>
        <div className="w-full sm:w-64 shrink-0 bg-white/10 border border-white/20 rounded-lg p-3.5">
          <div className="flex items-center justify-between text-xs font-medium text-white mb-2">
            <span>{t("dash.overall_completion")}</span>
            <span className="font-mono text-amber-200">{profileStepScore}%</span>
          </div>
          <div className="w-full h-2 bg-white/20 rounded-full overflow-hidden">
            <div
              className="h-full bg-amber-300 transition-all duration-300"
              style={{ width: `${profileStepScore}%` }}
            />
          </div>
        </div>
      </header>

      <section aria-label={t("dash.summary_sub")} className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-6">
        {[
          { label: t("dash.eligible_schemes_metric", "Eligible schemes"), value: eligibleCount, tone: "text-ok-ink", hint: t("dash.eligible", "Eligible") },
          { label: t("dash.needs_information_metric", "Need more information"), value: needsInfoCount, tone: "text-accent-ink", hint: t("dash.chart_insufficient", "More details needed") },
          { label: t("dash.not_eligible_metric", "Not eligible"), value: ineligibleCount, tone: "text-ink", hint: t("dash.chart_ineligible", "Not eligible") },
          { label: t("dash.documents_pending_metric", "Documents to review"), value: notUploaded + invalidDocs + reviewDocs, tone: "text-accent-ink", hint: t("dash.document_status", "Document status") },
        ].map((metric) => (
          <Card key={metric.label} className="border-line bg-paper-raised p-4 sm:p-5">
            <p className="text-xs sm:text-sm text-ink-soft mb-2">{metric.label}</p>
            <p className={`text-3xl font-semibold tabular-nums mb-1 ${metric.tone}`}>{metric.value}</p>
            <p className="text-xs text-ink-soft mb-0">{metric.hint}</p>
          </Card>
        ))}
      </section>

      {/* Quick Actions & Category Navigation */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-6">
        <Link
          to="/explore"
          className="flex items-center gap-2.5 rounded-sm border border-line bg-paper-raised px-3.5 py-2.5 text-sm font-medium text-ink hover:border-accent hover:bg-surface-soft transition-colors"
        >
          <Search className="h-4 w-4 text-accent-ink shrink-0" aria-hidden="true" />
          <span className="truncate">{t("nav.explore")}</span>
        </Link>
        <Link
          to="/check-eligibility"
          className="flex items-center gap-2.5 rounded-sm border border-line bg-paper-raised px-3.5 py-2.5 text-sm font-medium text-ink hover:border-accent hover:bg-surface-soft transition-colors"
        >
          <CheckCircle className="h-4 w-4 text-ok shrink-0" aria-hidden="true" />
          <span className="truncate">{t("nav.check_eligibility")}</span>
        </Link>
        <Link
          to="/documents"
          className="flex items-center gap-2.5 rounded-sm border border-line bg-paper-raised px-3.5 py-2.5 text-sm font-medium text-ink hover:border-accent hover:bg-surface-soft transition-colors"
        >
          <FileText className="h-4 w-4 text-accent-ink shrink-0" aria-hidden="true" />
          <span className="truncate">{t("nav.documents")}</span>
        </Link>
        <Link
          to="/profile"
          className="flex items-center gap-2.5 rounded-sm border border-line bg-paper-raised px-3.5 py-2.5 text-sm font-medium text-ink hover:border-accent hover:bg-surface-soft transition-colors"
        >
          <Settings className="h-4 w-4 text-accent-ink shrink-0" aria-hidden="true" />
          <span className="truncate">{t("nav.profile")}</span>
        </Link>
      </div>

      {/* Profile Conflict and Stale Fact Audit Alert */}
      <ProfileAuditAlert citizenId={citizen.citizen_id} />

      {/* Persisted Eligibility Analytics */}
      <DashboardAnalytics
        recommendations={recommendations}
        citizenId={citizen.citizen_id}
      />

      <div className="grid md:grid-cols-2 gap-6 mb-6">
        {/* Profile Status */}
        <Card className="flex flex-col">
          <div className="flex items-center gap-3 mb-4">
            <User className="h-6 w-6 text-accent-ink" />
            <h2 className="text-xl font-medium m-0">{t("dash.profile_status")}</h2>
          </div>
          <div className="flex-1">
            <div className="flex items-center gap-2 mb-3">
              {isProfileComplete ? <CheckCircle className="h-5 w-5 text-ok" /> : <AlertCircle className="h-5 w-5 text-excl" />}
              <span className="font-medium text-lg">{isProfileComplete ? t("dash.profile_complete") : t("dash.profile_incomplete")}</span>
            </div>
            {citizen.profile_types && citizen.profile_types.length > 0 && (
              <div className="mb-4">
                <p className="text-xs text-ink-soft mb-2 font-mono uppercase tracking-wider">{t("dash.your_domains")}</p>
                <div className="flex flex-wrap gap-2">
                  {citizen.profile_types.map(pt => (
                    <Badge key={pt} variant="neutral">{valueLabel(pt, t)}</Badge>
                  ))}
                </div>
              </div>
            )}
          </div>
          <div className="mt-4 pt-4 border-t border-line flex gap-3">
            <Button to="/profile" variant="secondary" size="sm">{t("dash.view_edit_profile")}</Button>
            <Button to="/check-eligibility" variant="ghost" size="sm">{t("dash.edit_domains")}</Button>
          </div>
        </Card>

        {/* Next Best Action / Unlock More Schemes */}
        <Card className="flex flex-col">
          <div className="flex items-center gap-3 mb-4">
            <ArrowRight className="h-5 w-5 text-accent-ink" aria-hidden="true" />
            <h2 className="text-xl font-medium m-0">
              {t("dash.next_action_title", "Next Best Action")}
            </h2>
          </div>
          <div className="flex-1">
            {!recommendations ? (
              <>
                <p className="text-sm font-semibold text-ink mb-1.5">
                  {t("dash.next_action_check_title", "Run your first eligibility check")}
                </p>
                <p className="text-sm text-ink-soft mb-0">
                  {t("dash.not_checked_yet")}
                </p>
              </>
            ) : missingRequiredDocs.length > 0 ? (
              <>
                <p className="text-sm font-semibold text-ink mb-1.5">
                  {t("dash.next_action_docs_title", "Unlock more schemes by uploading missing documents")}
                </p>
                <p className="text-sm text-ink-soft mb-3">
                  {t(
                    "dash.next_action_docs_desc",
                    "{count} required document(s) still need upload or verification to complete your applications.",
                    { count: missingRequiredDocs.length }
                  )}
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {missingRequiredDocs.slice(0, 3).map((docName) => (
                    <Badge key={docName} variant="excl">{docName}</Badge>
                  ))}
                </div>
              </>
            ) : (recommendations.information_needed_count || 0) > 0 || !isProfileComplete ? (
              <>
                <p className="text-sm font-semibold text-ink mb-1.5">
                  {t("dash.next_action_profile_title", "Complete your profile to resolve pending schemes")}
                </p>
                <p className="text-sm text-ink-soft mb-0">
                  {t(
                    "dash.next_action_profile_desc",
                    "Adding missing profile details helps confirm whether you qualify for schemes marked Insufficient Information."
                  )}
                </p>
              </>
            ) : (
              <>
                <p className="text-sm font-semibold text-ok-ink mb-1.5">
                  {t("dash.next_action_ready_title", "All eligibility checks and documents are up to date")}
                </p>
                <p className="text-sm text-ink-soft mb-0">
                  {t(
                    "dash.next_action_ready_desc",
                    "Review your matched schemes and official application links in full results."
                  )}
                </p>
              </>
            )}
          </div>
          <div className="mt-4 pt-4 border-t border-line flex flex-wrap gap-2">
            {!recommendations ? (
              <Button to="/check-eligibility" variant="primary" size="sm">
                {t("nav.check_eligibility")}
              </Button>
            ) : missingRequiredDocs.length > 0 ? (
              <Button to="/documents" variant="primary" size="sm">
                {t("dash.upload_now", "Upload Documents")}
              </Button>
            ) : (recommendations.information_needed_count || 0) > 0 || !isProfileComplete ? (
              <Button to="/profile" variant="primary" size="sm">
                {t("dash.view_edit_profile")}
              </Button>
            ) : (
              <Button to={`/results/${citizen.citizen_id}`} variant="secondary" size="sm">
                {t("dash.view_all_results")}
              </Button>
            )}
            {recommendations && (
              <Button to={`/results/${citizen.citizen_id}`} variant="secondary" size="sm">
                {t("dash.view_all_results")}
              </Button>
            )}
          </div>
        </Card>

        {/* Document Status */}
        <Card className="flex flex-col md:col-span-2">
          <div className="flex items-center gap-3 mb-4">
            <FileText className="h-6 w-6 text-accent-ink" />
            <h2 className="text-xl font-medium m-0">{t("dash.document_status")}</h2>
          </div>
          
          {!requirements ? (
            <p className="text-ink-soft text-sm flex-1">{t("dash.no_docs_yet")}</p>
          ) : (
            <div className="flex-1 grid md:grid-cols-2 gap-6">
              <div>
                <p className="text-sm font-medium mb-3">{t("dash.overall_completion")}</p>
                <div className="flex items-center gap-4 text-sm mb-2">
                  <span className="w-40 flex items-center gap-2"><CheckCircle className="h-4 w-4 text-ok" /> {t("dash.valid")}</span>
                  <span className="font-semibold">{validDocs}</span>
                </div>
                <div className="flex items-center gap-4 text-sm mb-2">
                  <span className="w-40 flex items-center gap-2"><XCircle className="h-4 w-4 text-excl" /> {t("dash.invalid")}</span>
                  <span className="font-semibold">{invalidDocs}</span>
                </div>
                <div className="flex items-center gap-4 text-sm mb-2">
                  <span className="w-40 flex items-center gap-2"><Clock className="h-4 w-4 text-accent-ink" /> {t("dash.review_required")}</span>
                  <span className="font-semibold">{reviewDocs}</span>
                </div>
                <div className="flex items-center gap-4 text-sm mb-2">
                  <span className="w-40 flex items-center gap-2"><span className="h-4 w-4 rounded-full border border-ink-soft" /> {t("dash.not_uploaded")}</span>
                  <span className="font-semibold">{notUploaded}</span>
                </div>
              </div>
              
              <div className="bg-surface rounded p-4 border border-line">
                <p className="text-sm font-medium mb-3 flex items-center gap-2">
                  {missingRequiredDocs.length === 0 ? <CheckCircle className="h-4 w-4 text-ok" /> : <AlertCircle className="h-4 w-4 text-excl" />}
                  {missingRequiredDocs.length === 0 ? t("dash.all_docs_complete") : t("dash.docs_attention")}
                </p>
                {missingRequiredDocs.length > 0 && (
                  <ul className="list-disc ps-5 text-sm text-excl-ink space-y-1">
                    {missingRequiredDocs.map(name => (
                      <li key={name}>{name}</li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
          
          <div className="mt-4 pt-4 border-t border-line">
            <Button to="/documents" variant="secondary" size="sm">{t("dash.manage_documents")}</Button>
          </div>
        </Card>

        {/* Recommended Schemes Preview */}
        <Card className="flex flex-col md:col-span-2">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-xl font-medium m-0">{t("dash.recommended_preview")}</h2>
            {recommendations && recommendations.eligible_count > 0 && (
              <Button to={`/results/${citizen.citizen_id}`} variant="ghost" size="sm">{t("home.view_all_schemes")}</Button>
            )}
          </div>
          <div className="flex-1">
            {!recommendations || recommendations.eligible_count === 0 ? (
              <p className="text-ink-soft text-sm">{t("dash.no_eligible_found")}</p>
            ) : (
              <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4">
                {recommendations.eligible_schemes.slice(0, 3).map(item => {
                  const tScheme = previewSchemeMap.get(item.scheme.scheme_id) || item.scheme;
                  return (
                    <div key={item.scheme.scheme_id} className="border border-line rounded p-4 flex flex-col">
                      <h3 className="font-medium text-base mb-2 line-clamp-1" title={tScheme.scheme_name}>{tScheme.scheme_name}</h3>
                      <div className="flex items-center gap-2 text-sm text-ok-ink mb-2">
                        <CheckCircle className="h-4 w-4" /> {t("dash.eligible")}
                      </div>
                      <div className="mt-auto pt-3 border-t border-line text-sm text-ink-soft">
                        {item.document_status === "COMPLETE" ? (
                          <span className="text-ok-ink flex items-center gap-1"><CheckCircle className="h-3 w-3" /> {t("dash.docs_complete")}</span>
                        ) : (
                          <span className="text-excl-ink flex items-center gap-1"><AlertCircle className="h-3 w-3" /> {t("dash.docs_pending")}</span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </Card>

      </div>
    </div>
  );
}
