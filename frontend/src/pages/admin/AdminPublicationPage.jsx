import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import AdminPageHeader from "../../components/admin/AdminPageHeader";
import { adminService } from "../../services/api";

export default function AdminPublicationPage() {
  const [params, setParams] = useSearchParams();
  const [bundles, setBundles] = useState([]);
  const [detail, setDetail] = useState(null);
  const [preview, setPreview] = useState(null);
  const [versions, setVersions] = useState([]);
  const [summary, setSummary] = useState("");
  const [confirmPublish, setConfirmPublish] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const selected = params.get("bundle");
  useEffect(() => { setPreview(null); setConfirmPublish(false); }, [selected]);
  const load = useCallback(async () => {
    setLoading(true);
    try {
      const response = await adminService.listSchemeReviewBundles({ page: 1, page_size: 100 });
      const items = response.data?.items || []; setBundles(items);
      const id = selected || items[0]?.bundle_id;
      if (id) {
        if (!selected) setParams({ bundle: id }, { replace: true });
        const detailResponse = await adminService.getSchemeReviewBundle(id);
        const next = detailResponse.data; setDetail(next);
        if (next.scheme_id) {
          const history = await adminService.listSchemePublications(next.scheme_id, { page: 1, page_size: 20 });
          setVersions(history.data?.items || []);
        } else setVersions([]);
      } else setDetail(null);
      setError("");
    } catch (err) { setError(err.response?.data?.detail || "Could not load publication review."); }
    finally { setLoading(false); }
  }, [selected, setParams]);
  useEffect(() => { load(); }, [load]);
  const approve = async () => {
    setBusy(true);
    try { await adminService.reviewSchemeBundle(detail.bundle_id, { decision: "APPROVED", review_notes: "Approved for publication after human review." }); await load(); }
    catch (err) { setError(err.response?.data?.detail || "Bundle approval failed."); }
    finally { setBusy(false); }
  };
  const makePreview = async () => {
    setBusy(true);
    try { const response = await adminService.previewSchemePublication(detail.bundle_id, { change_summary: summary || null }); setPreview(response.data); setConfirmPublish(false); }
    catch (err) { setError(err.response?.data?.detail || "Could not create publication preview."); }
    finally { setBusy(false); }
  };
  const publish = async () => {
    setBusy(true);
    try { await adminService.publishSchemeBundle(detail.bundle_id, { change_summary: summary }); setConfirmPublish(false); await load(); }
    catch (err) { setError(err.response?.data?.detail || "Publication failed."); }
    finally { setBusy(false); }
  };
  const rollback = async (publication) => {
    const reason = window.prompt(`Rollback to publication v${publication.publication_number}. Explain why:`);
    if (!reason || reason.trim().length < 3) return;
    setBusy(true);
    try { await adminService.rollbackSchemePublication(detail.scheme_id, publication.publication_id, { reason: reason.trim() }); await load(); }
    catch (err) { setError(err.response?.data?.detail || "Rollback failed."); }
    finally { setBusy(false); }
  };
  if (loading && !bundles.length) return <div><AdminPageHeader title="Drafts and approvals" description="Loading governed scheme review bundles." breadcrumbs={[{ label: "Scheme intelligence", to: "/admin/intelligence" }]} /><Card><p>Loading review bundles…</p></Card></div>;
  if (!bundles.length && !error) return <div><AdminPageHeader title="Drafts and approvals" description="Review extracted scheme candidates, preview citizen-facing changes, and publish only after an explicit administrator approval." breadcrumbs={[{ label: "Scheme intelligence", to: "/admin/intelligence" }]} /><Card><p>No linked review bundles are available. Approve extracted metadata, document, and rule candidates, then prepare a publication bundle from Scheme Intelligence.</p><Link className="text-accent-ink underline" to="/admin/intelligence">Open extraction review</Link></Card></div>;
  return <div>
    <AdminPageHeader title="Drafts and approvals" description="Approval and publication are separate actions. Each publication creates a governed version; rollback creates another version and preserves history." breadcrumbs={[{ label: "Scheme intelligence", to: "/admin/intelligence" }]} actions={<Button variant="secondary" onClick={load}>Refresh</Button>} />
    {error && <p role="alert" className="mb-4 text-sm text-excl-ink">{error}</p>}
    <div className="grid gap-4 lg:grid-cols-[280px_1fr]"><Card><h2 className="mb-3 font-semibold">Review bundles</h2><div className="space-y-2">{bundles.map((bundle) => <button key={bundle.bundle_id} onClick={() => setParams({ bundle: bundle.bundle_id })} className={`w-full rounded border p-3 text-left ${selected === bundle.bundle_id ? "border-accent bg-accent-tint" : "border-line"}`}><strong className="block text-sm">{bundle.canonical_scheme_name}</strong><span className="text-xs text-ink-soft">{bundle.unified_review_status} · {bundle.overall_validation_status}</span><span className="mt-1 block text-xs">{bundle.is_ready_to_publish ? "Ready for preview" : `${bundle.review_blockers?.length || 0} blockers`}</span></button>)}</div></Card>
      <div className="space-y-4">{detail && <><Card><div className="flex flex-wrap justify-between gap-3"><div><h2 className="text-xl font-semibold">{detail.canonical_scheme_name}</h2><p className="text-sm text-ink-soft">{detail.department_name || "Department unverified"} · {detail.bundle_review_status} · {detail.overall_validation_status}</p></div><span className="rounded-full bg-paper px-3 py-1 text-xs">{detail.unified_review_status}</span></div>{detail.review_blockers?.length > 0 && <div className="mt-4 rounded border border-amber-300 bg-amber-50 p-3"><strong className="text-sm">Review requirements</strong><ul className="mt-2 list-disc pl-5 text-sm">{detail.review_blockers.map((item, i) => <li key={i}>{item}</li>)}</ul></div>}<div className="mt-4 grid gap-3 sm:grid-cols-3 text-sm"><p>Metadata candidates: {detail.metadata_candidates?.length || detail.metadata_count || 0}</p><p>Document candidates: {detail.document_candidates?.length || detail.document_count || 0}</p><p>Eligibility candidates: {detail.eligibility_candidates?.length || detail.eligibility_count || 0}</p></div><div className="mt-4 flex flex-wrap gap-2">{detail.scheme_id && <Link className="self-center text-sm text-accent-ink underline" to={`/admin/schemes/${detail.scheme_id}`}>Open scheme record</Link>}<Button disabled={busy || detail.unified_review_status === "APPROVED"} onClick={approve}>Approve scheme review</Button></div></Card>
        <Card><h2 className="font-semibold">Publication preview</h2><label className="mt-3 block text-sm">Change summary<textarea className="mt-1 w-full rounded border border-line p-3" rows={2} value={summary} onChange={(event) => setSummary(event.target.value)} placeholder="Summarize the reviewed change" /></label><div className="mt-3 flex flex-wrap gap-2"><Button variant="secondary" disabled={busy} onClick={makePreview}>Generate read-only preview</Button>{preview?.can_publish && <Button disabled={busy || summary.trim().length < 3} onClick={() => setConfirmPublish(true)}>Publish approved version</Button>}</div>{preview && <div className="mt-4 space-y-3"><div className={`rounded p-3 text-sm ${preview.can_publish ? "bg-emerald-50" : "bg-amber-50"}`}><strong>{preview.can_publish ? "Ready to publish" : "Publication blocked"}</strong><p className="mb-0 mt-1">{preview.publish_mode} · {preview.will_create_scheme ? "Creates scheme" : `Scheme ${preview.scheme_id || "existing"}`}</p></div>{preview.blockers?.length > 0 && <ul className="list-disc pl-5 text-sm text-excl-ink">{preview.blockers.map((item, i) => <li key={i}>{item}</li>)}</ul>}{preview.warnings?.length > 0 && <ul className="list-disc pl-5 text-sm text-amber-800">{preview.warnings.map((item, i) => <li key={i}>{item}</li>)}</ul>}<div className="space-y-2">{preview.metadata_changes?.map((change) => <p key={change.field} className="rounded border border-line p-2 text-sm"><strong>{change.field}</strong> · {change.action}<br /><span className="text-ink-soft">{JSON.stringify(change.previous_value)} → {JSON.stringify(change.new_value)}</span></p>)}{preview.document_changes?.map((change, i) => <p key={`${change.document_type}-${i}`} className="rounded border border-line p-2 text-sm"><strong>{change.document_name || change.document_type}</strong> · {change.action}</p>)}{preview.rule_summary && <pre className="overflow-auto rounded bg-paper p-3 text-xs">{JSON.stringify(preview.rule_summary, null, 2)}</pre>}</div></div>}</Card>
        {versions.length > 0 && <Card><h2 className="mb-3 font-semibold">Published version history</h2><div className="space-y-2">{versions.map((item) => { const pub = item.publication || item; return <div key={pub.publication_id} className="flex flex-wrap justify-between gap-2 rounded border border-line p-3 text-sm"><div><strong>v{pub.publication_number} · {pub.status}</strong><p className="text-xs text-ink-soft">{pub.change_summary || "No summary"} · {pub.published_at ? new Date(pub.published_at).toLocaleString() : ""}</p></div>{pub.status !== "ACTIVE" && <Button size="sm" variant="secondary" disabled={busy} onClick={() => rollback(pub)}>Restore this version</Button>}</div>; })}</div></Card>}</>}</div>
    </div>
    {confirmPublish && <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-3"><section role="dialog" aria-modal="true" aria-labelledby="confirm-publication" className="w-full max-w-lg rounded-xl bg-white p-5"><h2 id="confirm-publication" className="text-lg font-semibold">Publish this reviewed scheme version?</h2><p className="mt-2 text-sm">Citizens will see the approved information after publication. Existing published versions remain in history.</p><p className="rounded bg-paper p-3 text-sm">{summary}</p><div className="mt-4 flex justify-end gap-2"><Button variant="secondary" onClick={() => setConfirmPublish(false)}>Cancel</Button><Button disabled={busy} onClick={publish}>Confirm publication</Button></div></section></div>}
  </div>;
}
