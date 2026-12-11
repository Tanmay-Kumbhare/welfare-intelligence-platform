import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  HelpCircle,
  Loader2,
  RefreshCw,
  XCircle,
  AlertTriangle,
  ArrowRight,
} from "lucide-react";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";
import Card from "../components/ui/Card";
import { ErrorState, LoadingState } from "../components/ui/StatusStates";
import { useAuth } from "../context/AuthContext";
import {
  authService,
  citizenService,
  eligibilityService,
  formService,
  formSubmissionService,
  recommendationService,
} from "../services/api";
import { clearStoredCitizenId, setStoredCitizenId } from "../utils/citizenStorage";
import { eligibilityReasonLabel } from "../utils/eligibilityReason";
import {
  computeApplicableMap,
  computeProgress,
  storedAnswersByQuestionId,
  percentage,
} from "../components/forms/formLogic";
import { categoryLabel, describeActualValue, describeRequiredValue, documentLabel, parameterLabel, valueLabel } from "../utils/ruleFormat";
import RuleEvaluationDetails from "../components/eligibility/RuleEvaluationDetails";
import { useLanguage } from "../i18n/LanguageContext";
import { useTranslatedForm, useTranslatedSchemes } from "../i18n/useTranslatedData";

const FormSection = lazy(() => import("../components/forms/FormSection"));
const FormProgress = lazy(() => import("../components/forms/FormProgress"));
const ReviewStep = lazy(() => import("../components/forms/ReviewStep"));

const FORM_CODE = "GENERAL_CITIZEN_PROFILE";
const ELIG_CACHE_PREFIX = "vidyasetu.elig_results.";
const FORM_STEP_CACHE_PREFIX = "vidyasetu.elig_step.";

function readSessionJson(key) {
  try {
    if (typeof window === "undefined" || !window.sessionStorage) return null;
    const raw = window.sessionStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function writeSessionJson(key, value) {
  try {
    if (typeof window === "undefined" || !window.sessionStorage) return;
    window.sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore storage quota / private mode failures
  }
}

function removeSessionKey(key) {
  try {
    if (typeof window === "undefined" || !window.sessionStorage) return;
    window.sessionStorage.removeItem(key);
  } catch {
    // Ignore storage errors
  }
}

function extractUnmetConditions(item, t) {
  const conditions = [];
  const seen = new Set();
  const groups = item?.evaluation_details?.groups;

  if (Array.isArray(groups)) {
    for (const group of groups) {
      for (const rule of group?.rules || []) {
        if (rule?.passed) continue;
        const formatted = {
          parameter_name: rule.parameter,
          operator: rule.operator,
          required: rule.required,
          actual: rule.actual,
        };
        const label = parameterLabel(rule.parameter, t);
        const reqText = describeRequiredValue(formatted);
        const isMissing = Boolean(rule.is_missing);
        const actText =
          isMissing && (rule.actual === null || rule.actual === undefined || rule.actual === "")
            ? t("common.not_provided", "Not provided")
            : describeActualValue(formatted);
        const dedupeKey = `${label}|${reqText}|${actText}`;
        if (seen.has(dedupeKey)) continue;
        seen.add(dedupeKey);
        conditions.push({
          key: `${group.group_name || "g"}-${rule.parameter}-${conditions.length}`,
          label,
          reqText,
          actText,
          description: rule.description || "",
        });
      }
    }
  }

  if (conditions.length === 0 && Array.isArray(item?.failed_rules)) {
    for (const desc of item.failed_rules) {
      if (typeof desc === "string" && desc.trim() && !seen.has(desc.trim())) {
        seen.add(desc.trim());
        conditions.push({ key: `fr-${conditions.length}`, text: desc.trim() });
      }
    }
  }

  if (conditions.length === 0 && Array.isArray(item?.failed_mandatory_rules)) {
    for (const desc of item.failed_mandatory_rules) {
      if (typeof desc === "string" && desc.trim() && !seen.has(desc.trim())) {
        seen.add(desc.trim());
        conditions.push({ key: `fmr-${conditions.length}`, text: desc.trim() });
      }
    }
  }

  return conditions;
}

function formatTimestamp(ts, t) {
  if (!ts) return t ? t("elig.just_now", "Just now") : "Just now";
  try {
    const d = new Date(ts);
    return d.toLocaleDateString("en-IN", {
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return String(ts);
  }
}

function answersPayload(answersMap, applicable) {
  return [...answersMap.entries()]
    .map(([question_id, value]) => ({
      question_id,
      // Explicit null clears previously saved answers when a field is hidden or emptied.
      value:
        applicable.get(question_id) === false ||
        value === null ||
        value === undefined ||
        value === "" ||
        (Array.isArray(value) && value.length === 0)
          ? null
          : value,
      source: "USER_INPUT",
    }));
}

function SchemeMeta({ scheme, t }) {
  if (!scheme) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-ink-soft">
      {scheme.department_name && <span className="font-medium text-ink">{scheme.department_name}</span>}
      {scheme.scheme_category && <Badge variant="neutral">{categoryLabel(scheme.scheme_category, t)}</Badge>}
      <Badge variant={scheme.status === "ACTIVE" ? "ok" : "excl"}>
        {t ? t(`status.${scheme.status}`, scheme.status) : scheme.status}
      </Badge>
    </div>
  );
}

function SchemeDocuments({ item, t, language }) {
  if (!item?.scheme_documents || item.scheme_documents.length === 0) return null;
  const missingCount = item.scheme_documents.filter((d) => d.required && d.status !== "VALID").length;

  return (
    <div className="mt-4 pt-4 border-t border-line">
      <h4 className="text-xs font-semibold uppercase tracking-wider text-ink-soft mb-2.5 flex items-center justify-between">
        <span>{t("elig.required_docs", "Required Documents")}</span>
        {item.document_status === "COMPLETE" ? (
          <Badge variant="ok">{t("elig.all_docs_verified", "All Documents Verified ✓")}</Badge>
        ) : (
          <Badge variant="excl">{t("elig.action_needed_count", "Action Needed ({count} Pending)", { count: missingCount })}</Badge>
        )}
      </h4>
      <ul className="space-y-2 mb-3">
        {item.scheme_documents.map((d) => {
          const isValid = d.status === "VALID";
          const isInvalid = d.status === "INVALID" || d.status === "REJECTED";
          const isReviewRequired = d.status === "REVIEW_REQUIRED";
          const isMissing = d.status === "MISSING";
          const docName = language === "en" ? (d.name || documentLabel(d.document_type, t)) : documentLabel(d.document_type, t);
          return (
            <li key={d.document_type} className="text-xs flex items-center justify-between gap-2 p-1.5 rounded bg-surface/50 border border-line/60">
              <div className="flex items-center gap-2">
                {isValid ? (
                  <CheckCircle2 className="h-3.5 w-3.5 text-ok shrink-0" />
                ) : isInvalid ? (
                  <XCircle className="h-3.5 w-3.5 text-excl shrink-0" />
                ) : (
                  <AlertTriangle className="h-3.5 w-3.5 text-amber-500 shrink-0" />
                )}
                <span className="text-ink font-medium">
                  {docName} {!d.required && <span className="text-ink-soft font-normal text-[11px]">({t("common.optional", "Optional")})</span>}
                </span>
              </div>
              <span className={`text-[11px] font-semibold px-2 py-0.5 rounded border ${
                isValid
                  ? "bg-ok-soft/30 text-ok-ink border-ok-soft"
                  : isInvalid
                  ? "bg-excl-soft/30 text-excl-ink border-excl-soft"
                  : "bg-amber-500/15 text-amber-700 border-amber-300"
              }`}>
                {isValid
                  ? `✓ ${t("elig.doc_verified", "Verified")}`
                  : isInvalid
                  ? `✕ ${t("elig.doc_invalid", "Invalid")}`
                  : isReviewRequired
                  ? `⚠ ${t("dash.review_required", "Review Required")}`
                  : isMissing
                  ? `⚠ ${t("elig.doc_missing", "Missing")}`
                  : `⚠ ${t("elig.doc_pending", "Pending")}`}
              </span>
            </li>
          );
        })}
      </ul>
      <Button to="/documents" variant="secondary" size="sm">
        {missingCount > 0 ? t("elig.upload_missing_docs", "Upload Missing Documents") : t("results.view_docs", "View Documents")}
      </Button>
    </div>
  );
}

function MatchScoreBadge({ score, label }) {
  const { t } = useLanguage();
  if (score === null || score === undefined) return null;
  const displayLabel = label || t("elig.rule_match_score", "Rule Match Score");
  const numScore = Math.round(Number(score));

  const isHigh = numScore >= 90;
  const isMed = numScore >= 70 && numScore < 90;

  const barClasses = isHigh ? "bg-ok" : isMed ? "bg-amber-500" : "bg-ink-soft";
  const textClasses = isHigh ? "text-ok-ink font-bold" : isMed ? "text-amber-700 font-bold" : "text-ink font-semibold";

  return (
    <div className="my-2.5 p-2.5 rounded-lg bg-surface-soft/60 border border-line">
      <div className="flex items-center justify-between text-xs font-medium mb-1.5">
        <span className="text-ink font-semibold">{displayLabel}</span>
        <span className={textClasses}>{numScore}%</span>
      </div>
      <div className="w-full bg-line/80 h-2 rounded-full overflow-hidden">
        <div
          className={`h-full rounded-full transition-all duration-300 ${barClasses}`}
          style={{ width: `${Math.min(Math.max(numScore, 0), 100)}%` }}
        />
      </div>
    </div>
  );
}



export default function CheckEligibilityPage() {
  const { t, language } = useLanguage();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const modeParam = searchParams.get("mode"); // 'form' to view questionnaire mode
  const schemeParam = searchParams.get("scheme_id") || "";
  const auth = useAuth();
  const resolveCurrentUser = auth?.resolveCurrentUser;

  // ---------------------------------------------------------------------------
  // ALL HOOKS DEFINED UNCONDITIONALLY AT THE TOP OF THE COMPONENT
  // ---------------------------------------------------------------------------

  // Phase states: loading | unauthenticated | incomplete-profile | ready | results | form | form-error
  const [phase, setPhase] = useState("loading");
  const [citizen, setCitizen] = useState(null);
  const [evaluating, setEvaluating] = useState(false);
  const [resultsData, setResultsData] = useState(null);
  const [showNonMatching, setShowNonMatching] = useState(false);

  // Form Questionnaire states
  const [form, setForm] = useState(null);
  const [submission, setSubmission] = useState(null);
  const [answers, setAnswers] = useState(() => new Map());
  const [currentStep, setCurrentStep] = useState(0);
  const [message, setMessage] = useState("");
  const [saveState, setSaveState] = useState("idle");
  const [isReviewStep, setIsReviewStep] = useState(false);
  const [fieldErrors, setFieldErrors] = useState(() => new Map());
  const [loadKey, setLoadKey] = useState(0);

  const answersRef = useRef(answers);
  const submissionInFlight = useRef(false);
  const evaluatingRef = useRef(false);
  const submittingFormRef = useRef(false);

  useEffect(() => {
    answersRef.current = answers;
  }, [answers]);

  // 1. Initial Load: Authenticated User, Citizen & (when needed) Form Definition
  useEffect(() => {
    let cancelled = false;

    const loadData = async () => {
      let meData;

      try {
        if (resolveCurrentUser) {
          meData = await resolveCurrentUser();
        } else {
          const me = await authService.me();
          meData = me?.data || null;
        }
      } catch (err) {
        if (cancelled) return;
        if (err.response?.status === 401) {
          clearStoredCitizenId();
          setPhase("unauthenticated");
        } else {
          console.error("Unable to load the current user:", err);
          setPhase("form-error");
        }
        return;
      }

      if (cancelled) return;

      if (!meData) {
        clearStoredCitizenId();
        setPhase("unauthenticated");
        return;
      }

      const citizenId = meData.citizen_id;
      if (!citizenId || citizenId === "null" || citizenId === "undefined") {
        clearStoredCitizenId();
        setPhase("incomplete-profile");
        return;
      }

      setStoredCitizenId(citizenId);

      let resolvedCitizen;
      let formDef;

      if (modeParam === "form") {
        const [citRes, formRes] = await Promise.allSettled([
          citizenService.get(citizenId),
          formService.getActive(FORM_CODE),
        ]);
        if (cancelled) return;

        if (citRes.status === "rejected") {
          console.error("Unable to load the citizen profile:", citRes.reason);
          setPhase("form-error");
          return;
        }
        resolvedCitizen = citRes.value.data;

        if (formRes.status === "rejected") {
          console.error("Unable to load the form definition:", formRes.reason);
          setPhase("form-error");
          return;
        }
        formDef = formRes.value.data;
      } else {
        try {
          const res = await citizenService.get(citizenId);
          resolvedCitizen = res.data;
        } catch (err) {
          if (!cancelled) {
            console.error("Unable to load the citizen profile:", err);
            setPhase("form-error");
          }
          return;
        }
      }

      if (cancelled) return;

      setCitizen(resolvedCitizen);
      if (formDef) setForm(formDef);

      if (modeParam === "form") {
        const savedStep = readSessionJson(`${FORM_STEP_CACHE_PREFIX}${citizenId}`);
        if (savedStep && typeof savedStep.currentStep === "number") {
          setCurrentStep(Math.max(0, savedStep.currentStep));
          setIsReviewStep(Boolean(savedStep.isReviewStep));
        }
        setPhase("form");
      } else if (resolvedCitizen.profile_status !== "COMPLETE") {
        setPhase("incomplete-profile");
      } else {
        const cached = readSessionJson(`${ELIG_CACHE_PREFIX}${citizenId}`);
        if (cached?.resultsData) {
          setResultsData(cached.resultsData);
          const targetedInExcluded = Boolean(
            schemeParam &&
              (cached.resultsData.ineligible_schemes || []).some(
                (it) => String(it?.scheme?.scheme_id) === String(schemeParam)
              )
          );
          setShowNonMatching(targetedInExcluded || Boolean(cached.showNonMatching));
          setPhase("results");
        } else {
          setPhase("ready");
        }
      }
    };

    loadData().catch(() => {
      if (!cancelled) setPhase("form-error");
    });

    return () => {
      cancelled = true;
    };
  }, [resolveCurrentUser, loadKey, modeParam, schemeParam]);

  // Reflect reactive logout/expiry cleanly without re-fetching
  useEffect(() => {
    if (auth?.status === "guest") {
      if (citizen?.citizen_id) {
        removeSessionKey(`${ELIG_CACHE_PREFIX}${citizen.citizen_id}`);
        removeSessionKey(`${FORM_STEP_CACHE_PREFIX}${citizen.citizen_id}`);
      }
      setCitizen(null);
      setResultsData(null);
      setShowNonMatching(false);
      setPhase("unauthenticated");
    }
  }, [auth?.status, citizen?.citizen_id]);

  // Persist current results & toggle state per citizen across page switches
  useEffect(() => {
    if (!citizen?.citizen_id || !resultsData) return;
    writeSessionJson(`${ELIG_CACHE_PREFIX}${citizen.citizen_id}`, {
      resultsData,
      showNonMatching,
      updatedAt: Date.now(),
    });
  }, [citizen?.citizen_id, resultsData, showNonMatching]);

  // Persist form step per citizen so switching pages in questionnaire mode keeps position
  useEffect(() => {
    if (phase !== "form" || !citizen?.citizen_id) return;
    writeSessionJson(`${FORM_STEP_CACHE_PREFIX}${citizen.citizen_id}`, {
      currentStep,
      isReviewStep,
    });
  }, [phase, citizen?.citizen_id, currentStep, isReviewStep]);

  // 2. Perform Scheme Eligibility Evaluation on user action or after questionnaire normalization
  const runEligibilityCheck = useCallback(async (activeCitizen = null) => {
    if (evaluatingRef.current) return;
    let targetCitizen =
      activeCitizen && typeof activeCitizen === "object" && activeCitizen.citizen_id && !activeCitizen.nativeEvent
        ? activeCitizen
        : null;
    const cid = targetCitizen?.citizen_id || citizen?.citizen_id;
    if (!cid || cid === "null" || cid === "undefined") return;

    evaluatingRef.current = true;
    setEvaluating(true);
    setMessage("");

    try {
      if (!targetCitizen) {
        if (citizen && citizen.citizen_id === cid && citizen.profile_status === "COMPLETE") {
          targetCitizen = citizen;
        } else {
          const res = await citizenService.get(cid);
          targetCitizen = res.data;
          setCitizen(targetCitizen);
        }
      }

      if (targetCitizen.profile_status !== "COMPLETE") {
        setPhase("incomplete-profile");
        return;
      }

      // Step A: Evaluate schemes against bulk facts in PostgreSQL / Redis
      await eligibilityService.evaluate(targetCitizen.citizen_id);

      // Step B: Fetch formatted recommendations & required documents
      const recRes = await recommendationService.getForCitizen(targetCitizen.citizen_id);
      const targetedInExcluded = Boolean(
        schemeParam &&
          (recRes.data?.ineligible_schemes || []).some(
            (it) => String(it?.scheme?.scheme_id) === String(schemeParam)
          )
      );
      if (targetedInExcluded) {
        setShowNonMatching(true);
      }
      setResultsData(recRes.data);
      setPhase("results");
    } catch (err) {
      console.error("Eligibility check failed:", err);
      const errMsg = err.response?.data?.detail?.message || t("elig.eval_failed", "Unable to complete eligibility check. Please try again.");
      setMessage(errMsg);
    } finally {
      evaluatingRef.current = false;
      setEvaluating(false);
    }
  }, [citizen, t]);

  // 4. Form Evaluation & Submission Helpers for questionnaire mode
  const ensureSubmission = useCallback(async () => {
    if (
      submissionInFlight.current ||
      !citizen?.citizen_id ||
      citizen.citizen_id === "null" ||
      citizen.citizen_id === "undefined"
    ) return null;
    submissionInFlight.current = true;
    try {
      const response = await formSubmissionService.create(FORM_CODE, {
        citizen_id: citizen.citizen_id,
        answers: [],
      });
      return response.data;
    } finally {
      submissionInFlight.current = false;
    }
  }, [citizen]);

  useEffect(() => {
    if (phase !== "form" || !citizen || !form || submission) return;
    let cancelled = false;

    const prefillReq =
      typeof formService.getPrefill === "function"
        ? Promise.resolve(formService.getPrefill(FORM_CODE)).catch(() => null)
        : Promise.resolve(null);

    Promise.all([ensureSubmission(), prefillReq])
      .then(([draft, prefillRes]) => {
        if (cancelled || !draft) return;
        const stored = storedAnswersByQuestionId(draft);
        const prefillValues = prefillRes?.data?.values || {};
        if (Object.keys(prefillValues).length > 0 && Array.isArray(form.sections)) {
          for (const section of form.sections) {
            for (const question of section.questions || []) {
              if (!stored.has(question.question_id)) {
                const val = prefillValues[question.question_code];
                if (val !== undefined && val !== null && val !== "") {
                  stored.set(question.question_id, val);
                }
              }
            }
          }
        }

        setSubmission(draft);
        setAnswers(stored);
      })
      .catch((err) => {
        if (!cancelled) {
          console.error("Unable to create or resume the profile submission:", err);
          setPhase("form-error");
        }
      });

    return () => {
      cancelled = true;
    };
  }, [phase, citizen, form, submission, ensureSubmission]);

  // Derived Form Mappings (Safe with null fallbacks)
  const translatedForm = useTranslatedForm(form);
  const activeForm = translatedForm || form;

  const applicable = useMemo(
    () => (activeForm ? computeApplicableMap(activeForm.sections, answers) : new Map()),
    [activeForm, answers]
  );
  const progress = useMemo(
    () => (activeForm ? computeProgress(activeForm.sections, answers, applicable) : { total: 0, answered: 0, missingRequired: [] }),
    [activeForm, answers, applicable]
  );
  const completion = percentage(progress.answered, progress.total);
  const sectionsCount = form?.sections?.length ?? 0;
  const currentSection = form?.sections?.[currentStep] ?? null;
  const reviewSections = useMemo(
    () =>
      (form?.sections ?? [])
        .map((section) => ({
          section,
          items: section.questions
            .filter((question) => applicable.get(question.question_id) !== false)
            .map((question) => ({
              question,
              value: answers.get(question.question_id),
            })),
        }))
        .filter(({ items }) => items.length > 0),
    [form, applicable, answers],
  );

  // Derived Scheme Results (Safe with null fallbacks)
  const rawEligibleSchemes = useMemo(() => resultsData?.eligible_schemes || [], [resultsData]);
  const rawIneligibleSchemes = useMemo(() => resultsData?.ineligible_schemes || [], [resultsData]);
  const resultSchemeObjects = useMemo(
    () => [...rawEligibleSchemes, ...rawIneligibleSchemes].map((item) => item?.scheme).filter(Boolean),
    [rawEligibleSchemes, rawIneligibleSchemes]
  );
  const translatedResultSchemes = useTranslatedSchemes(resultSchemeObjects);
  const translatedSchemeById = useMemo(
    () => new Map((translatedResultSchemes || []).map((s) => [String(s.scheme_id), s])),
    [translatedResultSchemes]
  );
  const eligibleSchemes = useMemo(() => {
    const mapped = rawEligibleSchemes.map((item) => ({
      ...item,
      scheme: translatedSchemeById.get(String(item.scheme?.scheme_id)) || item.scheme,
    }));
    if (!schemeParam) return mapped;
    return [...mapped].sort((a, b) => {
      const aMatch = String(a.scheme?.scheme_id) === String(schemeParam) ? -1 : 0;
      const bMatch = String(b.scheme?.scheme_id) === String(schemeParam) ? -1 : 0;
      return aMatch - bMatch;
    });
  }, [rawEligibleSchemes, translatedSchemeById, schemeParam]);
  const ineligibleSchemes = useMemo(() => {
    const mapped = rawIneligibleSchemes.map((item) => ({
      ...item,
      scheme: translatedSchemeById.get(String(item.scheme?.scheme_id)) || item.scheme,
    }));
    if (!schemeParam) return mapped;
    return [...mapped].sort((a, b) => {
      const aMatch = String(a.scheme?.scheme_id) === String(schemeParam) ? -1 : 0;
      const bMatch = String(b.scheme?.scheme_id) === String(schemeParam) ? -1 : 0;
      return aMatch - bMatch;
    });
  }, [rawIneligibleSchemes, translatedSchemeById, schemeParam]);

  const answerQuestion = useCallback((question, value) => {
    setAnswers((current) => {
      const next = new Map(current);
      next.set(question.question_id, value);
      return next;
    });
    setFieldErrors((current) => {
      if (!current.has(question.question_id)) return current;
      const next = new Map(current);
      next.delete(question.question_id);
      return next;
    });
    setMessage("");
  }, []);

  const saveAnswers = useCallback(async () => {
    if (!citizen?.citizen_id || !submission?.submission_id || !form) {
      throw new Error("The form draft is not ready to save.");
    }

    const nowApplicable = computeApplicableMap(form.sections, answersRef.current);
    const payload = answersPayload(answersRef.current, nowApplicable);

    setSaveState("saving");
    try {
      const response = await formSubmissionService.update(submission.submission_id, {
        citizen_id: citizen.citizen_id,
        answers: payload,
      });
      setSubmission(response.data);
      return response.data;
    } finally {
      setSaveState("idle");
    }
  }, [citizen, form, submission]);

  const saveAndNavigate = useCallback(
    async (targetStep) => {
      setMessage("");
      try {
        await saveAnswers();
        if (targetStep < 0) {
          setPhase("ready");
        } else if (targetStep >= sectionsCount) {
          setIsReviewStep(true);
        } else {
          setCurrentStep(targetStep);
          setIsReviewStep(false);
        }
      } catch (err) {
        console.error("Unable to save form answers before navigation:", err);
        setMessage("Unable to save your answers. Please try again.");
      }
    },
    [saveAnswers, sectionsCount],
  );

  const goToStep = useCallback(
    (index) => {
      setCurrentStep(Math.min(Math.max(index, 0), Math.max(sectionsCount - 1, 0)));
      window.scrollTo({ top: 0 });
    },
    [sectionsCount]
  );

  const submitFormAndEvaluate = useCallback(async () => {
    if (submittingFormRef.current || evaluatingRef.current) return;
    const citizenId = citizen?.citizen_id;
    if (
      !citizenId ||
      citizenId === "null" ||
      citizenId === "undefined" ||
      !submission?.submission_id
    ) return;
    submittingFormRef.current = true;
    setEvaluating(true);
    try {
      await saveAnswers();
      await formSubmissionService.complete(submission.submission_id, { citizen_id: citizenId });
      await formSubmissionService.normalize(submission.submission_id, { citizen_id: citizenId });

      // Authoritative refresh of the updated citizen after normalization writes canonical facts
      const freshRes = await citizenService.get(citizenId);
      const freshCitizen = freshRes.data;
      setCitizen(freshCitizen);
      await runEligibilityCheck(freshCitizen);
    } catch (err) {
      console.error(err);
      setPhase("form");
      const missingRequired = err.response?.data?.detail?.missing_required;
      if (Array.isArray(missingRequired)) {
        const missingCodes = new Set(missingRequired);
        const errors = new Map();
        let firstMissingStep = null;
        form.sections.forEach((section, sectionIndex) => {
          section.questions.forEach((question) => {
            if (missingCodes.has(question.question_code) || missingCodes.has(question.question_id)) {
              errors.set(question.question_id, "This answer is required.");
              if (firstMissingStep === null) firstMissingStep = sectionIndex;
            }
          });
        });
        setFieldErrors(errors);
        if (firstMissingStep !== null) {
          setCurrentStep(firstMissingStep);
          setIsReviewStep(false);
        }
        setMessage("Some required answers are still missing.");
      } else {
        setMessage("Failed to submit form answers.");
      }
    } finally {
      submittingFormRef.current = false;
      setEvaluating(false);
    }
  }, [citizen, submission, form, saveAnswers, runEligibilityCheck]);

  // ---------------------------------------------------------------------------
  // CONDITIONAL VIEW RENDERING AFTER ALL HOOKS
  // ---------------------------------------------------------------------------

  if (phase === "loading") {
    return <LoadingState label={t("elig.loading", "Loading your profile & eligibility...")} />;
  }

  if (phase === "form-error") {
    return (
      <ErrorState
        title={t("elig.service_error_title", "Unable to load eligibility service")}
        message={t("elig.service_error_msg", "The service is currently reconnecting. Please retry.")}
        onRetry={() => {
          setPhase("loading");
          setLoadKey((k) => k + 1);
        }}
      />
    );
  }

  // 1. Unauthenticated View (Login / Register Gate)
  if (phase === "unauthenticated") {
    return (
      <div className="max-w-xl mx-auto py-12 text-center">
        <Card className="p-8 space-y-4">
          <div className="h-12 w-12 rounded-full bg-surface-soft border border-line text-accent-ink flex items-center justify-center mx-auto mb-2">
            <CheckCircle2 className="h-6 w-6" aria-hidden="true" />
          </div>
          <h1 className="text-2xl font-bold text-ink">{t("elig.gate_title", "Check Your Eligibility")}</h1>
          <p className="text-sm text-ink-soft max-w-md mx-auto leading-relaxed">
            {t("elig.gate_desc", "Sign in to securely check which welfare schemes and scholarships you qualify for based on your canonical citizen profile.")}
          </p>
          <div className="pt-4 flex justify-center">
            <Button to="/login" variant="primary" size="lg" className="px-8">
              {t("elig.login_register", "Login / Register")}
            </Button>
          </div>
        </Card>
      </div>
    );
  }

  // 2. Incomplete Profile View (Profile Completeness Gate)
  if (phase === "incomplete-profile" || (citizen && citizen.profile_status !== "COMPLETE" && phase !== "form" && phase !== "results")) {
    const missing = citizen?.missing_fields?.length
      ? citizen.missing_fields
      : [
          t("elig.missing_edu", "Education Details"),
          t("elig.missing_income", "Annual Income"),
          t("elig.missing_cat", "Social Category"),
          t("elig.missing_loc", "State / Location"),
        ];
    const completionRate = citizen?.profile_completion || 0;

    return (
      <div className="max-w-2xl mx-auto py-8 space-y-6">
        <div>
          <h1 className="text-3xl font-bold text-ink mb-1">{t("elig.complete_title", "Complete Your Profile")}</h1>
          <p className="text-ink-soft text-sm">
            {t("elig.complete_desc", "Add your education, income, category, and location details so we can accurately evaluate scheme eligibility.")}
          </p>
        </div>

        <Card className="p-6 border-l-4 border-l-amber-500">
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <span className="text-sm font-semibold text-ink">{t("elig.profile_completion", "Profile Completion")}</span>
              <span className="text-xs font-bold px-2.5 py-0.5 rounded bg-amber-500/10 text-amber-700 border border-amber-300">
                {completionRate}%
              </span>
            </div>

            <div className="w-full bg-line/80 h-2.5 rounded-full overflow-hidden">
              <div
                className="h-full rounded-full bg-amber-500 transition-all duration-500"
                style={{ width: `${Math.min(Math.max(completionRate, 0), 100)}%` }}
              />
            </div>

            <div className="bg-surface-soft p-4 rounded-lg border border-line space-y-2">
              <p className="text-xs font-semibold text-ink-soft uppercase tracking-wider">
                {t("elig.required_for_elig", "Required for Scheme Eligibility:")}
              </p>
              <ul className="space-y-1.5 text-xs text-ink">
                {missing.map((field, idx) => (
                  <li key={idx} className="flex items-center gap-2">
                    <AlertTriangle className="h-3.5 w-3.5 text-amber-500 shrink-0" />
                    <span>{field}</span>
                  </li>
                ))}
              </ul>
            </div>

            <div className="pt-2 flex items-center justify-between gap-3">
              <Button to="/profile" variant="primary" size="md">
                {t("elig.complete_my_profile", "Complete My Profile")} <ChevronRight className="h-4 w-4 ml-1" />
              </Button>
            </div>
          </div>
        </Card>
      </div>
    );
  }

  // 2. Questionnaire Form View (if mode=form)
  if (phase === "form" && form && !submission) {
    return <LoadingState label="Preparing your saved answers..." />;
  }

  if (phase === "form" && form && (currentSection || isReviewStep)) {
    return (
      <Suspense fallback={<LoadingState label="Loading questionnaire…" />}>
        <div className="max-w-3xl mx-auto py-4">
          <div className="flex items-center justify-between mb-4">
            <Button variant="ghost" size="sm" onClick={() => saveAndNavigate(-1)} disabled={saveState === "saving"}>
              <ChevronLeft className="h-4 w-4 mr-1" /> Back to Profile Summary
            </Button>
            <span className="text-xs text-ink-soft">{isReviewStep ? "Review your answers" : `Section ${currentStep + 1} of ${sectionsCount}`}</span>
          </div>
          <div className="mb-6">
            <h1 className="text-2xl font-bold text-ink mb-1">{isReviewStep ? "Review your answers" : form.form_name}</h1>
            <p className="text-xs text-ink-soft">{isReviewStep ? "Confirm your answers before submitting the profile." : form.description}</p>
            {!isReviewStep && (
              <div className="mt-4">
                <FormProgress
                  sections={form.sections}
                  currentStep={currentStep}
                  applicable={applicable}
                  answers={answers}
                  completionPercentage={completion}
                />
              </div>
            )}
          </div>
          {message && (
            <div className="mb-4">
              <ErrorState title={t("elig.error_title", "Error")} message={message} />
            </div>
          )}
          <Card className="p-6">
            {isReviewStep ? (
              <ReviewStep
                reviewSections={reviewSections}
                onEdit={(index) => {
                  goToStep(index);
                  setIsReviewStep(false);
                }}
              />
            ) : (
              <FormSection
                section={currentSection}
                answers={answers}
                applicable={applicable}
                onAnswerChange={answerQuestion}
                fieldErrors={fieldErrors}
                sectionIndex={currentStep}
                totalSections={sectionsCount}
              />
            )}
            <div className="flex items-center justify-between mt-6 pt-4 border-t border-line">
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  if (isReviewStep) {
                    setIsReviewStep(false);
                  } else if (currentStep > 0) {
                    saveAndNavigate(currentStep - 1);
                  }
                }}
                disabled={saveState === "saving" || (!isReviewStep && currentStep === 0)}
              >
                <ChevronLeft className="h-4 w-4 mr-1" /> {t("common.back", "Back")}
              </Button>
              <div className="flex items-center gap-2">
                {isReviewStep ? (
                  <Button onClick={submitFormAndEvaluate} disabled={evaluating || saveState === "saving"}>
                    {evaluating ? <Loader2 className="h-4 w-4 animate-spin mr-1" /> : null} Submit &amp; Evaluate
                  </Button>
                ) : (
                  <Button
                    onClick={() => saveAndNavigate(currentStep + 1)}
                    disabled={saveState === "saving"}
                  >
                    {saveState === "saving" ? "Saving..." : currentStep < sectionsCount - 1 ? "Next Section" : "Review Answers"}
                    {saveState === "saving" ? null : <ChevronRight className="h-4 w-4 ml-1" />}
                  </Button>
                )}
              </div>
            </div>
          </Card>
        </div>
      </Suspense>
    );
  }

  // 3. Standard Clean Check Eligibility View
  return (
    <div className="max-w-3xl mx-auto py-6 space-y-6">
      {/* Title */}
      <div>
        <h1 className="text-3xl font-bold text-ink mb-1">{t("elig.page_title", "Check Scheme Eligibility")}</h1>
        <p className="text-ink-soft text-sm">
          {t("elig.page_desc", "Instantly evaluate which government welfare schemes and scholarships match your profile.")}
        </p>
      </div>

      {/* Citizen Profile Status Summary Card */}
      {citizen && (
        <Card className="p-6 border-l-4 border-l-brand">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div className="space-y-1.5">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-xs font-bold uppercase tracking-wider text-brand">{t("elig.citizen_profile", "Citizen Profile")}</span>
                <span className="inline-flex items-center gap-1 text-xs font-semibold text-ok-ink bg-ok-soft/30 px-2 py-0.5 rounded-full border border-ok-soft">
                  <Check className="h-3 w-3 text-ok" /> {t("elig.profile_complete_badge", "Profile Complete ✓")}
                </span>
                <span className="text-xs text-ink-soft bg-surface px-2 py-0.5 rounded border border-line notranslate" translate="no">
                  v{citizen.profile_version || 1}
                </span>
              </div>

              <div className="flex flex-wrap items-baseline gap-2">
                <h2 className="text-xl font-bold text-ink notranslate" translate="no">{citizen.full_name}</h2>
                <span className="text-xs text-ink-soft">
                  {citizen.gender ? `${valueLabel(citizen.gender, t)} · ` : ""}{t("elig.dob_prefix", "DOB:")} <span className="notranslate" translate="no">{citizen.date_of_birth || t("common.not_provided", "N/A")}</span>
                </span>
              </div>

              {/* Profile badges */}
              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                {(citizen.profile_types || ["GENERAL"]).map((type) => (
                  <Badge key={type} variant="brand">
                    {valueLabel(type, t)}
                  </Badge>
                ))}
                {citizen.demographic?.social_category && (
                  <Badge variant="neutral">{valueLabel(citizen.demographic.social_category, t)}</Badge>
                )}
                {citizen.location?.state && (
                  <Badge variant="neutral" className="notranslate" translate="no">{citizen.location.state}</Badge>
                )}
                {citizen.demographic?.education_level && (
                  <Badge variant="neutral">{valueLabel(citizen.demographic.education_level, t)}</Badge>
                )}
                {citizen.financial?.is_bpl_card_holder && <Badge variant="ok">BPL</Badge>}
              </div>

              <p className="text-xs text-ink-soft pt-1">
                {t("elig.last_updated", "Last Updated:")}{" "}
                <span className="font-medium text-ink notranslate" translate="no">
                  {formatTimestamp(citizen.updated_at || citizen.created_at || citizen.registration_date, t)}
                </span>
              </p>
            </div>

            <div className="flex flex-col sm:flex-col gap-2 shrink-0">
              <Button
                variant="primary"
                size="lg"
                onClick={() => runEligibilityCheck()}
                disabled={evaluating}
                className="shadow-sm font-semibold"
              >
                {evaluating ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin mr-2" />
                    {t("elig.checking", "Checking...")}
                  </>
                ) : resultsData ? (
                  <>
                    <RefreshCw className="h-4 w-4 mr-2" />
                    {t("elig.recheck", "Re-check Eligibility")}
                  </>
                ) : (
                  <>
                    <CheckCircle2 className="h-4 w-4 mr-2" aria-hidden="true" />
                    {t("home.cta_check", "Check My Eligibility")}
                  </>
                )}
              </Button>

              <Button to="/profile" variant="secondary" size="sm" className="justify-center">
                {t("elig.review_profile", "Review My Profile")}
              </Button>
            </div>
          </div>
        </Card>
      )}

      {/* How Rule-Based Evaluation Works (pre-evaluation strip) */}
      {!resultsData && !evaluating && (
        <section aria-label={t("home.how_it_works", "How it works")} className="pt-2">
          <h2 className="text-base font-semibold text-ink mb-3">
            {t("home.how_it_works", "How it works")}
          </h2>
          <div className="grid sm:grid-cols-3 gap-4">
            <Card className="p-4">
              <span className="inline-flex items-center justify-center h-6 w-6 rounded-full bg-accent-tint text-accent-ink text-xs font-mono font-semibold mb-2">
                1
              </span>
              <h3 className="text-sm font-semibold text-ink mb-1">
                {t("home.step1_title", "Tell us about yourself")}
              </h3>
              <p className="text-xs text-ink-soft mb-0">
                {t("home.step1_body")}
              </p>
            </Card>
            <Card className="p-4">
              <span className="inline-flex items-center justify-center h-6 w-6 rounded-full bg-accent-tint text-accent-ink text-xs font-mono font-semibold mb-2">
                2
              </span>
              <h3 className="text-sm font-semibold text-ink mb-1">
                {t("home.step2_title", "Match against scheme rules")}
              </h3>
              <p className="text-xs text-ink-soft mb-0">
                {t("home.step2_body")}
              </p>
            </Card>
            <Card className="p-4">
              <span className="inline-flex items-center justify-center h-6 w-6 rounded-full bg-accent-tint text-accent-ink text-xs font-mono font-semibold mb-2">
                3
              </span>
              <h3 className="text-sm font-semibold text-ink mb-1">
                {t("home.step3_title", "See clear, rule-by-rule results")}
              </h3>
              <p className="text-xs text-ink-soft mb-0">
                {t("home.step3_body")}
              </p>
            </Card>
          </div>
        </section>
      )}

      {/* Evaluating Status State */}
      {evaluating && (
        <Card className="p-8 text-center bg-brand-soft/10 border border-brand/20">
          <Loader2 className="h-8 w-8 animate-spin text-brand mx-auto mb-3" />
          <h3 className="text-lg font-semibold text-ink">{t("elig.evaluating_title", "Checking your eligibility...")}</h3>
          <p className="text-xs text-ink-soft max-w-md mx-auto mt-1">
            {t("elig.evaluating_desc", "Evaluating active central and state welfare rules against your canonical profile facts.")}
          </p>
        </Card>
      )}

      {/* Error Message */}
      {message && (
        <div>
          <ErrorState title={t("elig.eval_error_title", "Evaluation Error")} message={message} onRetry={() => runEligibilityCheck()} />
        </div>
      )}

      {/* Results Presentation */}
      {resultsData && !evaluating && (
        <div className="space-y-6 pt-2">
          {/* Section: Eligible Schemes */}
          {eligibleSchemes.length > 0 ? (
            <div className="space-y-4">
              <div className="flex items-center justify-between pb-2 border-b border-line">
                <div className="flex items-center gap-2">
                  <CheckCircle2 className="h-5 w-5 text-ok" />
                  <h2 className="text-xl font-bold text-ink">
                    {t("elig.eligible_for_you", "Eligible for You")} <span className="text-sm font-normal text-ink-soft">{t("elig.matching_count", "({count} matching)", { count: eligibleSchemes.length })}</span>
                  </h2>
                </div>
              </div>

              <div className="space-y-4">
                {eligibleSchemes.map((item, index) => (
                  <Card key={item.scheme.scheme_id} eligible className="p-5">
                    <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
                      <div>
                        <div className="flex items-center gap-2 mb-1">
                          <span className="text-xs font-bold text-brand bg-brand-soft/20 px-2 py-0.5 rounded border border-brand/20">
                            #{index + 1}
                          </span>
                          <h3 className="text-lg font-bold text-ink">{item.scheme.scheme_name}</h3>
                        </div>
                        <SchemeMeta scheme={item.scheme} t={t} />
                      </div>
                      <Button to={`/schemes/${item.scheme.scheme_id}`} variant="primary" size="sm">
                        {t("elig.view_scheme", "View Scheme")} <ArrowRight className="h-3.5 w-3.5 ml-1" />
                      </Button>
                    </div>

                    {item.scheme.benefit_description && (
                      <p className="text-xs text-ink mt-2.5 mb-0 leading-relaxed">
                        {item.scheme.benefit_description}
                      </p>
                    )}

                    {/* Eligibility Match Score */}
                    <MatchScoreBadge score={item.match_score} />

                    {/* Required Documents Section */}
                    <SchemeDocuments item={item} t={t} language={language} />
                  </Card>
                ))}
              </div>
            </div>
          ) : (
            /* Zero Matches State */
            <Card className="p-6 border border-line bg-surface">
              <div className="text-center py-4 max-w-md mx-auto">
                <div className="h-12 w-12 rounded-full bg-surface-soft border border-line flex items-center justify-center mx-auto mb-3 text-ink-soft">
                  <HelpCircle className="h-6 w-6" />
                </div>
                <h3 className="text-lg font-bold text-ink mb-1">{t("elig.no_matches_title", "No matching schemes found yet")}</h3>
                <p className="text-xs text-ink-soft mb-4">
                  {t("elig.no_matches_desc", "We checked available schemes against your profile. You may not meet specific criteria for currently published schemes.")}
                </p>

                <div className="text-left bg-surface-soft p-3.5 rounded-lg border border-line text-xs text-ink space-y-1.5 mb-4">
                  <p className="font-semibold text-ink-soft uppercase tracking-wider text-[11px]">{t("elig.possible_reasons", "Possible reasons:")}</p>
                  <p>{t("elig.reason_missing", "• Missing profile information (e.g. academic marks, farmer type)")}</p>
                  <p>{t("elig.reason_edu", "• Required education level or branch criteria")}</p>
                  <p>{t("elig.reason_income", "• Income threshold limits")}</p>
                  <p>{t("elig.reason_cat", "• Social category or location restrictions")}</p>
                </div>

                <Button to="/profile" variant="primary">
                  {t("elig.review_update_profile", "Review & Update Profile")}
                </Button>
              </div>
            </Card>
          )}

          {/* Section: Non-Matching Schemes (Collapsed by Default) */}
          {ineligibleSchemes.length > 0 && (
            <div className="pt-2">
              <button
                type="button"
                onClick={() => setShowNonMatching((prev) => !prev)}
                className="w-full flex items-center justify-between p-3.5 bg-surface-soft hover:bg-line/40 rounded-lg border border-line text-xs font-semibold text-ink-soft hover:text-ink transition-colors"
              >
                <span>{t("elig.why_not_matched", "Why other schemes didn't match ({count})", { count: ineligibleSchemes.length })}</span>
                {showNonMatching ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
              </button>

              {showNonMatching && (
                <div className="mt-3 space-y-3">
                  {ineligibleSchemes.map((item) => {
                    const numScore =
                      item.match_score !== null && item.match_score !== undefined
                        ? Math.round(Number(item.match_score))
                        : null;
                    const unmetConditions = extractUnmetConditions(item, t);
                    const isFocused = Boolean(
                      schemeParam && String(item.scheme?.scheme_id) === String(schemeParam)
                    );
                    return (
                      <Card
                        key={item.scheme.scheme_id}
                        className={`p-4 bg-surface/60 ${isFocused ? "ring-2 ring-brand/50" : ""}`}
                      >
                        <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2">
                          <div>
                            <div className="flex flex-wrap items-center gap-2 mb-0.5">
                              <h4 className="text-sm font-semibold text-ink">{item.scheme.scheme_name}</h4>
                              {numScore !== null && (
                                <span className="text-[11px] font-bold px-2 py-0.5 rounded bg-surface-soft text-ink-soft border border-line">
                                  {t("elig.match_pct", "{score}% Match", { score: numScore })}
                                </span>
                              )}
                            </div>
                            <span className="text-xs text-ink-soft">{item.scheme.department_name}</span>
                          </div>
                          <div className="flex items-center gap-2 shrink-0">
                            {citizen?.citizen_id && (
                              <Button
                                to={`/why-excluded/${citizen.citizen_id}/${item.scheme.scheme_id}`}
                                variant="ghost"
                                size="sm"
                              >
                                {t("results.why_excluded", "Why excluded?")}
                              </Button>
                            )}
                            <Button to={`/schemes/${item.scheme.scheme_id}`} variant="ghost" size="sm">
                              {t("home.view_details", "View Details")}
                            </Button>
                          </div>
                        </div>

                        {unmetConditions.length > 0 ? (
                          <div className="mt-2.5 space-y-1.5">
                            <p className="text-[11px] font-semibold uppercase tracking-wide text-excl-ink mb-0">
                              {t("elig.unmet_conditions", "Eligibility conditions not met:")}
                            </p>
                            <ul className="space-y-1 text-xs text-ink mb-0 pl-0 list-none">
                              {unmetConditions.map((cond) => (
                                <li
                                  key={cond.key}
                                  className="flex flex-wrap items-baseline gap-1.5 bg-surface-soft/80 px-2.5 py-1.5 rounded border border-line/70"
                                >
                                  <span className="font-semibold text-excl-ink">
                                    {cond.label || cond.text}
                                  </span>
                                  {cond.label && (
                                    <span className="text-ink-soft">
                                      — {t("results.requirement", "Requirement")}:{" "}
                                      <strong className="text-ink font-mono">{cond.reqText}</strong>
                                      {" · "}
                                      {t("results.your_value", "Your value")}:{" "}
                                      <strong className="text-ink font-mono">{cond.actText}</strong>
                                    </span>
                                  )}
                                  {cond.description && (
                                    <span className="text-ink-soft block w-full text-[11px]">
                                      {cond.description}
                                    </span>
                                  )}
                                </li>
                              ))}
                            </ul>
                            {item.evaluation_details?.groups?.length > 0 && (
                              <details className="pt-1">
                                <summary className="cursor-pointer text-[11px] font-medium text-ink-soft hover:text-ink">
                                  {t("results.show_failed_rules", "Show failed eligibility rules")}
                                </summary>
                                <div className="mt-2">
                                  <RuleEvaluationDetails details={item.evaluation_details} failedOnly />
                                </div>
                              </details>
                            )}
                          </div>
                        ) : (
                          <p className="text-xs text-excl-ink font-medium mt-2 mb-0">
                            {t("elig.reason_label", "Reason:")}{" "}
                            {eligibilityReasonLabel(item.reason, t) ||
                              t("elig.default_excl_reason", "Eligibility conditions were not satisfied.")}
                          </p>
                        )}
                      </Card>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
