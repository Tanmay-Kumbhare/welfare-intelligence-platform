import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import Button from "../ui/Button";
import Card from "../ui/Card";
import ConfirmDialog from "./ConfirmDialog";
import { adminService, api } from "../../services/api";
import { extractApiErrorMessage } from "../../utils/apiError";

const CHANGE_BADGE_STYLES = {
  ADDED: "bg-emerald-100 text-emerald-800 border-emerald-300",
  REMOVED: "bg-rose-100 text-rose-800 border-rose-300",
  MODIFIED: "bg-amber-100 text-amber-800 border-amber-300",
  UNCHANGED: "bg-gray-100 text-gray-600 border-gray-200",
};

export default function RuleDiffModal({ candidate, onPublished, onClose }) {
  const [loading, setLoading] = useState(true);
  const [diffError, setDiffError] = useState("");
  const [diff, setDiff] = useState(null);

  const [linkedSchemeId, setLinkedSchemeId] = useState(candidate?.scheme_id || "");
  const [schemes, setSchemes] = useState([]);
  const [assignSchemeId, setAssignSchemeId] = useState("");
  const [assignBusy, setAssignBusy] = useState(false);
  const [creatingScheme, setCreatingScheme] = useState(false);
  const [newSchemeName, setNewSchemeName] = useState(
    candidate?.discovered_scheme_name || candidate?.source_name || ""
  );

  const [changeSummary, setChangeSummary] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [publishError, setPublishError] = useState("");

  const loadDiff = async () => {
    setLoading(true);
    setDiffError("");
    try {
      const response = await adminService.getRuleCandidateDiff(candidate.candidate_id);
      setDiff(response.data);
    } catch (err) {
      setDiffError(extractApiErrorMessage(err, "Failed to load candidate rule diff."));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!candidate) return;
    setLinkedSchemeId(candidate.scheme_id || "");
    setNewSchemeName(candidate.discovered_scheme_name || candidate.source_name || "");
    if (candidate.scheme_id) {
      loadDiff();
    } else {
      setLoading(false);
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
    }
  }, [candidate]);

  const handleAssignScheme = async () => {
    if (!assignSchemeId || !candidate) return;
    setAssignBusy(true);
    setDiffError("");
    try {
      await adminService.updateRuleCandidate(candidate.candidate_id, {
        scheme_id: assignSchemeId,
      });
      setLinkedSchemeId(assignSchemeId);
      await loadDiff();
    } catch (err) {
      setDiffError(extractApiErrorMessage(err, "Failed to link target scheme."));
    } finally {
      setAssignBusy(false);
    }
  };

  const handleCreateAndAssignScheme = async () => {
    const trimmed = newSchemeName.trim();
    if (!trimmed || !candidate) return;
    setAssignBusy(true);
    setDiffError("");
    try {
      const createdRes = await api.post("/admin/schemes", {
        scheme_name: trimmed,
        status: "ACTIVE",
      });
      const created = createdRes?.data;
      if (!created?.scheme_id) {
        throw new Error("Scheme creation did not return a scheme_id.");
      }
      setSchemes((prev) => [created, ...prev]);
      await adminService.updateRuleCandidate(candidate.candidate_id, {
        scheme_id: created.scheme_id,
      });
      setLinkedSchemeId(created.scheme_id);
      setCreatingScheme(false);
      await loadDiff();
    } catch (err) {
      setDiffError(extractApiErrorMessage(err, "Failed to create and link scheme."));
    } finally {
      setAssignBusy(false);
    }
  };

  const handlePublish = async () => {
    if (!diff || !changeSummary.trim()) return;
    setPublishing(true);
    setPublishError("");

    try {
      const res = await adminService.publishRuleCandidate(candidate.candidate_id, {
        change_summary: changeSummary.trim(),
        expected_active_version_id: diff.current_active_version_id || undefined,
      });
      setConfirming(false);
      onPublished(res.data);
    } catch (err) {
      const status = err?.response?.status;
      if (status === 409) {
        setPublishError(
          "The active rule version changed since this diff was generated. Refresh the diff before publishing."
        );
      } else {
        setPublishError(extractApiErrorMessage(err, "Publication failed."));
      }
      setConfirming(false);
    } finally {
      setPublishing(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-xs overflow-y-auto">
      <div className="relative w-full max-w-4xl bg-paper rounded-lg shadow-xl border border-line flex flex-col max-h-[90vh]">
        {/* Modal Header */}
        <div className="flex items-center justify-between p-4 border-b border-line bg-paper-raised">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-lg font-bold text-ink">
                Candidate Policy Diff &amp; Governance Publishing
              </h2>
              {diff && (
                <span className="text-xs px-2 py-0.5 rounded font-mono font-bold bg-accent-tint text-accent-ink border border-accent">
                  Target: v{diff.target_version_number}
                </span>
              )}
            </div>
            <p className="text-xs text-ink-soft mt-0.5">
              Review side-by-side differences before activating this candidate as an immutable published version.
            </p>
          </div>
          <button
            type="button"
            className="text-ink-soft hover:text-ink text-xl font-bold p-1"
            onClick={onClose}
            aria-label="Close modal"
          >
            &times;
          </button>
        </div>

        {/* Modal Body */}
        <div className="p-5 overflow-y-auto flex-1 space-y-4 text-xs">
          {loading && (
            <div className="py-12 text-center text-ink-soft">
              <p className="font-semibold text-sm">Computing deterministic policy diff…</p>
              <p className="text-xs mt-1">Comparing candidate AST against active scheme rule version.</p>
            </div>
          )}

          {!linkedSchemeId && !loading && (
            <div className="p-4 rounded bg-amber-50 border border-amber-300 text-amber-900 space-y-3">
              <p className="font-bold">{candidate.scheme_name ? `Detected scheme: ${candidate.scheme_name}` : "Link Target Scheme Before Publishing"}</p>
              {candidate.source_discovery_candidate_id ? (
                <p>This rule-only extraction is linked to a discovered scheme. Review its complete metadata, benefits, documents, and rules in Discovery Review before preparing the governed publication package. <Link className="font-semibold underline" to={`/admin/discovery?candidate=${candidate.source_discovery_candidate_id}`} onClick={onClose}>Open {candidate.scheme_name || "discovered scheme"} review</Link>.</p>
              ) : (
                <p>This candidate was extracted from an unlinked source snapshot. Select an existing scheme to preview the rule diff. For a new scheme, first create its complete reviewed intelligence package from Discovery Review.</p>
              )}
              <div className="flex items-center gap-2 flex-wrap">
                <select
                  aria-label="Select Target Scheme"
                  className="text-xs border border-amber-400 rounded px-2.5 py-1.5 bg-white text-ink min-w-[240px]"
                  value={assignSchemeId}
                  onChange={(e) => setAssignSchemeId(e.target.value)}
                  disabled={assignBusy}
                >
                  <option value="">Choose a scheme…</option>
                  {schemes.map((s, idx) => (
                    <option key={s.scheme_id || `scheme-${idx}`} value={s.scheme_id}>
                      {s.scheme_name}
                    </option>
                  ))}
                </select>
                <Button
                  size="sm"
                  variant="primary"
                  disabled={!assignSchemeId || assignBusy}
                  onClick={handleAssignScheme}
                >
                  {assignBusy ? "Linking…" : "Assign Scheme & Load Diff"}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={assignBusy}
                  onClick={() => setCreatingScheme((v) => !v)}
                >
                  {creatingScheme ? "Cancel" : "+ Create New Scheme"}
                </Button>
              </div>
              {creatingScheme && (
                <div className="flex items-center gap-2 flex-wrap pt-2 border-t border-amber-200">
                  <input
                    type="text"
                    aria-label="New Scheme Name"
                    placeholder="Enter new scheme name…"
                    className="text-xs border border-amber-400 rounded px-2.5 py-1.5 bg-white text-ink min-w-[240px]"
                    value={newSchemeName}
                    onChange={(e) => setNewSchemeName(e.target.value)}
                    disabled={assignBusy}
                  />
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={!newSchemeName.trim() || assignBusy}
                    onClick={handleCreateAndAssignScheme}
                  >
                    {assignBusy ? "Creating…" : "Create, Assign & Load Diff"}
                  </Button>
                </div>
              )}
            </div>
          )}

          {diffError && (
            <div className="p-3 rounded bg-excl-tint border border-excl/30 text-excl-ink">
              <p className="font-bold">Error loading diff</p>
              <p className="mt-1">{diffError}</p>
              <Button size="sm" variant="secondary" className="mt-2" onClick={loadDiff}>
                Retry
              </Button>
            </div>
          )}

          {publishError && (
            <div className="p-3 rounded bg-excl-tint border border-excl/30 text-excl-ink">
              <p className="font-bold">Publication Error</p>
              <p className="mt-1">{publishError}</p>
              {publishError.includes("Refresh the diff") && (
                <Button size="sm" variant="secondary" className="mt-2" onClick={loadDiff}>
                  Refresh Diff
                </Button>
              )}
            </div>
          )}

          {diff && !loading && (
            <>
              {/* Summary Bar */}
              <div className="p-3 bg-paper-raised border border-line rounded flex flex-wrap items-center justify-between gap-3">
                <div>
                  <span className="font-bold text-ink">
                    {diff.summary ||
                      (diff.is_initial_version
                        ? `Initial version v${diff.target_version_number}`
                        : `Publish target: v${diff.target_version_number} (current: v${diff.current_version_number || "legacy"})`)}
                  </span>
                  {diff.is_initial_version && (
                    <span className="ml-2 text-[11px] px-2 py-0.5 rounded bg-blue-100 text-blue-800 font-semibold">
                      Initial Published Version
                    </span>
                  )}
                </div>
                <div className="font-mono text-[11px] text-ink-soft">
                  Candidate Hash:{" "}
                  <span className="font-bold">
                    {diff.candidate_hash ? `${diff.candidate_hash.slice(0, 12)}…` : "—"}
                  </span>
                </div>
              </div>

              {/* Logic Changes Alert */}
              {diff.logic_changes && diff.logic_changes.length > 0 && (
                <div className="p-3 rounded bg-purple-50 border border-purple-200 text-purple-900">
                  <h4 className="font-bold mb-1">Logic Group Modifications</h4>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {diff.logic_changes.map((lc, idx) => (
                      <li key={idx}>
                        {typeof lc === "string"
                          ? lc
                          : lc.description ||
                            `Logic structure modified: ${lc.old_operator} → ${lc.new_operator}`}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Condition Changes List */}
              <div>
                <h4 className="font-bold text-ink mb-2">Detailed Condition Changes</h4>
                {((diff.changes || diff.condition_changes) && (diff.changes || diff.condition_changes).length > 0) ? (
                  <div className="border border-line rounded divide-y divide-line/60 bg-paper">
                    {(diff.changes || diff.condition_changes).map((change, idx) => (
                      <div key={idx} className="p-2.5 flex items-start justify-between gap-3">
                        <div className="space-y-0.5 flex-1">
                          <div className="flex items-center gap-2">
                            <span
                              className={`text-[10px] font-mono px-1.5 py-0.5 rounded font-bold border ${
                                CHANGE_BADGE_STYLES[change.change_type] || "bg-gray-100 text-gray-700"
                              }`}
                            >
                              {change.change_type}
                            </span>
                            <span className="font-mono font-bold text-ink">{change.parameter_name}</span>
                          </div>
                          <p className="text-ink mt-0.5">
                            {change.explanation ||
                              change.description ||
                              (change.change_type === "MODIFIED"
                                ? `${change.old_operator} ${change.old_value} → ${change.new_operator} ${change.new_value}`
                                : change.change_type === "ADDED"
                                ? `${change.new_operator} ${change.new_value}`
                                : `${change.old_operator} ${change.old_value}`)}
                          </p>
                          {(change.new_description || change.description) && (
                            <p className="text-ink-soft text-[11px] italic font-serif">
                              &ldquo;{change.new_description || change.description}&rdquo;
                            </p>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-ink-soft italic">No condition differences detected.</p>
                )}
              </div>

              {/* Side-by-side Natural Language Explanations */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-2">
                <Card className="bg-paper-raised">
                  <h4 className="font-bold text-ink-soft mb-1 text-[11px] uppercase tracking-wider">
                    Current Active Policy {diff.current_version_number ? `(v${diff.current_version_number})` : "(Legacy)"}
                  </h4>
                  <p className="font-serif italic text-ink">
                    {diff.current_tree_explanation || "No active canonical rule version exists."}
                  </p>
                </Card>
                <Card className="bg-paper-raised border-accent">
                  <h4 className="font-bold text-accent-ink mb-1 text-[11px] uppercase tracking-wider">
                    Proposed Candidate Policy (v{diff.target_version_number})
                  </h4>
                  <p className="font-serif italic text-ink font-semibold">
                    {diff.candidate_tree_explanation || "No rules defined."}
                  </p>
                </Card>
              </div>

              {/* Change Summary Form */}
              <div className="pt-2 border-t border-line space-y-2">
                <label className="block font-bold text-ink">
                  Change Summary (Required for Audit Trail)
                </label>
                <textarea
                  className="w-full p-2 border border-line rounded bg-white text-ink text-xs"
                  rows={2}
                  placeholder="e.g. Updated annual family income threshold according to latest government notification."
                  value={changeSummary}
                  onChange={(e) => setChangeSummary(e.target.value)}
                />
                <p className="text-[11px] text-ink-soft">
                  This summary will be permanently stamped on the immutable version record and recorded in the audit trail.
                </p>
              </div>

              {!diff.has_changes && (
                <div className="p-3 bg-amber-50 border border-amber-200 text-amber-800 rounded font-semibold">
                  Notice: The candidate policy is identical to the current active policy. Duplicate publications are blocked.
                </div>
              )}
            </>
          )}
        </div>

        {/* Modal Footer */}
        <div className="p-4 border-t border-line bg-paper-raised flex items-center justify-between">
          <Button size="sm" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="primary"
              disabled={loading || !diff || !diff.has_changes || !changeSummary.trim() || publishing}
              onClick={() => setConfirming(true)}
            >
              {diff ? `Publish Version v${diff.target_version_number}` : "Publish Version"}
            </Button>
          </div>
        </div>
      </div>

      {/* Confirmation Dialog */}
      {confirming && (
        <ConfirmDialog
          title={`Publish Scheme Rule Version v${diff?.target_version_number}?`}
          confirmLabel={publishing ? "Publishing…" : "Confirm & Activate"}
          busy={publishing}
          onConfirm={handlePublish}
          onCancel={() => setConfirming(false)}
          body={
            <div className="space-y-2 text-xs">
              <p>
                This will create an <strong>immutable SchemeRuleVersion (v{diff?.target_version_number})</strong> and
                make it the active policy for this scheme.
              </p>
              <p className="text-ink-soft">
                Any previously active rule version will be automatically superseded. Eligibility assessments will
                immediately evaluate citizens using this new canonical AST.
              </p>
              <p className="font-semibold text-accent-ink">
                Summary: &ldquo;{changeSummary.trim()}&rdquo;
              </p>
            </div>
          }
        />
      )}
    </div>
  );
}
