import { useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { User, FileText, CheckCircle, Clock, AlertCircle, Search, Settings, XCircle } from "lucide-react";
import Card from "../components/ui/Card";
import Button from "../components/ui/Button";
import Badge from "../components/ui/Badge";
import ProfileAuditAlert from "../components/dashboard/ProfileAuditAlert";
import { LoadingState, ErrorState } from "../components/ui/StatusStates";
import { useAuth } from "../context/AuthContext";
import { useLanguage } from "../i18n/LanguageContext";
import { useTranslatedSchemes } from "../i18n/useTranslatedData";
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

  return (
    <div className="max-w-[1000px] mx-auto py-4">
      <header className="mb-8">
        <h1 className="text-3xl font-semibold mb-2">
          {t("dash.welcome_back", { name: citizen.full_name || t("dash.citizen_fallback") })}
        </h1>
        <p className="text-ink-soft">{t("dash.summary_sub")}</p>
      </header>

      {/* Profile Conflict and Stale Fact Audit Alert */}
      <ProfileAuditAlert citizenId={citizen.citizen_id} />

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
                    <Badge key={pt} variant="neutral">{pt.replace(/_/g, " ")}</Badge>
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

        {/* Eligibility Summary */}
        <Card className="flex flex-col">
          <div className="flex items-center gap-3 mb-4">
            <Search className="h-6 w-6 text-accent-ink" />
            <h2 className="text-xl font-medium m-0">{t("dash.eligibility_summary")}</h2>
          </div>
          <div className="flex-1">
            {!recommendations ? (
              <p className="text-ink-soft text-sm">{t("dash.not_checked_yet")}</p>
            ) : (
              <div className="flex gap-8 items-center h-full">
                <div>
                  <p className="text-4xl font-semibold text-ok-ink mb-1">{recommendations.eligible_count}</p>
                  <p className="text-sm text-ink-soft">{t("dash.eligible_schemes")}</p>
                </div>
                <div className="h-12 w-px bg-line" />
                <div>
                  <p className="text-4xl font-semibold text-excl-ink mb-1">{recommendations.ineligible_count}</p>
                  <p className="text-sm text-ink-soft">{t("dash.not_eligible")}</p>
                </div>
              </div>
            )}
          </div>
          <div className="mt-4 pt-4 border-t border-line">
            <Button to={recommendations ? `/results/${citizen.citizen_id}` : "/check-eligibility"} variant={recommendations ? "secondary" : "primary"} size="sm">
              {recommendations ? t("dash.view_all_results") : t("nav.check_eligibility")}
            </Button>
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
                  <ul className="list-disc pl-5 text-sm text-excl-ink space-y-1">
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
