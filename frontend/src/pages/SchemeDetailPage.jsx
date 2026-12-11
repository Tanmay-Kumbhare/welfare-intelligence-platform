import { useEffect, useState } from "react";
import { useParams, Link } from "react-router-dom";
import { ArrowLeft, ArrowUpRight, FileText } from "lucide-react";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";
import Card from "../components/ui/Card";
import { EmptyState, ErrorState, LoadingState } from "../components/ui/StatusStates";
import { useLanguage } from "../i18n/LanguageContext";
import { useTranslatedScheme } from "../i18n/useTranslatedData";
import { schemeService } from "../services/api";
import { getSchemeArtwork } from "../utils/schemeArtwork";
import {
  categoryLabel,
  describeRequiredValue,
  describeRule,
  documentLabel,
  parameterLabel,
} from "../utils/ruleFormat";

function loadScheme(id, setScheme, setStatus) {
  schemeService
    .get(id)
    .then((response) => {
      setScheme(response.data);
      setStatus("ready");
    })
    .catch((error) => {
      setScheme(null);
      setStatus([404, 422].includes(error.response?.status) ? "not-found" : "error");
    });
}

export default function SchemeDetailPage() {
  const { t } = useLanguage();
  const { id } = useParams();
  const [scheme, setScheme] = useState(null);
  const [status, setStatus] = useState("loading");
  const displayScheme = useTranslatedScheme(scheme);

  useEffect(() => {
    loadScheme(id, setScheme, setStatus);
  }, [id]);

  if (status === "loading" || (scheme && scheme.scheme_id !== id)) {
    return <LoadingState label={t("scheme_detail.loading")} />;
  }
  if (status === "not-found") {
    return <EmptyState title={t("scheme_detail.not_found_title")} message={t("scheme_detail.not_found_msg")} action={<Button to="/explore" variant="secondary" size="sm">{t("scheme_detail.back")}</Button>} />;
  }
  if (status === "error") {
    return (
      <ErrorState
        title={t("scheme_detail.error_title")}
        message={t("scheme_detail.error_msg")}
        onRetry={() => {
          setStatus("loading");
          loadScheme(id, setScheme, setStatus);
        }}
      />
    );
  }
  if (!displayScheme) return <EmptyState title={t("scheme_detail.not_found_title")} message={t("scheme_detail.not_found_msg")} />;

  return (
    <div>
      <Link to="/explore" className="inline-flex items-center gap-2 text-sm mb-7">
        <ArrowLeft className="h-4 w-4" aria-hidden="true" /> {t("scheme_detail.back")}
      </Link>

      <header className="border-b border-line pb-7 mb-8">
        <img src={getSchemeArtwork(displayScheme)} alt="" aria-hidden="true" className="mb-6 h-48 w-full max-w-3xl rounded-xl bg-accent-tint object-contain" />
        <div className="flex flex-wrap items-center gap-2 mb-4">
          <Badge variant="neutral">{categoryLabel(displayScheme.scheme_category, t)}</Badge>
          <Badge variant={displayScheme.status === "ACTIVE" ? "ok" : "excl"}>{t(`status.${displayScheme.status}`, displayScheme.status)}</Badge>
          {displayScheme.target_persona && <Badge variant="neutral">{t("scheme_detail.for_citizens", { persona: displayScheme.target_persona.toLowerCase() })}</Badge>}
        </div>
        <h1 className="text-[2rem] leading-tight mb-3">{displayScheme.scheme_name}</h1>
        {displayScheme.department_name && <p className="mb-3">{displayScheme.department_name}</p>}
        {displayScheme.benefit_description && (
          <div className="bg-accent-tint border border-line rounded-sm p-4 max-w-[75ch]">
            <p className="font-mono text-xs text-ink-soft mb-1">{t("scheme_detail.what_you_get")}</p>
            <p className="text-base text-ink mb-0">{displayScheme.benefit_description}</p>
          </div>
        )}
      </header>

      <div className="grid lg:grid-cols-[minmax(0,1.5fr)_minmax(260px,1fr)] gap-8">
        <div className="space-y-8">
          <section>
            <h2 className="text-2xl mb-3">{t("scheme_detail.overview")}</h2>
            {displayScheme.description && <p className="text-base mb-0">{displayScheme.description}</p>}
          </section>

          <section>
            <h2 className="text-2xl mb-3">{t("scheme_detail.criteria")}</h2>
            <p className="text-sm mb-5">
              {t("scheme_detail.criteria_note")} <code className="font-mono text-xs">{displayScheme.group_combining_operator}</code>.
            </p>
            <div className="space-y-4">
              {displayScheme.rule_groups.length === 0 ? (
                <EmptyState title={t("scheme_detail.no_rules")} />
              ) : displayScheme.rule_groups.map((group) => (
                <Card key={group.group_id}>
                  <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line pb-3 mb-4">
                    <h3 className="text-base mb-0">{group.group_name}</h3>
                    <span className="font-mono text-xs text-ink-soft">{t("scheme_detail.rules_operator")} {group.intra_group_operator}</span>
                  </div>
                  <ul className="space-y-4">
                    {group.rules.map((rule) => (
                      <li key={rule.rule_id} className="border-l-2 border-line pl-4">
                        <p className="text-sm text-ink mb-1">{rule.rule_description || describeRule(rule)}</p>
                        <p className="font-mono text-xs text-ink-soft mb-1 wrap-break-word">
                          {parameterLabel(rule.parameter_name, t)} {rule.operator} {rule.required_value}
                          {rule.operator !== "IN" && ` (${describeRequiredValue(rule)})`}
                        </p>
                        {rule.remedy_template && (
                          <p className="text-xs text-ink-soft italic mb-0">
                            {t("scheme_detail.not_met")} {rule.remedy_template}
                          </p>
                        )}
                      </li>
                    ))}
                  </ul>
                </Card>
              ))}
            </div>
          </section>
        </div>

        <aside className="space-y-6">
          <section>
            <h2 className="text-xl mb-3">{t("scheme_detail.required_docs")}</h2>
            {displayScheme.documents.length === 0 ? (
              <EmptyState title={t("scheme_detail.no_docs")} />
            ) : (
              <>
                <Card className="mb-4">
                  <p className="font-mono text-xs text-ink-soft mb-3">{t("scheme_detail.mandatory")}</p>
                  <ul className="space-y-4">
                    {displayScheme.documents.filter((d) => d.mandatory_flag).map((document) => (
                      <li key={document.document_id} className="flex gap-3">
                        <FileText className="h-4 w-4 mt-1 text-accent-ink shrink-0" aria-hidden="true" />
                        <div>
                          <p className="text-sm text-ink mb-1">{documentLabel(document.document_type, t)}</p>
                          {document.description && <p className="text-xs mt-2 mb-0">{document.description}</p>}
                        </div>
                      </li>
                    ))}
                  </ul>
                </Card>
                {displayScheme.documents.filter((d) => !d.mandatory_flag).length > 0 && (
                  <Card>
                    <p className="font-mono text-xs text-ink-soft mb-3">{t("scheme_detail.supporting")}</p>
                    <ul className="space-y-4">
                      {displayScheme.documents.filter((d) => !d.mandatory_flag).map((document) => (
                        <li key={document.document_id} className="flex gap-3">
                          <FileText className="h-4 w-4 mt-1 text-ink-soft shrink-0" aria-hidden="true" />
                          <div>
                            <p className="text-sm text-ink mb-1">{documentLabel(document.document_type, t)}</p>
                            {document.description && <p className="text-xs mt-2 mb-0">{document.description}</p>}
                          </div>
                        </li>
                      ))}
                    </ul>
                  </Card>
                )}
              </>
            )}
          </section>

          <section>
            <h2 className="text-xl mb-3">{t("scheme_detail.official_info")}</h2>
            <Card className="flex flex-col items-start gap-3">
              {displayScheme.official_source_url && (
                <Button href={displayScheme.official_source_url} target="_blank" rel="noreferrer" variant="secondary" size="sm">
                  {t("schemes.official_source")} <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                </Button>
              )}
              {displayScheme.application_url && (
                <Button href={displayScheme.application_url} target="_blank" rel="noreferrer" variant="primary" size="sm">
                  {t("scheme_detail.application_portal")} <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                </Button>
              )}
              {displayScheme.last_verified_at && (
                <p className="text-xs mb-0">{t("scheme_detail.last_verified")} {displayScheme.last_verified_at}</p>
              )}
              {!displayScheme.official_source_url && !displayScheme.application_url && !displayScheme.last_verified_at && (
                <p className="text-sm mb-0">{t("scheme_detail.no_official_info")}</p>
              )}
            </Card>
          </section>
        </aside>
      </div>
    </div>
  );
}
