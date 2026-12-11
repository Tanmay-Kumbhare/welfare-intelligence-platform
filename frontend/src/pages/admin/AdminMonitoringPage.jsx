import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import AdminPageHeader from "../../components/admin/AdminPageHeader";
import { adminService } from "../../services/api";

const when = (value) => value ? new Date(value).toLocaleString() : "Not checked yet";

export default function AdminMonitoringPage() {
  const [summary, setSummary] = useState(null);
  const [changes, setChanges] = useState([]);
  const [selected, setSelected] = useState(null);
  const [comparison, setComparison] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [extractions, setExtractions] = useState({});
  const load = useCallback(async () => {
    try {
      const [stats, rows] = await Promise.all([adminService.listSourceMonitoringSummary(), adminService.listSourceMonitoringChanges({ page: 1, page_size: 50 })]);
      setSummary(stats.data); setChanges(rows.data?.items || []); setError("");
    } catch (err) { setError(err.response?.data?.detail || "Could not load source monitoring."); }
  }, []);
  useEffect(() => { load(); }, [load]);
  const openComparison = async (change) => {
    setSelected(change); setComparison(null);
    try { setComparison((await adminService.getSourceChangeComparison(change.change_id)).data); }
    catch (err) { setError(err.response?.data?.detail || "Could not load snapshot comparison."); }
  };
  const review = async (status) => {
    if (!selected) return;
    setBusy(true);
    try { await adminService.reviewSourceChange(selected.change_id, status); setSelected(null); setComparison(null); await load(); }
    catch (err) { setError(err.response?.data?.detail || "Could not update this alert."); }
    finally { setBusy(false); }
  };
  const queueExtraction = async (candidateId) => {
    setBusy(true);
    try { const result = await adminService.extractDiscoveryCandidate(candidateId); setExtractions((current) => ({ ...current, [candidateId]: result.data })); }
    catch (err) { setError(err.response?.data?.detail || "Could not queue extraction for this changed source."); }
    finally { setBusy(false); }
  };
  return <div>
    <AdminPageHeader title="Source monitoring" description="Scheduled source checks use the registered crawl interval. New and changed snapshots become review alerts; monitoring never publishes citizen-facing changes." breadcrumbs={[{ label: "Sources", to: "/admin/sources" }]} actions={<Button variant="secondary" onClick={load}>Refresh</Button>} />
    {error && <p role="alert" className="mb-4 text-sm text-excl-ink">{error}</p>}
    <div className="mb-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-5">{[["Active sources", summary?.active_sources], ["Queued / running", summary?.sources_queued_or_running], ["Failed checks", summary?.sources_failed], ["New alerts", summary?.new_changes], ["Never checked", summary?.never_checked]].map(([label, value]) => <Card key={label} className="!p-4"><p className="text-xs text-ink-soft">{label}</p><p className="mt-2 text-2xl font-semibold">{value ?? "—"}</p></Card>)}</div>
    <div className="grid gap-5 xl:grid-cols-[minmax(280px,0.8fr)_minmax(0,1.5fr)]">
      <Card><h2 className="mb-3 font-semibold">Registered sources</h2><div className="space-y-3">{summary?.recent_sources?.map((source) => <article key={source.source_id} className="rounded-lg border border-line p-3"><div className="flex justify-between gap-3"><strong className="text-sm">{source.source_name}</strong><span className="text-xs">{source.status}</span></div><p className="mt-1 text-xs text-ink-soft">Every {source.monitor_interval_hours}h · last checked {when(source.last_checked_at)}</p>{source.last_job_id && <Link to={`/admin/jobs/${source.last_job_id}`} className="text-xs text-accent-ink underline">Open latest job</Link>}</article>)}</div></Card>
      <Card><h2 className="mb-3 font-semibold">Change alerts</h2>{!changes.length ? <p className="text-sm text-ink-soft">No source changes have been recorded yet.</p> : <div className="space-y-3">{changes.map((change) => <article key={change.change_id} className="rounded-lg border border-line p-3"><div className="flex flex-wrap justify-between gap-2"><div><strong className="text-sm">{change.source_name}</strong><p className="mt-1 text-xs text-ink-soft">{change.change_type.replaceAll("_", " ")} · {change.materiality.replaceAll("_", " ")} · {when(change.detected_at)}</p></div><span className="rounded-full bg-paper px-2 py-1 text-xs">{change.review_status}</span></div><p className="mt-2 text-sm">{change.summary}</p><div className="mt-3 flex flex-wrap items-center gap-3 text-sm"><button className="text-accent-ink underline" onClick={() => openComparison(change)}>Compare snapshots</button>{change.candidate_id && <><Link className="text-accent-ink underline" to={`/admin/discovery?candidate=${change.candidate_id}`}>Review candidate</Link><Button size="sm" variant="secondary" disabled={busy} onClick={() => queueExtraction(change.candidate_id)}>Re-run extraction</Button>{extractions[change.candidate_id]?.run_id && <Link className="text-accent-ink underline" to={`/admin/intelligence?run=${extractions[change.candidate_id].run_id}`}>Open extraction review</Link>}</>}<Link className="text-accent-ink underline" to={`/admin/snapshots/${change.current_document_id}`}>Open new snapshot</Link></div></article>)}</div>}</Card>
    </div>
    {selected && <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-3" role="presentation" onClick={() => { setSelected(null); setComparison(null); }}><section role="dialog" aria-modal="true" aria-labelledby="comparison-title" className="max-h-[90vh] w-full max-w-5xl overflow-y-auto rounded-xl bg-white p-5" onClick={(event) => event.stopPropagation()}><div className="flex justify-between gap-3"><div><h2 id="comparison-title" className="text-xl font-semibold">Snapshot comparison</h2><p className="text-sm text-ink-soft">The published scheme remains unchanged until an administrator reviews and publishes an update.</p></div><button aria-label="Close comparison" onClick={() => { setSelected(null); setComparison(null); }}>×</button></div>{!comparison ? <p className="mt-5">Loading comparison…</p> : <><div className="mt-4 grid gap-4 md:grid-cols-2">{[["Previous snapshot", comparison.previous], ["Current snapshot", comparison.current]].map(([title, doc]) => <div key={title} className="min-w-0 rounded border border-line p-3"><h3 className="font-semibold">{title}</h3>{doc ? <><p className="text-sm">{doc.document_name} · v{doc.version}</p><p className="break-all text-xs text-ink-soft">{doc.document_url}</p><p className="text-xs">Hash: {doc.content_hash || "unavailable"}</p><pre className="max-h-80 overflow-auto whitespace-pre-wrap text-xs">{doc.excerpt || "No extracted text available."}</pre></> : <p className="text-sm">No earlier snapshot.</p>}</div>)}</div><p className="mt-3 text-xs">Text similarity: {comparison.comparison?.text_similarity ?? "Unavailable"}. This is a review hint, not an automatic decision.</p><div className="mt-4 flex flex-wrap gap-2"><Button disabled={busy} onClick={() => review("REVIEWED")}>Mark reviewed</Button><Button disabled={busy} variant="secondary" onClick={() => review("IGNORED")}>Ignore non-material</Button></div></>}</section></div>}
  </div>;
}
