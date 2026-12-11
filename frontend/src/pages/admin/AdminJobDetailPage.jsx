import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import Card from "../../components/ui/Card";
import { ErrorState, LoadingState } from "../../components/ui/StatusStates";
import { api } from "../../services/api";

const ACTIVE = new Set(["QUEUED", "RUNNING", "CRAWLING", "DISCOVERING_LINKS", "DOWNLOADING_DOCUMENTS", "IDENTIFYING_SCHEMES", "EXTRACTING", "VALIDATING", "RETRY_WAIT"]);
const when = (value) => value ? new Date(value).toLocaleString() : "—";

export default function AdminJobDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [job, setJob] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [retrying, setRetrying] = useState(false);
  const load = useCallback(async () => {
    try { const response = await api.get(`/admin/jobs/${id}`); setJob(response.data); setError(""); }
    catch { setError("Could not load this job."); }
    finally { setLoading(false); }
  }, [id]);
  const retry = async () => {
    setRetrying(true);
    try { const response = await api.post(`/admin/jobs/${id}/retry`); navigate(`/admin/jobs/${response.data.job_id}`); }
    catch { setError("Could not retry this discovery job."); }
    finally { setRetrying(false); }
  };
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!job || !ACTIVE.has(job.status)) return undefined;
    const timer = window.setInterval(load, 2000);
    return () => window.clearInterval(timer);
  }, [job, load]);
  if (loading) return <LoadingState label="Loading job…" />;
  if (error) return <ErrorState title={error} message="" onRetry={load} />;
  const queuedForLongerThanExpected = job.status === "QUEUED"
    && job.created_at
    && Date.now() - new Date(job.created_at).getTime() > 60_000;
  return <div>
    <Link to="/admin/jobs" className="text-xs text-accent-ink hover:underline">← Background jobs</Link>
    <h1 className="text-[30px] mt-2 mb-4">{job.job_type.replaceAll("_", " ")}</h1>
    {queuedForLongerThanExpected && <p role="status" className="mb-4 rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950">
      This job is still queued and has not been claimed by a worker. The Render backend must be awake with background jobs enabled; this page will keep checking its status.
    </p>}
    {job.job_type === "SOURCE_DISCOVERY" && job.status === "FAILED" && <button className="mb-4 rounded-md bg-accent px-4 py-2 text-sm font-semibold text-white" disabled={retrying} onClick={retry}>{retrying ? "Queueing…" : "Retry discovery"}</button>}
    <Card className="mb-4"><dl className="grid sm:grid-cols-2 gap-4 text-sm">
      <div><dt className="text-ink-soft">Status</dt><dd>{job.status}</dd></div>
      {job.progress && <div><dt className="text-ink-soft">Progress</dt><dd>{job.progress.stage?.replaceAll("_", " ")} · {job.progress.pages_done ?? 0} pages · {job.progress.candidates_found ?? 0} schemes</dd></div>}
      <div><dt className="text-ink-soft">Attempts</dt><dd>{job.attempt_count} / {job.max_attempts}</dd></div>
      <div><dt className="text-ink-soft">Created</dt><dd>{when(job.created_at)}</dd></div>
      <div><dt className="text-ink-soft">Completed</dt><dd>{when(job.completed_at)}</dd></div>
      <div className="sm:col-span-2"><dt className="text-ink-soft">Source</dt><dd className="break-all font-mono text-xs">{job.payload?.source_id}</dd></div>
      {job.last_error && <div className="sm:col-span-2"><dt className="text-ink-soft">Latest failure</dt><dd className="text-excl-ink">{job.last_error}</dd></div>}
    </dl>
    {job.result?.ingestion_run_id && <Link className="inline-block mt-4 text-sm text-accent-ink hover:underline" to={`/admin/ingestion-runs/${job.result.ingestion_run_id}`}>Open ingestion run →</Link>}
    {job.job_type === "SOURCE_DISCOVERY" && <Link className="inline-block mt-4 ml-4 text-sm text-accent-ink hover:underline" to="/admin/discovery">Open discovery results →</Link>}
    {job.result?.extraction_runs_queued > 0 && <Link className="inline-block mt-4 ml-4 text-sm text-accent-ink hover:underline" to="/admin/intelligence">Open extraction reviews →</Link>}
    </Card>
    <h2 className="text-xl mb-3">Attempt history</h2>
    <div className="space-y-3">{(job.attempts || []).map((attempt) => <Card key={attempt.attempt_number} className="!p-4">
      <div className="flex justify-between gap-3"><strong>Attempt {attempt.attempt_number}</strong><span>{attempt.status}</span></div>
      <p className="text-xs text-ink-soft mt-1">Started {when(attempt.started_at)} · completed {when(attempt.completed_at)}</p>
      {attempt.error_detail && <p className="text-sm text-excl-ink mt-2">{attempt.error_detail}</p>}
    </Card>)}</div>
  </div>;
}
