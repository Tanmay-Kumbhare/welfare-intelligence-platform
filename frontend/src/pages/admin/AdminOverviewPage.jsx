import { useCallback, useEffect, useState } from "react";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import { ErrorState, LoadingState } from "../../components/ui/StatusStates";
import { adminService } from "../../services/api";
import { useLanguage } from "../../i18n/LanguageContext";
import { Link } from "react-router-dom";
import { ArrowRight, FilePlus2 } from "lucide-react";

const COUNT_LABELS = {
  users: { key: "admin.count_users", fallback: "User accounts" },
  citizens: { key: "admin.count_citizens", fallback: "Citizen profiles" },
  schemes: { key: "admin.schemes", fallback: "Schemes" },
  submissions: { key: "admin.count_submissions", fallback: "Form submissions" },
  assessments: { key: "admin.count_assessments", fallback: "Eligibility assessments" },
};

function StatCard({ value, label, emphasis }) {
  return (
    <Card>
      <div className="text-center py-2">
        <p className="text-[26px] font-display font-semibold text-ink leading-none mb-1">
          {value ?? "â€”"}
        </p>
        <p className={`text-xs ${emphasis ? "text-accent-ink" : "text-ink-soft"}`}>
          {label}
        </p>
      </div>
    </Card>
  );
}

export default function AdminOverviewPage() {
  const { t } = useLanguage();
  const [stats, setStats] = useState(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    setError("");
    adminService
      .stats()
      .then((response) => setStats(response.data))
      .catch((requestError) =>
        setError(
          requestError?.response?.data?.detail ||
            "Could not load platform statistics."
        )
      );
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  if (error) {
    return (
      <ErrorState title="Unable to load overview" message={error} onRetry={load} />
    );
  }
  if (!stats) {
    return <LoadingState label={t("admin.loading_stats", "Loading platform statistics...")} />;
  }

  // Every number below comes from /admin/stats, which computes it in SQL from
  // stored columns. Nothing is derived from a partial fetch, and the scheme
  // breakdown has no state/category dimension because the model has none.
  const schemes = stats.schemes || {};
  const hasSchemes = (schemes.total ?? 0) > 0;
  const registrations = stats.recent_registrations || [];
  const activity = stats.recent_activity || [];
  const schemeTotal = schemes.total || 0;

  return (
    <div>
      <div className="mb-7 rounded-xl bg-ink text-white p-6 sm:p-8 flex flex-wrap items-end justify-between gap-5">
        <div>
        <p className="text-xs uppercase tracking-[0.16em] text-white/65 mb-2">VidyaSetu · Administration</p>
        <h1 className="text-[30px] mb-2 text-white">{t("admin.overview", "Overview")}</h1>
        <p className="max-w-[60ch] text-white/75">
          {t("admin.overview_desc", "Platform-wide snapshot. Counts are live from the database â€” nothing cached or estimated.")}
        </p>
        </div>
        <Link to="/admin/sources" className="inline-flex items-center gap-2 rounded-md bg-accent px-4 py-2.5 text-sm font-semibold text-white hover:bg-accent-ink"><FilePlus2 className="h-4 w-4" /> Add scheme source <ArrowRight className="h-4 w-4" /></Link>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-5 gap-4 mb-4">
        {Object.entries(COUNT_LABELS).map(([key, label]) => (
          <StatCard key={key} value={stats.counts?.[key] ?? 0} label={t(label.key, label.fallback)} />
        ))}
      </div>

      <section aria-label="Scheme breakdown" className="mb-8">
        <div className="flex items-end justify-between gap-3 mb-3 flex-wrap">
          <div><h2 className="text-xl">Scheme catalogue</h2><p className="text-sm text-ink-soft">Coverage and publication readiness</p></div>
          <Button to="/admin/schemes" variant="ghost" size="sm">Open catalogue →</Button>
        </div>
        {!hasSchemes ? (
          <Card>
            <p className="text-sm text-ink-soft py-2">
              No schemes in the catalogue yet.{" "}
              <Button to="/admin/schemes" variant="ghost" size="sm">
                Add the first scheme â†’
              </Button>
            </p>
          </Card>
        ) : (
          <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
            <StatCard value={schemes.active ?? 0} label="Active" />
            <StatCard value={schemes.inactive ?? 0} label="Inactive / archived" />
            <StatCard value={schemes.verified ?? 0} label="Verified against sources" />
            <StatCard value={schemes.unverified ?? 0} label="Unverified" />
            <StatCard
              value={schemes.active_without_rules ?? 0}
              label="Active without rules â€” need attention"
              emphasis={(schemes.active_without_rules ?? 0) > 0}
            />
          </div>
        )}
        {hasSchemes && <Card className="mt-4"><div className="grid sm:grid-cols-3 gap-5">{[["Verified schemes", schemes.verified ?? 0, "bg-ok"], ["Active schemes", schemes.active ?? 0, "bg-accent"], ["Rules missing", schemes.active_without_rules ?? 0, "bg-excl"]].map(([label, value, color]) => <div key={label}><div className="flex justify-between text-xs mb-2"><span>{label}</span><span className="font-semibold">{value} / {schemeTotal}</span></div><div className="h-2 rounded-full bg-paper overflow-hidden" role="img" aria-label={`${label}: ${value} of ${schemeTotal}`}><div className={`h-full ${color}`} style={{ width: `${Math.min(100, (Number(value) / schemeTotal) * 100)}%` }} /></div></div>)}</div></Card>}
        <p className="mt-3">
          <Button to="/admin/schemes" variant="ghost" size="sm">
            {t("admin.manage_schemes_btn", "Manage schemes â†’")}
          </Button>
        </p>
      </section>

      <div className="grid md:grid-cols-2 gap-6">
        <section aria-label="Recent registrations">
          <h2 className="text-xl mb-3">Recent registrations</h2>
          <Card>
            {registrations.length > 0 ? (
              <ul className="divide-y divide-line">
                {registrations.map((entry, index) => (
                  <li
                    key={entry.email || index}
                    className="flex justify-between gap-4 py-2.5 text-sm"
                  >
                    <span className="text-ink truncate">{entry.email}</span>
                    <span className="text-xs text-ink-soft shrink-0">
                      {new Date(entry.created_at).toLocaleString()}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-ink-soft py-2">No registrations yet.</p>
            )}
          </Card>
        </section>

        <section aria-label="Recent admin activity">
          <h2 className="text-xl mb-3">Recent admin activity</h2>
          <Card>
            {activity.length > 0 ? (
              <ul className="divide-y divide-line">
                {activity.map((entry, index) => (
                  <li key={index} className="py-2.5 text-sm">
                    <div className="flex justify-between gap-3">
                      <span className="text-ink truncate">
                        {entry.action} Â· {entry.entity_type}
                      </span>
                      <span
                        className={`text-xs shrink-0 ${
                          entry.outcome === "DENIED" ? "text-excl-ink" : "text-ink-soft"
                        }`}
                      >
                        {entry.outcome}
                      </span>
                    </div>
                    <p className="text-xs text-ink-soft mt-0.5">
                      {entry.actor_email} Â· {new Date(entry.created_at).toLocaleString()}
                    </p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-ink-soft py-2">
                No admin activity recorded yet.
              </p>
            )}
          </Card>
          <p className="mt-3">
            <Button to="/admin/audit" variant="ghost" size="sm">
              View full audit log â†’
            </Button>
          </p>
        </section>
      </div>
    </div>
  );
}
