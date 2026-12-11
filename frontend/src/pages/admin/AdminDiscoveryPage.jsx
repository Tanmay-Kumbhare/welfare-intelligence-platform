import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import { ErrorState, LoadingState } from "../../components/ui/StatusStates";
import { api } from "../../services/api";
import AdminPageHeader from "../../components/admin/AdminPageHeader";

const when = (value) => value ? new Date(value).toLocaleString() : "—";

export default function AdminDiscoveryPage() {
  const [searchParams] = useSearchParams();
  const candidateId = searchParams.get("candidate");
  const [items, setItems] = useState([]);
  const [selected, setSelected] = useState(new Set());
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [extracting, setExtracting] = useState(null);
  const [queuedJobs, setQueuedJobs] = useState({});
  const load = useCallback(async () => {
    try {
      const response = await api.get("/admin/discovery-candidates", { params: { page, page_size: 100, ...(candidateId ? { candidate_id: candidateId } : {}) } });
      setItems(response.data?.items || []);
      setTotal(response.data?.total || 0);
      setError("");
    } catch { setError("Could not load scheme discovery results."); }
    finally { setLoading(false); }
  }, [page, candidateId]);
  useEffect(() => { load(); }, [load]);
  const allSelected = useMemo(() => items.length > 0 && items.every((item) => selected.has(item.candidate_id)), [items, selected]);
  const discoveredDocuments = items.reduce((count, item) => count + (item.documents?.length || 0), 0);
  const snapshottedDocuments = items.reduce((count, item) => count + (item.documents || []).filter((doc) => doc.status === "DOWNLOADED" && doc.source_document_id).length, 0);
  const readySchemes = items.filter((item) => item.processing_status === "READY_FOR_EXTRACTION").length;
  const failedSchemes = items.filter((item) => item.processing_status === "FAILED").length;
  const setDecision = async (candidateIds, review_status) => {
    setSaving(true);
    setError("");
    try {
      await Promise.all(candidateIds.map((candidate_id) => api.patch(`/admin/discovery-candidates/${candidate_id}`, { review_status })));
      setSelected(new Set());
      await load();
    } catch { setError("One or more review updates failed. Refreshing the list may show which changes were saved."); await load(); }
    finally { setSaving(false); }
  };
  const queueExtraction = async (candidateId) => {
    setExtracting(candidateId); setError("");
    try {
      const response = await api.post(`/admin/discovery-candidates/${candidateId}/extract-intelligence`, {});
      setQueuedJobs((current) => ({ ...current, [candidateId]: response.data }));
    } catch (err) { setError(err.response?.data?.detail || "Could not queue scheme extraction."); }
    finally { setExtracting(null); }
  };
  if (loading) return <LoadingState label="Loading discovery results…" />;
  if (error && !items.length) return <ErrorState title={error} message="" onRetry={load} />;
  return <div>
    <AdminPageHeader title="Discovery review" description="Review official pages and documents discovered from registered sources. Discoveries stay separate from the citizen scheme catalogue." breadcrumbs={[{ label: "Sources", to: "/admin/sources" }]} actions={<Button variant="secondary" onClick={load}>Refresh</Button>} />
    {error && <p role="alert" className="mb-4 text-sm text-excl-ink">{error}</p>}
    <div className="mb-4 grid gap-3 sm:grid-cols-3" aria-label="Discovery summary">
      <Card className="!p-4"><p className="text-2xl font-semibold">{total}</p><p className="text-xs text-ink-soft">scheme candidates found</p></Card>
      <Card className="!p-4"><p className="text-2xl font-semibold">{snapshottedDocuments}/{discoveredDocuments}</p><p className="text-xs text-ink-soft">linked documents snapshotted</p></Card>
      <Card className="!p-4"><p className="text-2xl font-semibold">{readySchemes} ready · {failedSchemes} with issues</p><p className="text-xs text-ink-soft">full extraction readiness</p></Card>
    </div>
    <p className="mb-4 text-xs text-ink-soft">A candidate is a scheme page or official document grouped from a registered source. Its snapshots are preserved as evidence. It is not visible to citizens until the administrator completes review and publication.</p>
    {selected.size > 0 && <div className="mb-4 flex items-center gap-2"><span className="text-sm">{selected.size} selected</span>
      <Button size="sm" disabled={saving} onClick={() => setDecision([...selected], "SELECTED")}>Keep selected</Button>
      <Button size="sm" variant="secondary" disabled={saving} onClick={() => setDecision([...selected], "EXCLUDED")}>Exclude selected</Button>
    </div>}
    <div className="mb-3 flex items-center gap-2 text-sm"><input type="checkbox" aria-label="Select all schemes on this page" checked={allSelected} onChange={(event) => setSelected((current) => { const next = new Set(current); for (const item of items) event.target.checked ? next.add(item.candidate_id) : next.delete(item.candidate_id); return next; })} /> Select all on this page <span className="text-ink-soft">· {total} discovered</span></div>
    {!items.length ? <Card><p className="font-semibold">No scheme discoveries yet</p><p className="mt-1 text-sm text-ink-soft">Open a registered source and choose “Discover schemes” to queue a bounded crawl.</p><Link className="mt-3 inline-block text-sm text-accent-ink hover:underline" to="/admin/sources">View sources →</Link></Card> :
      <div className="space-y-3">{items.map((item) => <Card key={item.candidate_id} className="!p-4">
        <div className="flex gap-3">
          <input type="checkbox" aria-label={`Select ${item.scheme_name}`} checked={selected.has(item.candidate_id)} onChange={(event) => setSelected((current) => { const next = new Set(current); event.target.checked ? next.add(item.candidate_id) : next.delete(item.candidate_id); return next; })} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-start justify-between gap-2"><div><h2 className="font-semibold text-ink">{item.scheme_name}</h2><p className="text-xs text-ink-soft">{item.department_name || "Department not identified"} · {item.source_name} · {when(item.discovery_timestamp)}</p></div>
              <div className="flex gap-2 items-center"><span className="rounded-full bg-paper px-2 py-1 text-xs">{item.processing_status.replaceAll("_", " ")}</span><span className="rounded-full bg-paper px-2 py-1 text-xs">{item.match_status.replaceAll("_", " ")}</span></div></div>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs"><a className="text-accent-ink hover:underline" href={item.scheme_url} target="_blank" rel="noopener noreferrer">Open scheme page ↗</a><a className="text-accent-ink hover:underline" href={item.source_url} target="_blank" rel="noopener noreferrer">Open registered source ↗</a><Link className="text-accent-ink hover:underline" to={`/admin/jobs/${item.discovery_job_id}`}>View crawl job</Link>{item.matched_scheme_id && <Link className="text-accent-ink hover:underline" to={`/admin/schemes/${item.matched_scheme_id}`}>{item.match_status === "EXACT_MATCH" ? "Existing scheme" : "Possible duplicate"}</Link>}</div>
            {item.error_detail && <p className="mt-2 text-sm text-excl-ink">{item.error_detail}</p>}
            <div className="mt-3 space-y-1">{item.documents?.map((doc) => <div key={doc.discovery_document_id} className="flex flex-wrap gap-x-3 text-xs"><a className="text-accent-ink hover:underline break-all" href={doc.document_url} target="_blank" rel="noopener noreferrer">{doc.document_title || doc.document_url} ↗</a><span>{doc.document_type.replaceAll("_", " ")} · {doc.status}</span>{doc.source_document_id && <Link className="text-accent-ink hover:underline" to={`/admin/snapshots/${doc.source_document_id}`}>Snapshot</Link>}{doc.error_detail && <span className="text-excl-ink">{doc.error_detail}</span>}</div>)}</div>
            <div className="mt-3 flex flex-wrap gap-2"><Button size="sm" disabled={saving || item.review_status === "SELECTED"} onClick={() => setDecision([item.candidate_id], "SELECTED")}>Keep for review</Button><Button size="sm" variant="secondary" disabled={saving || item.review_status === "EXCLUDED"} onClick={() => setDecision([item.candidate_id], "EXCLUDED")}>Exclude</Button><Button size="sm" disabled={extracting === item.candidate_id || item.review_status === "EXCLUDED" || !item.documents?.some((doc) => doc.status === "DOWNLOADED" && doc.source_document_id)} onClick={() => queueExtraction(item.candidate_id)}>{extracting === item.candidate_id ? "Queueing…" : "Extract scheme intelligence"}</Button><span className="self-center text-xs text-ink-soft">Review: {item.review_status}</span></div>
            {queuedJobs[item.candidate_id] && <p className="mt-2 text-xs">Extraction queued: <Link className="text-accent-ink hover:underline" to={`/admin/intelligence?run=${queuedJobs[item.candidate_id].run_id}`}>open review run</Link> · <Link className="text-accent-ink hover:underline" to={`/admin/jobs/${queuedJobs[item.candidate_id].job.job_id}`}>track job</Link></p>}
          </div>
        </div>
      </Card>)}</div>}
    {total > 100 && <div className="mt-5 flex items-center justify-between text-sm"><Button variant="secondary" disabled={page <= 1} onClick={() => setPage((current) => current - 1)}>Previous</Button><span>Page {page} of {Math.ceil(total / 100)}</span><Button variant="secondary" disabled={page >= Math.ceil(total / 100)} onClick={() => setPage((current) => current + 1)}>Next</Button></div>}
  </div>;
}
