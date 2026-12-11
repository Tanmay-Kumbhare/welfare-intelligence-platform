import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import Button from "../../components/ui/Button";
import Card from "../../components/ui/Card";
import Badge from "../../components/ui/Badge";
import Input from "../../components/ui/Input";
import Select from "../../components/ui/Select";
import { ErrorState, LoadingState } from "../../components/ui/StatusStates";
import ConfirmDialog from "../../components/admin/ConfirmDialog";
import RuleTreeEditor from "../../components/admin/RuleTreeEditor";
import RuleDiffModal from "../../components/admin/RuleDiffModal";
import { extractApiErrorMessage } from "../../utils/apiError";
import { adminService, api } from "../../services/api";
import {
  PROCESSING_STATUS_STYLES,
  RUN_STATUS_STYLES,
  StatusPill,
  formatDateTime,
  shortId,
} from "../../components/admin/ingestionVocabulary";

const CANDIDATE_STATUS_STYLES = {
  EXTRACTED: "bg-paper-raised text-ink-soft border border-line",
  IN_REVIEW: "bg-accent-tint text-accent-ink",
  APPROVED: "bg-ok-tint text-ok-ink",
  REJECTED: "bg-excl-tint text-excl-ink",
  CHANGES_REQUESTED: "bg-amber-100 text-amber-800",
};

export default function AdminSnapshotPage() {
  const { id } = useParams();
  const [snapshot, setSnapshot] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [content, setContent] = useState(null);
  const [contentLoading, setContentLoading] = useState(false);
  const [contentError, setContentError] = useState("");

  // Rule extraction state
  const [candidates, setCandidates] = useState([]);
  const [candidatesLoading, setCandidatesLoading] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [extractError, setExtractError] = useState("");
  const [extractSuccess, setExtractSuccess] = useState("");
  const [extractDiagnostic, setExtractDiagnostic] = useState("");
  const [extractStrategy, setExtractStrategy] = useState("auto");
  const [schemes, setSchemes] = useState([]);
  const [selectedSchemeId, setSelectedSchemeId] = useState("");
  const [diffCandidate, setDiffCandidate] = useState(null);

  // Review & Edit state
  const [activeReviewCandidate, setActiveReviewCandidate] = useState(null);
  const [reviewError, setReviewError] = useState("");
  const [activeTreeCandidate, setActiveTreeCandidate] = useState(null);
  const [reviewDecision, setReviewDecision] = useState("APPROVED");
  const [reviewNotes, setReviewNotes] = useState("");
  const [reviewBusy, setReviewBusy] = useState(false);

  const [activeEditCandidate, setActiveEditCandidate] = useState(null);
  const [editFields, setEditFields] = useState({});
  const [editBusy, setEditBusy] = useState(false);
  const [editError, setEditError] = useState("");

  const loadSnapshot = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const response = await api.get(`/admin/snapshots/${id}`);
      setSnapshot(response.data);
    } catch (requestError) {
      setError(extractApiErrorMessage(requestError, "Could not load snapshot."));
    } finally {
      setLoading(false);
    }
  }, [id]);

  const loadCandidates = useCallback(async () => {
    setCandidatesLoading(true);
    try {
      const response = await adminService.listSnapshotCandidates(id, { page_size: 100 });
      setCandidates(response.data?.items || []);
    } catch (err) {
      // Non-blocking for snapshot metadata
      console.error("Failed to load candidates", err);
    } finally {
      setCandidatesLoading(false);
    }
  }, [id]);

  useEffect(() => {
    loadSnapshot();
    loadCandidates();
    if (typeof api?.get === "function") {
      api
        .get("/admin/schemes", { params: { page_size: 100 } })
        .then((res) => {
          if (Array.isArray(res?.data?.items)) {
            setSchemes(
              res.data.items.filter((s) => s && s.scheme_id && s.scheme_name)
            );
          }
        })
        .catch(() => {});
    }
  }, [loadSnapshot, loadCandidates]);

  const loadContent = async () => {
    setContentLoading(true);
    setContentError("");
    try {
      const response = await api.get(`/admin/snapshots/${id}/content`);
      setContent(response.data?.contents || []);
    } catch (requestError) {
      setContentError(
        extractApiErrorMessage(requestError, "Could not load snapshot content.")
      );
    } finally {
      setContentLoading(false);
    }
  };

  const handleExtractRules = async () => {
    setExtracting(true);
    setExtractError("");
    setExtractSuccess("");
    setExtractDiagnostic("");
    try {
      const targetSchemeId = snapshot?.scheme_id || selectedSchemeId || null;
      const response = await adminService.extractRulesFromSnapshot(id, {
        force_strategy: extractStrategy,
        scheme_id: targetSchemeId,
      });
      const summary = response.data;
      if (summary.extracted_count > 0) {
        setExtractSuccess(
          `Successfully extracted ${summary.extracted_count} rule candidate(s) using ${summary.extraction_method} (${summary.model_provider || "deterministic"} / ${summary.model_version || "v1"}).`
        );
      } else {
        setExtractDiagnostic(
          summary.diagnostic_message ||
            `Parsed ${summary.sentence_count ?? 0} sentence(s), but 0 eligibility conditions matched.`
        );
      }
      loadSnapshot();
      loadCandidates();
    } catch (err) {
      setExtractError(extractApiErrorMessage(err, "Rule extraction failed."));
    } finally {
      setExtracting(false);
    }
  };

  const handleOpenReview = (candidate, decision) => {
    setActiveReviewCandidate(candidate);
    setReviewDecision(decision);
    setReviewNotes("");
    setReviewError("");
  };

  const handleConfirmReview = async () => {
    if (!activeReviewCandidate) return;
    setReviewBusy(true);
    setReviewError("");
    try {
      await adminService.reviewRuleCandidate(activeReviewCandidate.candidate_id, {
        decision: reviewDecision,
        review_notes: reviewNotes || undefined,
      });
      setActiveReviewCandidate(null);
      loadCandidates();
    } catch (err) {
      setReviewError(extractApiErrorMessage(err, "Review submission failed."));
    } finally {
      setReviewBusy(false);
    }
  };

  const handleOpenEdit = (candidate) => {
    setActiveEditCandidate(candidate);
    setEditFields({
      parameter_name: candidate.parameter_name,
      operator: candidate.operator,
      required_value: candidate.required_value,
      unit: candidate.unit || "",
      rule_description: candidate.rule_description || "",
      group_name: candidate.group_name || "Default Group",
      group_operator: candidate.group_operator || "AND",
    });
    setEditError("");
  };

  const handleSaveEdit = async (e) => {
    e.preventDefault();
    if (!activeEditCandidate) return;
    setEditBusy(true);
    setEditError("");
    try {
      await adminService.updateRuleCandidate(
        activeEditCandidate.candidate_id,
        editFields
      );
      setActiveEditCandidate(null);
      loadCandidates();
    } catch (err) {
      setEditError(extractApiErrorMessage(err, "Failed to update candidate."));
    } finally {
      setEditBusy(false);
    }
  };

  if (loading) return <LoadingState label="Loading snapshot…" />;
  if (error) return <ErrorState title={error} message="" onRetry={loadSnapshot} />;

  const facts = [
    [
      "Source",
      <Link
        key="source"
        to={`/admin/sources/${snapshot.source_id}`}
        className="text-accent-ink hover:underline"
      >
        {snapshot.source_name || shortId(snapshot.source_id)}
      </Link>,
    ],
    [
      "Resource",
      snapshot.resource_id ? (
        <Link
          key="resource"
          to={`/admin/resources/${snapshot.resource_id}`}
          className="text-accent-ink hover:underline"
        >
          {snapshot.resource_name || shortId(snapshot.resource_id)}
        </Link>
      ) : (
        "Source base URL"
      ),
    ],
    [
      "Ingestion run",
      snapshot.ingestion_run_id ? (
        <span key="run" className="inline-flex items-center gap-1.5">
          <Link
            to={`/admin/ingestion-runs/${snapshot.ingestion_run_id}`}
            className="font-mono text-accent-ink hover:underline"
          >
            {shortId(snapshot.ingestion_run_id)}
          </Link>
          <StatusPill value={snapshot.run_status} styles={RUN_STATUS_STYLES} />
        </span>
      ) : (
        "Not attributed (pre-item run)"
      ),
    ],
    ["Version", `v${snapshot.version}`],
    ["HTTP status", snapshot.http_status ?? "—"],
    ["Content type", snapshot.content_type || "—"],
    [
      "Response size",
      snapshot.content_length != null
        ? `${snapshot.content_length.toLocaleString()} bytes`
        : "—",
    ],
    ["Fetched", formatDateTime(snapshot.retrieved_at)],
    [
      "Processing",
      <StatusPill
        key="processing"
        value={snapshot.processing_status}
        styles={PROCESSING_STATUS_STYLES}
      />,
    ],
    ["Language", snapshot.language || "—"],
  ];

  return (
    <div>
      {/* Navigation Breadcrumb */}
      <div className="mb-5">
        <div className="flex items-center gap-2 text-xs text-ink-soft mb-1 flex-wrap">
          <Link to="/admin/sources" className="text-accent-ink hover:underline">
            Sources
          </Link>
          <span>/</span>
          {snapshot.source_id && (
            <>
              <Link
                to={`/admin/sources/${snapshot.source_id}`}
                className="text-accent-ink hover:underline"
              >
                {snapshot.source_name || "Source"}
              </Link>
              <span>/</span>
            </>
          )}
          {snapshot.ingestion_run_id && (
            <>
              <Link
                to={`/admin/ingestion-runs/${snapshot.ingestion_run_id}`}
                className="text-accent-ink hover:underline font-mono"
              >
                Run {shortId(snapshot.ingestion_run_id)}
              </Link>
              <span>/</span>
            </>
          )}
          <span className="text-ink">Snapshot</span>
        </div>
        <h1 className="text-[30px] mt-1 mb-1">{snapshot.document_name}</h1>
        <p className="text-xs text-ink-soft font-mono break-all">
          {snapshot.source_document_id}
        </p>
      </div>

      {/* Snapshot Facts */}
      <Card className="mb-5">
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-xs">
          {facts.map(([label, value]) => (
            <div key={label}>
              <p className="text-ink-soft">{label}</p>
              <p className="text-ink mt-0.5 break-words">{value}</p>
            </div>
          ))}
        </div>
        <div className="mt-4 space-y-1 text-xs">
          <p className="font-mono break-all text-ink-soft">
            Requested URL: <span className="text-ink">{snapshot.document_url}</span>
          </p>
          {snapshot.final_url && snapshot.final_url !== snapshot.document_url && (
            <p className="font-mono break-all text-ink-soft">
              Final URL: <span className="text-ink">{snapshot.final_url}</span>
            </p>
          )}
          <p className="font-mono break-all text-ink-soft">
            SHA-256: <span className="text-ink">{snapshot.content_hash || "—"}</span>
          </p>
        </div>
        {snapshot.error_detail && (
          <p className="text-xs text-excl-ink mt-3 whitespace-pre-wrap">
            {snapshot.error_detail}
          </p>
        )}
      </Card>

      {/* RULE EXTRACTION & CANDIDATES SECTION */}
      <Card className="mb-5 border-l-4 border-l-accent">
        <div className="flex items-center justify-between gap-3 flex-wrap border-b border-line pb-4 mb-4">
          <div>
            <h2 className="text-xl text-ink font-semibold flex items-center gap-2">
              <span>Eligibility Rule Extraction</span>
              <span className="text-xs font-mono px-2 py-0.5 rounded-full bg-accent-tint text-accent-ink">
                {candidates.length} Candidate{candidates.length === 1 ? "" : "s"}
              </span>
            </h2>
            <p className="text-xs text-ink-soft mt-1">
              Extract structured eligibility conditions, logical groupings, and verifiable source evidence from this snapshot.
            </p>
          </div>
          <div className="flex items-center gap-2.5 flex-wrap">
            {!snapshot?.scheme_id && schemes.length > 0 && (
              <select
                aria-label="Target Scheme"
                className="text-xs border border-line rounded-sm px-2.5 py-1.5 bg-paper max-w-[220px]"
                value={selectedSchemeId}
                onChange={(e) => setSelectedSchemeId(e.target.value)}
                disabled={extracting}
              >
                <option value="">Target Scheme (optional)…</option>
                {schemes.map((s, idx) => (
                  <option key={s.scheme_id || `scheme-${idx}`} value={s.scheme_id}>
                    {s.scheme_name}
                  </option>
                ))}
              </select>
            )}
            <select
              className="text-xs border border-line rounded-sm px-2.5 py-1.5 bg-paper"
              value={extractStrategy}
              onChange={(e) => setExtractStrategy(e.target.value)}
              disabled={extracting}
            >
              <option value="auto">Strategy: Auto (Multilingual NLP + LLM)</option>
              <option value="nlp">Strategy: Deterministic NLP (EN / HI / MR)</option>
              <option value="llm">Strategy: LLM Primary</option>
            </select>
            <Button
              size="sm"
              variant="primary"
              onClick={handleExtractRules}
              disabled={extracting}
            >
              {extracting ? "Extracting Rules…" : "Extract Rules"}
            </Button>
          </div>
        </div>

        {extractError && (
          <div className="mb-4 p-3 bg-excl-tint border border-excl-ink/20 rounded-sm text-xs text-excl-ink">
            {extractError}
          </div>
        )}

        {extractSuccess && (
          <div className="mb-4 p-3 bg-ok-tint border border-ok-ink/20 rounded-sm text-xs text-ok-ink">
            {extractSuccess}
          </div>
        )}

        {extractDiagnostic && (
          <div className="mb-4 p-3 bg-amber-50 border border-amber-300 rounded-sm text-xs text-amber-900 flex items-center justify-between gap-3 flex-wrap">
            <span>{extractDiagnostic}</span>
            {snapshot?.source_id && (
              <Link
                to={`/admin/sources/${snapshot.source_id}?upload=1`}
                className="font-semibold underline text-accent-ink whitespace-nowrap"
              >
                Upload Official PDF / GR →
              </Link>
            )}
          </div>
        )}

        {candidatesLoading && (
          <p className="text-xs text-ink-soft py-4 text-center">Loading candidate rules…</p>
        )}

        {!candidatesLoading && candidates.length === 0 && (
          <div className="text-center py-6 border border-dashed border-line rounded-sm bg-paper-raised">
            <p className="text-sm text-ink-soft">No candidate eligibility rules extracted yet.</p>
            <p className="text-xs text-ink-soft mt-1">
              Click &quot;Extract Rules&quot; to parse the snapshot text using the extraction pipeline.
            </p>
          </div>
        )}

        {!candidatesLoading && candidates.length > 0 && (
          <div className="space-y-4">
            {candidates.map((c) => (
              <div
                key={c.candidate_id}
                className="border border-line rounded-sm p-4 bg-paper-raised hover:border-accent/40 transition-colors shadow-sm"
              >
                {/* Header: Fact / Operator / Value & Status */}
                <div className="flex items-start justify-between gap-3 flex-wrap">
                  <div>
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-sm font-bold text-ink font-mono uppercase tracking-wide">
                        {c.parameter_name}
                      </span>
                      <span className="px-2 py-0.5 text-xs font-mono font-bold bg-ink text-paper rounded">
                        {c.operator}
                      </span>
                      <span className="text-sm font-bold text-accent-ink">
                        {c.required_value} {c.unit ? c.unit : ""}
                      </span>
                      {c.confidence != null && (
                        <span className="text-[11px] font-mono px-2 py-0.5 rounded-full bg-accent-tint text-accent-ink">
                          {Math.round(c.confidence * 100)}% confidence
                        </span>
                      )}
                    </div>
                    {c.rule_description && (
                      <p className="text-xs text-ink-soft mt-1">{c.rule_description}</p>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <span
                      className={`text-xs px-2.5 py-1 rounded-sm font-mono font-semibold ${
                        CANDIDATE_STATUS_STYLES[c.status] || "bg-paper text-ink"
                      }`}
                    >
                      {c.status.replace("_", " ")}
                    </span>
                  </div>
                </div>

                {/* Evidence Section: Very Obvious Source Text */}
                <div className="mt-3 bg-white border-l-4 border-l-accent border border-line p-3 rounded-sm">
                  <div className="flex items-center justify-between text-[11px] text-ink-soft mb-1">
                    <span className="font-semibold uppercase text-accent-ink">
                      Source Evidence (Exact Span):
                    </span>
                    {c.source_section && (
                      <span className="font-mono">{c.source_section}</span>
                    )}
                  </div>
                  <blockquote className="text-xs italic text-ink font-serif leading-relaxed bg-accent-tint/30 p-2 rounded">
                    &ldquo;{c.source_text}&rdquo;
                  </blockquote>
                </div>

                {/* Metadata & Provenance Row */}
                <div className="mt-3 grid grid-cols-2 md:grid-cols-4 gap-2 text-[11px] text-ink-soft border-t border-line/60 pt-2.5">
                  <div>
                    <span className="text-ink-soft">Logical Group: </span>
                    <span className="text-ink font-mono">
                      {c.group_name} ({c.group_operator})
                    </span>
                  </div>
                  <div>
                    <span className="text-ink-soft">Method: </span>
                    <span className="text-ink font-mono">{c.extraction_method}</span>
                  </div>
                  <div>
                    <span className="text-ink-soft">Model: </span>
                    <span className="text-ink font-mono">
                      {c.model_provider || "nlp"}/{c.model_version || "v1"}
                    </span>
                  </div>
                  <div>
                    <span className="text-ink-soft">Extracted: </span>
                    <span className="text-ink">{formatDateTime(c.extracted_at)}</span>
                  </div>
                </div>

                {/* Review Notes / Reviewer info if reviewed */}
                {c.reviewed_at && (
                  <div className="mt-2 text-[11px] text-ink-soft bg-paper p-2 rounded-sm border border-line/50">
                    <span className="font-semibold">Review: </span>
                    <span>Reviewed on {formatDateTime(c.reviewed_at)}</span>
                    {c.review_notes && (
                      <p className="mt-0.5 italic text-ink">&ldquo;{c.review_notes}&rdquo;</p>
                    )}
                  </div>
                )}

                {/* Review Action Controls */}
                <div className="mt-3 flex items-center justify-between gap-2 pt-2 border-t border-line/60 flex-wrap">
                  <div className="flex gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => setActiveTreeCandidate(c)}
                    >
                      Edit Tree
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => handleOpenEdit(c)}
                    >
                      Edit Rule
                    </Button>
                  </div>
                  <div className="flex gap-2 flex-wrap">
                    {c.status === "APPROVED" && (
                      <Button
                        size="sm"
                        variant="primary"
                        className="bg-ok-ink hover:bg-emerald-700 text-white"
                        onClick={() => setDiffCandidate(c)}
                      >
                        Diff &amp; Publish
                      </Button>
                    )}
                    {c.status !== "APPROVED" && (
                      <Button
                        size="sm"
                        variant="primary"
                        onClick={() => handleOpenReview(c, "APPROVED")}
                      >
                        Approve Candidate
                      </Button>
                    )}
                    {c.status !== "CHANGES_REQUESTED" && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => handleOpenReview(c, "CHANGES_REQUESTED")}
                      >
                        Request Changes
                      </Button>
                    )}
                    {c.status !== "REJECTED" && (
                      <Button
                        size="sm"
                        variant="ghost"
                        className="text-excl-ink hover:bg-excl-tint"
                        onClick={() => handleOpenReview(c, "REJECTED")}
                      >
                        Reject
                      </Button>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* Raw Stored Content */}
      <Card>
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h2 className="text-lg text-ink font-semibold">Stored Content Variants</h2>
            <p className="text-xs text-ink-soft">
              {(snapshot.contents || []).length} variant
              {(snapshot.contents || []).length === 1 ? "" : "s"} · raw content is
              loaded on demand
            </p>
          </div>
          <Button
            size="sm"
            variant="secondary"
            onClick={loadContent}
            disabled={contentLoading}
          >
            {contentLoading
              ? "Loading content…"
              : content
                ? "Reload raw content"
                : "View raw content"}
          </Button>
        </div>

        {(snapshot.contents || []).length > 0 && (
          <ul className="mt-3 text-xs text-ink-soft space-y-1">
            {snapshot.contents.map((variant) => (
              <li key={variant.content_id}>
                <span className="font-mono text-ink">{variant.content_type}</span> ·{" "}
                {variant.processing_status} · {variant.char_length.toLocaleString()} chars
              </li>
            ))}
          </ul>
        )}

        {contentError && (
          <p role="alert" className="text-sm text-excl-ink mt-3">
            {contentError}
          </p>
        )}

        {content &&
          (content.length === 0 ? (
            <p className="text-sm text-ink-soft mt-3">No content stored.</p>
          ) : (
            content.map((variant) => (
              <details key={variant.content_id} className="mt-3" open>
                <summary className="text-xs text-accent-ink cursor-pointer">
                  {variant.content_type}
                  {variant.extraction_version
                    ? ` · ${variant.extraction_version}`
                    : ""} · {(variant.raw_content || "").length.toLocaleString()} chars
                </summary>
                <pre className="mt-2 max-h-96 overflow-auto text-[11px] leading-relaxed bg-white border border-line rounded-sm p-3 whitespace-pre-wrap break-all">
                  {variant.raw_content || ""}
                </pre>
              </details>
            ))
          ))}
      </Card>

      {/* REVIEW DECISION MODAL */}
      {activeReviewCandidate && (
        <ConfirmDialog
          title={`Candidate Review: ${reviewDecision.replace("_", " ")}`}
          confirmLabel={reviewDecision === "APPROVED" ? "Approve Rule" : reviewDecision}
          danger={reviewDecision === "REJECTED"}
          busy={reviewBusy}
          onConfirm={handleConfirmReview}
          onCancel={() => {
            setActiveReviewCandidate(null);
            setReviewError("");
          }}
          body={
            <div className="space-y-3">
              {reviewError && (
                <p role="alert" className="text-xs text-excl-ink bg-excl-tint/30 p-2 rounded border border-excl/40">
                  {reviewError}
                </p>
              )}
              <p>
                You are transitioning rule candidate for{" "}
                <strong className="font-mono">{activeReviewCandidate.parameter_name} {activeReviewCandidate.operator} {activeReviewCandidate.required_value}</strong>{" "}
                to state <strong className="font-mono">{reviewDecision}</strong>.
              </p>
              <div className="bg-paper p-3 rounded-sm border border-line text-xs">
                <p className="font-semibold text-ink-soft mb-1">Evidence Quote:</p>
                <p className="italic text-ink">&ldquo;{activeReviewCandidate.source_text}&rdquo;</p>
              </div>
              <div>
                <label className="block text-xs font-semibold text-ink mb-1">
                  Review Notes (Optional / Audit Context):
                </label>
                <textarea
                  className="w-full text-xs p-2 border border-line rounded-sm bg-white"
                  rows={3}
                  placeholder="e.g. Verified threshold against official GR paragraph 4."
                  value={reviewNotes}
                  onChange={(e) => setReviewNotes(e.target.value)}
                />
              </div>
            </div>
          }
        />
      )}

      {/* EDIT CANDIDATE MODAL */}
      {activeEditCandidate && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-5 bg-ink/50"
          role="presentation"
        >
          <div
            role="dialog"
            aria-modal="true"
            className="relative bg-paper-raised border border-line rounded-sm shadow-xl w-full max-w-lg p-5"
          >
            <h2 className="text-lg text-ink font-semibold mb-3">
              Edit Candidate Rule Parameters
            </h2>
            {editError && <p className="text-xs text-excl-ink mb-3">{editError}</p>}
            <form onSubmit={handleSaveEdit} className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-3">
                <Input
                  id="edit-param"
                  label="Parameter"
                  value={editFields.parameter_name}
                  onChange={(e) =>
                    setEditFields({ ...editFields, parameter_name: e.target.value })
                  }
                  required
                />
                <Input
                  id="edit-operator"
                  label="Operator (<, <=, >, >=, ==, !=, IN)"
                  value={editFields.operator}
                  onChange={(e) =>
                    setEditFields({ ...editFields, operator: e.target.value })
                  }
                  required
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <Input
                  id="edit-val"
                  label="Required Value"
                  value={editFields.required_value}
                  onChange={(e) =>
                    setEditFields({ ...editFields, required_value: e.target.value })
                  }
                  required
                />
                <Input
                  id="edit-unit"
                  label="Unit (Optional)"
                  value={editFields.unit}
                  onChange={(e) =>
                    setEditFields({ ...editFields, unit: e.target.value })
                  }
                />
              </div>
              <Input
                id="edit-desc"
                label="Rule Description"
                value={editFields.rule_description}
                onChange={(e) =>
                  setEditFields({ ...editFields, rule_description: e.target.value })
                }
              />
              <div className="grid grid-cols-2 gap-3">
                <Input
                  id="edit-grp-name"
                  label="Group Name"
                  value={editFields.group_name}
                  onChange={(e) =>
                    setEditFields({ ...editFields, group_name: e.target.value })
                  }
                />
                <Select
                  id="edit-grp-op"
                  label="Group Operator"
                  value={editFields.group_operator}
                  onChange={(e) =>
                    setEditFields({ ...editFields, group_operator: e.target.value })
                  }
                >
                  <option value="AND">AND</option>
                  <option value="OR">OR</option>
                </Select>
              </div>

              <div className="flex justify-end gap-2 pt-3 border-t border-line">
                <button
                  type="button"
                  className="px-3 py-1.5 border border-line rounded-sm"
                  onClick={() => setActiveEditCandidate(null)}
                  disabled={editBusy}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-1.5 bg-accent text-white rounded-sm"
                  disabled={editBusy}
                >
                  {editBusy ? "Saving…" : "Save Changes"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Decision Tree Editor Modal */}
      {activeTreeCandidate && (
        <RuleTreeEditor
          candidate={activeTreeCandidate}
          onSave={() => {
            setActiveTreeCandidate(null);
            loadCandidates();
          }}
          onClose={() => setActiveTreeCandidate(null)}
        />
      )}

      {/* Candidate Diff & Publish Modal */}
      {diffCandidate && (
        <RuleDiffModal
          candidate={diffCandidate}
          onPublished={(version) => {
            setDiffCandidate(null);
            setExtractSuccess(
              `Published Scheme Rule Version v${version.version_number} (ACTIVE). Eligibility engine updated.`
            );
            loadSnapshot();
            loadCandidates();
          }}
          onClose={() => setDiffCandidate(null)}
        />
      )}
    </div>
  );
}
