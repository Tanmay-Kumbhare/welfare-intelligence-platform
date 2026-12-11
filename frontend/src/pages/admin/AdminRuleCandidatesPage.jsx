import { lazy, Suspense, useState } from "react";
import { Link } from "react-router-dom";
import AdminListTable from "../../components/admin/AdminListTable";
import ConfirmDialog from "../../components/admin/ConfirmDialog";
import LazyRouteBoundary from "../../components/ui/LazyRouteBoundary";
import { LoadingState } from "../../components/ui/StatusStates";
import useAdminList from "../../components/admin/useAdminList";
import Button from "../../components/ui/Button";
import Card from "../../components/ui/Card";
import { adminService } from "../../services/api";
import { extractApiErrorMessage } from "../../utils/apiError";
import { formatDateTime, shortId } from "../../components/admin/ingestionVocabulary";

const RuleTreeEditor = lazy(() => import("../../components/admin/RuleTreeEditor"));
const RuleDiffModal = lazy(() => import("../../components/admin/RuleDiffModal"));

const CANDIDATE_STATUS_STYLES = {
  EXTRACTED: "bg-paper-raised text-ink-soft border border-line",
  IN_REVIEW: "bg-accent-tint text-accent-ink",
  APPROVED: "bg-ok-tint text-ok-ink",
  REJECTED: "bg-excl-tint text-excl-ink",
  CHANGES_REQUESTED: "bg-amber-100 text-amber-800",
};

export default function AdminRuleCandidatesPage() {
  const [selectedCandidate, setSelectedCandidate] = useState(null);
  const [editingTreeCandidate, setEditingTreeCandidate] = useState(null);
  const [diffCandidate, setDiffCandidate] = useState(null);
  const [publishedNotice, setPublishedNotice] = useState("");
  const [reviewAction, setReviewAction] = useState("APPROVED");
  const [reviewNotes, setReviewNotes] = useState("");
  const [reviewBusy, setReviewBusy] = useState(false);
  const [reviewError, setReviewError] = useState("");

  const list = useAdminList("/admin/rule-candidates", {
    initialSortBy: "created_at",
    initialSortOrder: "desc",
    initialFilters: {
      status: "ALL",
      extraction_method: "ALL",
    },
  });

  const handleOpenReview = (candidate, action) => {
    setSelectedCandidate(candidate);
    setReviewAction(action);
    setReviewNotes("");
    setReviewError("");
  };

  const handleConfirmReview = async () => {
    if (!selectedCandidate) return;
    setReviewBusy(true);
    setReviewError("");
    try {
      await adminService.reviewRuleCandidate(selectedCandidate.candidate_id, {
        decision: reviewAction,
        review_notes: reviewNotes || undefined,
      });
      setSelectedCandidate(null);
      list.reload();
    } catch (err) {
      setReviewError(extractApiErrorMessage(err, "Review submission failed."));
    } finally {
      setReviewBusy(false);
    }
  };

  const columns = [
    {
      key: "parameter_name",
      label: "Rule / Condition",
      sortable: true,
      render: (row) => (
        <div>
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="font-mono font-bold text-ink">{row.parameter_name}</span>
            <span className="font-mono text-xs px-1.5 py-0.5 bg-ink text-paper rounded">
              {row.operator}
            </span>
            <span className="font-bold text-accent-ink">
              {row.required_value} {row.unit || ""}
            </span>
            {row.rule_tree && (row.rule_tree.children?.length > 1 || row.rule_tree.children?.some(c => c.type === "group")) && (
              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-purple-100 text-purple-900 border border-purple-200">
                Tree ({row.rule_tree.operator})
              </span>
            )}
          </div>
          {row.human_explanation ? (
            <p className="text-xs text-ink-soft mt-0.5 truncate max-w-xs font-serif italic" title={row.human_explanation}>
              {row.human_explanation}
            </p>
          ) : row.rule_description ? (
            <p className="text-xs text-ink-soft mt-0.5 truncate max-w-xs">
              {row.rule_description}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      key: "source_text",
      label: "Evidence (Source Quote)",
      sortable: false,
      render: (row) => (
        <div className="max-w-md">
          <p className="text-xs italic text-ink font-serif line-clamp-2 bg-accent-tint/20 px-2 py-1 rounded">
            &ldquo;{row.source_text}&rdquo;
          </p>
          <div className="flex items-center gap-2 mt-1 text-[11px] text-ink-soft flex-wrap">
            <span>Snapshot:</span>
            <Link
              to={`/admin/snapshots/${row.source_document_id}`}
              className="font-mono text-accent-ink hover:underline"
            >
              {shortId(row.source_document_id)}
            </Link>
            {row.source_section && (
              <span className="font-mono text-[10px]">({row.source_section})</span>
            )}
            <span className="text-line">|</span>
            {row.scheme_name ? (
              <span className="font-mono text-ink font-medium">{row.scheme_name}</span>
            ) : (
              <span className="font-mono text-amber-700">Unassigned scheme</span>
            )}
          </div>
        </div>
      ),
    },
    {
      key: "confidence",
      label: "Confidence",
      sortable: true,
      render: (row) => (
        <span className="font-mono text-xs text-ink font-semibold">
          {row.confidence != null ? `${Math.round(row.confidence * 100)}%` : "—"}
        </span>
      ),
    },
    {
      key: "extraction_method",
      label: "Extraction",
      sortable: false,
      render: (row) => (
        <div className="text-xs">
          <p className="font-mono text-ink">{row.extraction_method}</p>
          <p className="text-[11px] text-ink-soft">
            {row.model_provider || "nlp"}/{row.model_version || "v1"}
          </p>
        </div>
      ),
    },
    {
      key: "status",
      label: "Status",
      sortable: true,
      render: (row) => (
        <span
          className={`text-xs px-2 py-0.5 rounded-sm font-mono font-semibold ${
            CANDIDATE_STATUS_STYLES[row.status] || "bg-paper text-ink"
          }`}
        >
          {row.status.replace("_", " ")}
        </span>
      ),
    },
    {
      key: "created_at",
      label: "Extracted",
      sortable: true,
      render: (row) => (
        <span className="text-xs text-ink-soft">{formatDateTime(row.created_at)}</span>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      sortable: false,
      align: "right",
      render: (row) => (
        <div className="flex justify-end gap-1.5 flex-wrap">
          <Button
            size="sm"
            variant="secondary"
            onClick={() => setEditingTreeCandidate(row)}
            title="Visually inspect and edit rule decision tree"
          >
            Edit Rule Tree
          </Button>
          {row.status === "APPROVED" && (
            <Button
              size="sm"
              variant="primary"
              className="bg-ok-ink hover:bg-emerald-700 text-white"
              onClick={() => {
                setPublishedNotice("");
                setDiffCandidate(row);
              }}
              title="Preview policy diff and publish as an active SchemeRuleVersion"
            >
              Diff &amp; Publish
            </Button>
          )}
          {row.status !== "APPROVED" && (
            <Button
              size="sm"
              variant="primary"
              onClick={() => handleOpenReview(row, "APPROVED")}
            >
              Approve
            </Button>
          )}
          {row.status !== "CHANGES_REQUESTED" && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => handleOpenReview(row, "CHANGES_REQUESTED")}
            >
              Changes
            </Button>
          )}
          {row.status !== "REJECTED" && (
            <Button
              size="sm"
              variant="ghost"
              className="text-excl-ink hover:bg-excl-tint"
              onClick={() => handleOpenReview(row, "REJECTED")}
            >
              Reject
            </Button>
          )}
        </div>
      ),
    },
  ];

  return (
    <div>
      <div className="mb-5">
        <h1 className="text-[30px] mt-1 mb-1">Rule Candidate Review Queue</h1>
        <p className="text-sm text-ink-soft max-w-[75ch]">
          NLP extraction creates review candidates from stored source snapshots. Candidates do not change citizen eligibility until an administrator verifies the evidence, approves the rule, and publishes a version.
        </p>
      </div>

      <div className="grid sm:grid-cols-3 gap-3 mb-5" aria-label="Candidate review steps">
        {[
          ["1 · Inspect evidence", "Open the linked snapshot and confirm the quoted text and section."],
          ["2 · Validate the rule", "Check the fact, operator, value, and logical group against the official source."],
          ["3 · Preview and publish", "Compare the proposed version before it becomes active for evaluations."],
        ].map(([title, detail]) => <div key={title} className="rounded-xl border border-line bg-paper-raised p-4"><h2 className="text-sm font-semibold mb-1">{title}</h2><p className="text-xs text-ink-soft">{detail}</p></div>)}
      </div>

      {publishedNotice && (
        <div className="p-3 mb-4 rounded bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs flex items-center justify-between">
          <span>{publishedNotice}</span>
          <button
            type="button"
            className="font-bold text-sm ml-2 text-emerald-900"
            onClick={() => setPublishedNotice("")}
          >
            &times;
          </button>
        </div>
      )}

      <Card className="mb-5">
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <input
            className="text-xs border border-line rounded-sm px-3 py-2 bg-paper text-ink"
            placeholder="Search parameter, condition, or evidence…"
            value={list.search}
            onChange={(e) => list.setSearch(e.target.value)}
          />
          <select
            className="text-xs border border-line rounded-sm px-3 py-2 bg-paper text-ink"
            value={list.filters.status}
            onChange={(e) => list.setFilter("status", e.target.value)}
          >
            <option value="ALL">All Statuses</option>
            <option value="EXTRACTED">Extracted (Pending Review)</option>
            <option value="IN_REVIEW">In Review</option>
            <option value="APPROVED">Approved</option>
            <option value="CHANGES_REQUESTED">Changes Requested</option>
            <option value="REJECTED">Rejected</option>
          </select>
          <select
            className="text-xs border border-line rounded-sm px-3 py-2 bg-paper text-ink"
            value={list.filters.extraction_method}
            onChange={(e) => list.setFilter("extraction_method", e.target.value)}
          >
            <option value="ALL">All Extraction Methods</option>
            <option value="LLM">LLM Primary</option>
            <option value="NLP_RULE_BASED">Deterministic NLP</option>
            <option value="MANUAL">Manual</option>
          </select>
          <div className="flex justify-end items-center">
            <Button size="sm" variant="secondary" onClick={list.reload}>
              Refresh List
            </Button>
          </div>
        </div>
      </Card>

      <AdminListTable
        columns={columns}
        rows={list.items}
        rowKey={(row) => row.candidate_id}
        loading={list.loading}
        error={list.error}
        onRetry={list.reload}
        emptyTitle="No rule candidates found"
        emptyMessage="Trigger rule extraction from a snapshot to generate structured eligibility candidates."
        sortBy={list.sortBy}
        sortOrder={list.sortOrder}
        onSort={list.toggleSort}
        page={list.page}
        pageSize={list.pageSize}
        total={list.total}
        totalPages={list.totalPages}
        onPage={list.setPage}
        onPageSize={list.setPageSize}
      />

      {/* DECISION TREE VISUAL EDITOR MODAL */}
      {editingTreeCandidate && (
        <LazyRouteBoundary>
          <Suspense fallback={<LoadingState label="Loading rule tree editor…" />}>
            <RuleTreeEditor
              candidate={editingTreeCandidate}
              onSave={() => {
                setEditingTreeCandidate(null);
                list.reload();
              }}
              onClose={() => setEditingTreeCandidate(null)}
            />
          </Suspense>
        </LazyRouteBoundary>
      )}

      {/* CANDIDATE DIFF & PUBLISHING MODAL */}
      {diffCandidate && (
        <LazyRouteBoundary>
          <Suspense fallback={<LoadingState label="Loading diff & publish view…" />}>
            <RuleDiffModal
              candidate={diffCandidate}
              onPublished={(version) => {
                setDiffCandidate(null);
                setPublishedNotice(
                  `Successfully published Scheme Rule Version v${version.version_number} (Status: ACTIVE). The scheme's active policy has been updated.`
                );
                list.reload();
              }}
              onClose={() => setDiffCandidate(null)}
            />
          </Suspense>
        </LazyRouteBoundary>
      )}

      {/* REVIEW CONFIRMATION DIALOG */}
      {selectedCandidate && (
        <ConfirmDialog
          title={`Candidate Review: ${reviewAction.replace("_", " ")}`}
          confirmLabel={reviewAction === "APPROVED" ? "Approve Rule" : reviewAction}
          danger={reviewAction === "REJECTED"}
          busy={reviewBusy}
          onConfirm={handleConfirmReview}
          onCancel={() => setSelectedCandidate(null)}
          body={
            <div className="space-y-3">
              {reviewError && (
                <p className="text-xs text-excl-ink mb-2">{reviewError}</p>
              )}
              <p>
                Apply decision <strong className="font-mono">{reviewAction}</strong> to candidate:
              </p>
              <div className="bg-paper p-3 rounded-sm border border-line text-xs space-y-1">
                <p>
                  <span className="font-semibold text-ink-soft">Condition: </span>
                  <span className="font-mono font-bold text-ink">
                    {selectedCandidate.parameter_name} {selectedCandidate.operator}{" "}
                    {selectedCandidate.required_value}
                  </span>
                </p>
                <p className="italic text-ink mt-1">
                  &ldquo;{selectedCandidate.source_text}&rdquo;
                </p>
              </div>
              <div>
                <label className="block text-xs font-semibold text-ink mb-1">
                  Review Notes (Audit Record):
                </label>
                <textarea
                  className="w-full text-xs p-2 border border-line rounded-sm bg-white"
                  rows={3}
                  placeholder="e.g. Verified against official GR resolution text."
                  value={reviewNotes}
                  onChange={(e) => setReviewNotes(e.target.value)}
                />
              </div>
            </div>
          }
        />
      )}
    </div>
  );
}
