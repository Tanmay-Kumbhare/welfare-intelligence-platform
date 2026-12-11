import { useCallback, useEffect, useState } from "react";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import { ErrorState, LoadingState } from "../../components/ui/StatusStates";
import { adminService } from "../../services/api";
import { useLanguage } from "../../i18n/LanguageContext";
import { Link } from "react-router-dom";
import { ArrowRight, FilePlus2 } from "lucide-react";
import AdminPageHeader from "../../components/admin/AdminPageHeader";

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
  const [analytics, setAnalytics] = useState(null);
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
    adminService.analytics().then((response) => setAnalytics(response.data)).catch(() => setAnalytics(null));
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
      <AdminPageHeader title={t("admin.overview", "Overview")} description={t("admin.overview_desc", "Live platform counts and operational review queues.")} actions={<Link to="/admin/sources" className="inline-flex items-center gap-2 rounded-md bg-[#102947] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#1b3b5d]"><FilePlus2 className="h-4 w-4"/>Add government source<ArrowRight className="h-4 w-4"/></Link>} />

      <div className="grid grid-cols-2 md:grid-cols-5 gap-4 mb-4">
        {Object.entries(COUNT_LABELS).map(([key, label]) => (
          <StatCard key={key} value={stats.counts?.[key] ?? 0} label={t(label.key, label.fallback)} />
        ))}
      </div>

      <section className="mb-8" aria-label="Scheme intelligence operations">
        <div className="mb-3 flex items-end justify-between gap-3"><div><h2 className="text-lg font-semibold text-[#102947]">Scheme intelligence operations</h2><p className="text-xs text-slate-500">Live counts from source, discovery, candidate and background job records</p></div><Button to="/admin/intelligence" variant="ghost" size="sm">Open review queue →</Button></div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
          <StatCard value={analytics?.active_sources ?? "—"} label="Active sources"/>
          <StatCard value={analytics?.discovery_candidates ?? "—"} label="Discovered candidates"/>
          <StatCard value={analytics?.snapshots ?? "—"} label="Source snapshots"/>
          <StatCard value={analytics ? analytics.pending_metadata_reviews + analytics.pending_rule_reviews + analytics.pending_extraction_reviews : "—"} label="Pending reviews" emphasis={Boolean(analytics && analytics.pending_metadata_reviews + analytics.pending_rule_reviews + analytics.pending_extraction_reviews)}/>
          <StatCard value={analytics?.active_jobs ?? "—"} label="Active jobs"/>
          <StatCard value={analytics?.failed_jobs ?? "—"} label="Failed jobs" emphasis={(analytics?.failed_jobs ?? 0) > 0}/>
        </div>
      </section>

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

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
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

        <section aria-label="Recent scheme updates">
          <h2 className="text-lg font-semibold text-[#102947] mb-3">Recent scheme updates</h2>
          <Card>
            {analytics?.recent_scheme_updates?.length ? <ul className="divide-y divide-line">{analytics.recent_scheme_updates.map((item) => <li key={item.scheme_id} className="flex justify-between gap-3 py-2.5 text-sm"><Link to={`/admin/schemes/${item.scheme_id}`} className="min-w-0 truncate font-medium text-[#102947] hover:underline">{item.scheme_name}</Link><span className="shrink-0 text-xs text-ink-soft">{item.updated_at ? new Date(item.updated_at).toLocaleDateString() : "No update date"}</span></li>)}</ul> : <p className="py-2 text-sm text-ink-soft">{analytics ? "No scheme update dates recorded." : "Scheme analytics are unavailable."}</p>}
          </Card>
        </section>

        <section aria-label="Recent extraction activity">
          <h2 className="text-lg font-semibold text-[#102947] mb-3">Recent extraction activity</h2>
          <Card>
            {analytics?.recent_extraction_activity?.length ? <ul className="divide-y divide-line">{analytics.recent_extraction_activity.map((item) => <li key={item.run_id} className="flex items-center justify-between gap-3 py-2.5 text-sm"><Link to={`/admin/intelligence?run=${item.run_id}`} className="min-w-0 truncate font-medium text-[#102947] hover:underline">{item.scheme_name}</Link><span className="shrink-0 rounded-full bg-slate-100 px-2 py-1 text-[10px] font-semibold text-slate-600">{item.status.replaceAll("_", " ")}</span></li>)}</ul> : <p className="py-2 text-sm text-ink-soft">{analytics ? "No extraction runs yet." : "Extraction analytics are unavailable."}</p>}
          </Card>
        </section>
      </div>
    </div>
  );
}
