import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import { ErrorState, LoadingState } from "../../components/ui/StatusStates";
import { api } from "../../services/api";

const ACTIVE = new Set(["QUEUED", "RUNNING", "CRAWLING", "DISCOVERING_LINKS", "DOWNLOADING_DOCUMENTS", "IDENTIFYING_SCHEMES", "EXTRACTING", "VALIDATING", "RETRY_WAIT"]);
const when = (value) => value ? new Date(value).toLocaleString() : "—";

export default function AdminJobsPage() {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const response = await api.get("/admin/jobs");
      setItems(response.data?.items || []);
      setError("");
    } catch {
      setError("Could not load background jobs.");
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!items.some((job) => ACTIVE.has(job.status))) return undefined;
    const timer = window.setInterval(load, 2500);
    return () => window.clearInterval(timer);
  }, [items, load]);

  if (loading) return <LoadingState label="Loading background jobs…" />;
  if (error) return <ErrorState title={error} message="" onRetry={load} />;
  return <div>
    <div className="mb-5 flex items-end justify-between gap-3 flex-wrap">
      <div><h1 className="text-[30px] mb-1">Background jobs</h1><p>Durable processing tasks for admin source ingestion. Active jobs refresh automatically.</p></div>
      <Button size="sm" variant="secondary" onClick={load}>Refresh</Button>
    </div>
    <div className="space-y-3">
      {items.length === 0 && <Card>No jobs yet. Queue a source fetch from a source detail page.</Card>}
      {items.map((job) => <Card key={job.job_id} className="!p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0"><Link className="font-medium text-accent-ink hover:underline" to={`/admin/jobs/${job.job_id}`}>{job.job_type.replaceAll("_", " ")} · {job.status}</Link>
            <p className="text-xs text-ink-soft mt-1 font-mono">{job.job_id}</p>
            <p className="text-xs text-ink-soft mt-1">Source {job.payload?.source_id} · {job.attempt_count}/{job.max_attempts} attempts · queued {when(job.created_at)}</p></div>
          {job.result?.ingestion_run_id && <Link className="text-sm text-accent-ink hover:underline" to={`/admin/ingestion-runs/${job.result.ingestion_run_id}`}>Open ingestion run</Link>}
        </div>
        {job.last_error && <p className="text-sm text-excl-ink mt-2">{job.last_error}</p>}
      </Card>)}
    </div>
  </div>;
}
