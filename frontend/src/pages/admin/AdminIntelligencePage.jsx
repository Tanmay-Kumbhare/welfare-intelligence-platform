import { useCallback, useEffect, useState } from "react";
import { useSearchParams, Link, useNavigate } from "react-router-dom";
import Card from "../../components/ui/Card";
import Button from "../../components/ui/Button";
import { ErrorState, LoadingState } from "../../components/ui/StatusStates";
import { adminService, api } from "../../services/api";
import AdminPageHeader from "../../components/admin/AdminPageHeader";

const editable = ["scheme_name", "department_name", "objectives", "description", "plain_language_explanation", "benefit_description", "application_procedure", "application_url"];

export default function AdminIntelligencePage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [runs, setRuns] = useState([]);
  const [snapshotRuleCandidates, setSnapshotRuleCandidates] = useState([]);
  const [detail, setDetail] = useState(null);
  const [draft, setDraft] = useState({});
  const [ruleCandidates, setRuleCandidates] = useState([]);
  const [documentDrafts, setDocumentDrafts] = useState({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const selected = params.get("run");
  const load = useCallback(async () => {
    setLoading(true);
    try {
      const response = await api.get("/admin/scheme-intelligence/runs", { params: { limit: 100 } });
      const rows = response.data?.items || [];
      setRuns(rows);
      const manualResponse = await api.get("/admin/rule-candidates", { params: { page: 1, page_size: 100 } }).catch(() => ({ data: { items: [] } }));
      const runRuleIds = new Set(rows.flatMap((item) => item.result?.eligibility_candidate_ids || []));
      setSnapshotRuleCandidates((manualResponse.data?.items || []).filter((candidate) => !runRuleIds.has(candidate.candidate_id)));
      const run = rows.find((item) => item.run_id === selected) || rows[0];
      if (run && run.run_id !== selected) setParams({ run: run.run_id }, { replace: true });
      const candidateId = run?.result?.metadata_candidate_ids?.[0];
      if (candidateId) {
        const candidate = await api.get(`/admin/metadata-candidates/${candidateId}`);
        setDetail(candidate.data);
        setDraft(Object.fromEntries(editable.map((key) => [key, candidate.data[key] || ""])));
        setDocumentDrafts(Object.fromEntries((candidate.data.documents || []).map((doc) => [doc.doc_candidate_id, { document_name: doc.document_name || "", description: doc.description || "", requirement_level: doc.requirement_level || "UNSPECIFIED" }])));
      } else { setDetail(null); setDocumentDrafts({}); }
      const ruleIds = run?.result?.eligibility_candidate_ids || [];
      const rules = await Promise.allSettled(ruleIds.map((id) => api.get(`/admin/rule-candidates/${id}`)));
      setRuleCandidates(rules.filter((result) => result.status === "fulfilled").map((result) => result.value.data));
      setError("");
    } catch (err) { setError(err.response?.data?.detail || "Could not load scheme intelligence review."); }
    finally { setLoading(false); }
  }, [selected, setParams]);
  useEffect(() => { load(); }, [load]);
  const save = async () => {
    if (!detail) return;
    setSaving(true);
    try { const response = await api.patch(`/admin/metadata-candidates/${detail.candidate_id}`, draft); setDetail(response.data); setError(""); }
    catch (err) { setError(err.response?.data?.detail || "Could not save corrections."); }
    finally { setSaving(false); }
  };
  const review = async (decision) => {
    if (!detail) return;
    setSaving(true);
    try { await api.post(`/admin/metadata-candidates/${detail.candidate_id}/review`, { decision, review_notes: "Reviewed in scheme intelligence workflow" }); await load(); }
    catch (err) { setError(err.response?.data?.detail || "Could not update review status."); }
    finally { setSaving(false); }
  };
  const retry = async () => {
    if (!run) return;
    setSaving(true);
    try { const response = await api.post(`/admin/scheme-intelligence/runs/${run.run_id}/retry`); setParams({ run: response.data.run_id }); await load(); }
    catch (err) { setError(err.response?.data?.detail || "Could not retry extraction."); }
    finally { setSaving(false); }
  };
  const saveDocument = async (docId) => {
    setSaving(true);
    try { await api.patch(`/admin/document-candidates/${docId}`, documentDrafts[docId]); await load(); }
    catch (err) { setError(err.response?.data?.detail || "Could not save document corrections."); }
    finally { setSaving(false); }
  };
  const reviewDocument = async (docId, decision) => {
    setSaving(true);
    try { await api.post(`/admin/document-candidates/${docId}/review`, { decision, review_notes: "Reviewed in scheme intelligence workflow" }); await load(); }
    catch (err) { setError(err.response?.data?.detail || "Could not update document review status."); }
    finally { setSaving(false); }
  };
  const preparePublication = async () => {
    if (!detail) return;
    setSaving(true);
    try {
      const response = await adminService.linkSchemeCandidates({
        canonical_scheme_name: detail.scheme_name,
        official_scheme_identifier: detail.official_scheme_identifier || undefined,
        department_name: detail.department_name || undefined,
        metadata_candidate_ids: [detail.candidate_id],
        eligibility_candidate_ids: ruleCandidates.map((item) => item.candidate_id),
        include_linked_children: true,
        link_notes: `Prepared from extraction run ${run?.run_id || ""}`,
      });
      navigate(`/admin/publication?bundle=${response.data.bundle?.bundle_id}`);
    } catch (err) { setError(err.response?.data?.detail || "Could not prepare the publication review bundle."); }
    finally { setSaving(false); }
  };
  if (loading && !runs.length) return <LoadingState label="Loading scheme intelligence…" />;
  if (error && !runs.length) return <ErrorState title={error} message="" onRetry={load} />;
  const run = runs.find((item) => item.run_id === selected) || runs[0];
  const result = run?.result;
  return <div>
    <AdminPageHeader title="Scheme intelligence review" description="Review extracted objectives, eligibility, benefits, documents and source evidence. Changes remain candidate data; this workflow never publishes to the citizen portal." breadcrumbs={[{ label: "Discovery", to: "/admin/discovery" }]} actions={<Button variant="secondary" onClick={load}>Refresh</Button>} />
    {error && <p role="alert" className="mb-4 text-sm text-excl-ink">{error}</p>}
    {!runs.length ? (snapshotRuleCandidates.length ? <Card><h2 className="font-semibold">Rules extracted directly from snapshots</h2><p className="mt-1 text-sm text-ink-soft">These rule candidates are reviewable below, but a rules-only extraction does not identify all scheme details needed to publish a new scheme. The discovery workflow captures associated pages and documents, then prepares the full scheme package under its extracted name.</p><div className="mt-4 space-y-3">{snapshotRuleCandidates.map((candidate) => <article key={candidate.candidate_id} className="rounded-lg border border-line p-3"><div className="flex flex-wrap items-start justify-between gap-2"><div><h3 className="text-sm font-semibold">{candidate.scheme_name || candidate.document_name || "Scheme name pending review"}</h3><p className="mt-1 text-xs text-ink-soft">{candidate.parameter_name} {candidate.operator} {candidate.required_value} · {candidate.status}</p></div><Link className="text-sm text-accent-ink hover:underline" to={`/admin/snapshots/${candidate.source_document_id}`}>Open snapshot →</Link></div><blockquote className="mt-2 border-l-2 border-accent pl-3 text-xs text-ink-soft">{candidate.source_text}</blockquote></article>)}</div><div className="mt-4 flex flex-wrap gap-4 text-sm"><Link className="text-accent-ink hover:underline" to="/admin/rule-candidates">Review extracted rules →</Link><Link className="text-accent-ink hover:underline" to="/admin/discovery">Open discovery review →</Link></div></Card> : <Card><p>No extraction runs or snapshot rule candidates yet.</p><p className="mt-1 text-sm text-ink-soft">Register a government source and run discovery. Once snapshots are saved, extraction creates a review package with the scheme name, benefits, documents, and rules.</p><Link className="mt-2 inline-block text-accent-ink" to="/admin/discovery">Open discovery review →</Link></Card>) : <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
      <Card><h2 className="mb-3 font-semibold">Runs</h2><div className="space-y-2">{runs.map((item) => <button key={item.run_id} className={`w-full rounded border p-3 text-left text-sm ${item.run_id === run?.run_id ? "border-accent bg-accent-tint" : "border-line"}`} onClick={() => setParams({ run: item.run_id })}><span className="block font-medium">{item.status.replaceAll("_", " ")}</span><span className="text-xs text-ink-soft">{new Date(item.created_at).toLocaleString()}</span></button>)}</div></Card>
      <div className="space-y-4">
        <Card><div className="flex flex-wrap justify-between gap-3"><div><h2 className="font-semibold">{result?.source_documents?.length ? "Review package" : "Extraction progress"}</h2><p className="text-sm text-ink-soft">{run?.status.replaceAll("_", " ")} · {run?.progress?.stage || "queued"}</p></div><div className="flex flex-wrap gap-3"><Link className="self-center text-sm text-accent-ink hover:underline" to={`/admin/jobs/${run?.job_id}`}>View background job →</Link>{run?.status === "FAILED" && <Button size="sm" disabled={saving} onClick={retry}>Retry extraction</Button>}{detail && <Button size="sm" disabled={saving} onClick={preparePublication}>Prepare approval package</Button>}</div></div>
          {result && <div className="mt-4 grid gap-3 sm:grid-cols-3"><div className="rounded border p-3"><span className="text-xs text-ink-soft">Completeness</span><p className="text-xl font-semibold">{result.completeness_percent}%</p></div><div className="rounded border p-3"><span className="text-xs text-ink-soft">Sources processed</span><p className="text-xl font-semibold">{result.source_documents?.length || 0}</p></div><div className="rounded border p-3"><span className="text-xs text-ink-soft">Extraction providers</span><p className="font-semibold">{result.provider?.join(", ")}</p><p className="mt-1 text-xs text-ink-soft">{result.extraction_methods?.join(", ")}</p></div><p className="text-xs text-ink-soft sm:col-span-3">{result.llm_status}</p></div>}
        </Card>
        {result && <Card><h2 className="font-semibold">Source snapshots</h2><div className="mt-2 space-y-2">{result.source_documents?.map((doc) => <div key={doc.source_document_id} className="text-sm"><Link className="text-accent-ink hover:underline" to={`/admin/snapshots/${doc.source_document_id}`}>Open immutable snapshot →</Link> <a className="ml-2 break-all text-ink-soft hover:underline" href={doc.url} target="_blank" rel="noopener noreferrer">{doc.url}</a></div>)}</div></Card>}
        {result && <Card><h2 className="font-semibold">Completeness and conflicts</h2><p className="mt-2 text-sm">Missing fields: {result.missing_fields?.length ? result.missing_fields.join(", ") : "No required metadata fields marked missing"}</p><div className="mt-2 space-y-2">{result.conflicts?.length ? result.conflicts.map((item, index) => <pre key={index} className="overflow-auto rounded bg-paper p-3 text-xs">{JSON.stringify(item, null, 2)}</pre>) : <p className="text-sm text-ink-soft">No cross-document conflicts detected.</p>}</div></Card>}
        {detail && <Card><div className="flex flex-wrap justify-between gap-3"><div><h2 className="font-semibold">Scheme metadata</h2><p className="text-sm text-ink-soft">{detail.extraction_method} · {detail.model_provider || "deterministic NLP"} · {detail.status}</p></div></div>
          <div className="mt-4 grid gap-3 md:grid-cols-2">{editable.map((key) => <label key={key} className={`text-sm ${["objectives", "description", "plain_language_explanation", "benefit_description", "application_procedure"].includes(key) ? "md:col-span-2" : ""}`}><span className="mb-1 block font-medium">{key.replaceAll("_", " ")}</span>{["objectives", "description", "plain_language_explanation", "benefit_description", "application_procedure"].includes(key) ? <textarea className="w-full rounded border border-line bg-white p-2" rows={3} value={draft[key] || ""} onChange={(event) => setDraft((state) => ({ ...state, [key]: event.target.value }))} /> : <input className="w-full rounded border border-line bg-white p-2" value={draft[key] || ""} onChange={(event) => setDraft((state) => ({ ...state, [key]: event.target.value }))} />}</label>)}</div>
          <div className="mt-4 flex flex-wrap gap-2"><Button disabled={saving} onClick={save}>Save corrections</Button><Button disabled={saving} onClick={() => review("IN_REVIEW")} variant="secondary">Mark in review</Button><Button disabled={saving} onClick={() => review("APPROVED")} variant="secondary">Approve metadata candidate</Button><Button disabled={saving} onClick={() => review("REJECTED")} variant="secondary">Reject candidate</Button></div>
          <div className="mt-5 grid gap-3 lg:grid-cols-2">{editable.map((field) => { const evidence = detail.field_evidence_json?.[field]; return <div key={field} className="rounded-lg border border-slate-200 bg-slate-50 p-3"><p className="text-xs font-semibold capitalize text-slate-600">{field.replaceAll("_", " ")}</p>{evidence?.evidence_text ? <blockquote className="mt-2 border-l-2 border-amber-500 pl-3 text-xs leading-5 text-slate-700">“{evidence.original_evidence_text || evidence.evidence_text}”</blockquote> : <p className="mt-2 text-xs text-slate-500">No supporting quote mapped; verify against the source.</p>}<div className="mt-2 flex items-center justify-between text-[11px] text-slate-500"><span>{evidence?.source_section || "Source section not identified"} · page {evidence?.source_page || "not mapped"}</span>{evidence?.source_document_id && <Link className="text-[#102947] hover:underline" to={`/admin/snapshots/${evidence.source_document_id}`}>View snapshot</Link>}</div></div>; })}</div>
          {!!detail.benefits_json?.length && <section className="mt-5"><h3 className="font-semibold">Financial benefits</h3><ul className="mt-2 grid gap-2 md:grid-cols-2">{detail.benefits_json.map((benefit, index) => <li key={index} className="rounded border p-3 text-sm"><strong>{benefit.amount_text || benefit.benefit_type}</strong><p className="mt-1">{benefit.description}</p>{benefit.evidence?.evidence_text && <blockquote className="mt-2 border-l-2 border-amber-500 pl-2 text-xs text-slate-600">{benefit.evidence.evidence_text} · page {benefit.evidence.page_number || "not mapped"}</blockquote>}</li>)}</ul></section>}
          {!!detail.deadlines_json?.length && <section className="mt-5"><h3 className="font-semibold">Deadlines and validity</h3><div className="mt-2 space-y-2">{detail.deadlines_json.map((deadline, index) => <p key={index} className="rounded border p-3 text-sm">{deadline.label}: {deadline.raw_date_text || deadline.date_iso || "Date not specified"} · page {deadline.source_page || "not mapped"}</p>)}</div></section>}
          {!!detail.documents?.length && <section className="mt-5"><h3 className="font-semibold">Required documents</h3><div className="mt-2 space-y-3">{detail.documents.map((doc) => <div key={doc.doc_candidate_id} className="rounded-lg border border-slate-200 p-3"><div className="grid gap-2 md:grid-cols-2"><label className="text-xs">Document name<input className="mt-1 w-full rounded border border-slate-300 p-2 text-sm" value={documentDrafts[doc.doc_candidate_id]?.document_name || ""} onChange={(event) => setDocumentDrafts((state) => ({ ...state, [doc.doc_candidate_id]: { ...state[doc.doc_candidate_id], document_name: event.target.value } }))}/></label><label className="text-xs">Requirement<select className="mt-1 w-full rounded border border-slate-300 bg-white p-2 text-sm" value={documentDrafts[doc.doc_candidate_id]?.requirement_level || "UNSPECIFIED"} onChange={(event) => setDocumentDrafts((state) => ({ ...state, [doc.doc_candidate_id]: { ...state[doc.doc_candidate_id], requirement_level: event.target.value } }))}>{["MANDATORY", "OPTIONAL", "CONDITIONAL", "UNSPECIFIED"].map((level) => <option key={level}>{level}</option>)}</select></label><label className="text-xs md:col-span-2">Description<textarea className="mt-1 w-full rounded border border-slate-300 p-2 text-sm" rows={2} value={documentDrafts[doc.doc_candidate_id]?.description || ""} onChange={(event) => setDocumentDrafts((state) => ({ ...state, [doc.doc_candidate_id]: { ...state[doc.doc_candidate_id], description: event.target.value } }))}/></label></div><blockquote className="mt-2 border-l-2 border-amber-500 pl-3 text-xs text-slate-600">{doc.original_evidence_text || doc.evidence_text} · page {doc.source_page || "not mapped"}</blockquote><div className="mt-3 flex flex-wrap gap-2"><Button size="sm" disabled={saving} onClick={() => saveDocument(doc.doc_candidate_id)}>Save document edit</Button><Button size="sm" variant="secondary" disabled={saving} onClick={() => reviewDocument(doc.doc_candidate_id, "APPROVED")}>Approve document</Button><Button size="sm" variant="secondary" disabled={saving} onClick={() => reviewDocument(doc.doc_candidate_id, "REJECTED")}>Reject document</Button></div></div>)}</div></section>}
          {!!ruleCandidates.length && <section className="mt-5"><h3 className="font-semibold">Eligibility rules and exclusions</h3><div className="mt-2 space-y-2">{ruleCandidates.map((rule) => <article key={rule.candidate_id} className="rounded border p-3"><div className="flex flex-wrap justify-between gap-2"><strong className="text-sm">{rule.group_name} · {rule.group_operator}</strong><span className="text-xs text-slate-500">{rule.extraction_method} · {rule.status} · confidence {rule.confidence ?? "not scored"}</span></div><p className="mt-1 text-sm">{rule.human_explanation || `${rule.parameter_name} ${rule.operator} ${rule.required_value}`}</p><blockquote className="mt-2 border-l-2 border-amber-500 pl-3 text-xs text-slate-600">{rule.source_text} · page {rule.source_page || "not mapped"}{rule.source_section ? ` · ${rule.source_section}` : ""}</blockquote><Link className="mt-2 inline-block text-xs text-[#102947] hover:underline" to="/admin/rule-candidates">Open rule candidate review →</Link></article>)}</div></section>}
        </Card>}
      </div>
    </div>}
  </div>;
}
