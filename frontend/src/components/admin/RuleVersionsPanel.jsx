import { useCallback, useEffect, useState } from "react";
import Button from "../ui/Button";
import Card from "../ui/Card";
import Badge from "../ui/Badge";
import ConfirmDialog from "./ConfirmDialog";
import { EmptyState, ErrorState, LoadingState } from "../ui/StatusStates";
import { adminService } from "../../services/api";
import { extractApiErrorMessage } from "../../utils/apiError";

function formatDateTime(isoString) {
  if (!isoString) return "—";
  try {
    return new Date(isoString).toLocaleString();
  } catch {
    return String(isoString);
  }
}

function NodeRenderer({ node, depth = 0 }) {
  if (!node) return null;

  const isGroup =
    node.type === "group" ||
    node.node_type === "LOGICAL_GROUP" ||
    (Array.isArray(node.children) && !node.parameter_name);

  if (isGroup) {
    const operator = node.operator || node.logical_operator || "AND";
    const children = node.children || [];
    const label = node.group_name || node.description;
    return (
      <div className={`p-3 rounded-md border border-line/60 bg-paper-raised/40 ${depth > 0 ? "ml-4 mt-2" : ""}`}>
        <div className="flex items-center gap-2 mb-2">
          <Badge variant={operator === "AND" ? "neutral" : "excl"}>{operator}</Badge>
          <span className="text-xs text-ink-soft">
            {children.length} condition{children.length === 1 ? "" : "s"}
          </span>
          {label && (
            <span className="text-xs text-ink-muted italic">— {label}</span>
          )}
        </div>
        <div className="space-y-2">
          {children.map((child, idx) => (
            <NodeRenderer key={child.node_id || idx} node={child} depth={depth + 1} />
          ))}
        </div>
      </div>
    );
  }

  const targetVal = node.required_value ?? node.target_value;
  const description = node.rule_description || node.description;

  return (
    <div className={`p-2.5 rounded-sm border border-line bg-paper text-sm flex flex-wrap items-center justify-between gap-2 ${depth > 0 ? "ml-4" : ""}`}>
      <div className="flex items-center gap-2 flex-wrap">
        <span className="font-mono text-xs font-semibold px-2 py-0.5 rounded bg-paper-raised text-ink">
          {node.parameter_name}
        </span>
        <span className="font-mono text-xs text-accent-ink font-bold">
          {node.operator}
        </span>
        <span className="font-mono text-xs px-2 py-0.5 rounded bg-canvas text-ink border border-line/50">
          {targetVal !== undefined && targetVal !== null ? String(targetVal) : "—"}
        </span>
        {node.unit && <span className="text-xs text-ink-muted">({node.unit})</span>}
      </div>
      {description && (
        <span className="text-xs text-ink-soft truncate max-w-xs">{description}</span>
      )}
    </div>
  );
}

export default function RuleVersionsPanel({ schemeId, onVersionsChanged }) {
  const [versions, setVersions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedVersion, setSelectedVersion] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState("");
  const [rollbackTarget, setRollbackTarget] = useState(null);
  const [rollbackReason, setRollbackReason] = useState("");
  const [rollbackBusy, setRollbackBusy] = useState(false);
  const [rollbackError, setRollbackError] = useState("");
  const [rollbackNotice, setRollbackNotice] = useState("");

  const loadVersions = useCallback(() => {
    setLoading(true);
    setError("");
    adminService
      .listSchemeRuleVersions(schemeId)
      .then((res) => {
        const items = Array.isArray(res.data) ? res.data : res.data?.items || [];
        setVersions(items);
        if (onVersionsChanged) onVersionsChanged(items);
      })
      .catch((err) => {
        setError(extractApiErrorMessage(err, "Could not load rule versions."));
      })
      .finally(() => {
        setLoading(false);
      });
  }, [schemeId, onVersionsChanged]);

  useEffect(() => {
    loadVersions();
  }, [loadVersions]);

  const viewDetail = async (versionId) => {
    setLoadingDetail(true);
    setDetailError("");
    try {
      const res = await adminService.getSchemeRuleVersion(schemeId, versionId);
      setSelectedVersion(res.data);
    } catch (err) {
      setDetailError(extractApiErrorMessage(err, "Failed to load version details."));
    } finally {
      setLoadingDetail(false);
    }
  };

  const openRollbackDialog = (ver) => {
    setRollbackTarget(ver);
    setRollbackReason("");
    setRollbackError("");
  };

  const confirmRollback = async () => {
    if (!rollbackTarget) return;
    if (rollbackReason.trim().length < 3) {
      setRollbackError("Please enter a brief reason (at least 3 characters) for audit logging.");
      return;
    }
    const activeVer = versions.find((v) => v.status === "ACTIVE");
    setRollbackBusy(true);
    setRollbackError("");
    try {
      const res = await adminService.rollbackSchemeRuleVersion(
        schemeId,
        rollbackTarget.version_id,
        {
          reason: rollbackReason.trim(),
          expected_active_version_id: activeVer?.version_id || undefined,
        }
      );
      const created = res.data;
      setRollbackTarget(null);
      setRollbackReason("");
      setRollbackNotice(
        `Rolled back to v${rollbackTarget.version_number} rules; v${created.version_number} is now ACTIVE.`
      );
      loadVersions();
    } catch (err) {
      setRollbackError(extractApiErrorMessage(err, "Rollback failed."));
    } finally {
      setRollbackBusy(false);
    }
  };

  if (loading) {
    return <LoadingState label="Loading rule versions..." />;
  }

  if (error) {
    return <ErrorState title="Failed to load rule versions" message={error} onRetry={loadVersions} />;
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-ink">Rule Version History</h2>
          <p className="text-xs text-ink-soft">
            Immutable, audit-ready rule versions published for this scheme.
          </p>
        </div>
        <Button size="sm" variant="ghost" onClick={loadVersions}>
          Refresh
        </Button>
      </div>

      {rollbackNotice && (
        <div role="status" className="p-3 rounded-sm bg-ok-tint/30 border border-ok/40 text-xs text-ok-ink">
          {rollbackNotice}
        </div>
      )}

      {detailError && <p className="text-sm text-excl-ink">{detailError}</p>}

      {selectedVersion && (
        <Card className="border-accent/40 bg-paper-raised/60">
          <div className="flex items-start justify-between gap-4 mb-4 pb-3 border-b border-line">
            <div>
              <div className="flex items-center gap-2">
                <h3 className="text-base font-semibold text-ink">
                  Version v{selectedVersion.version_number} Details
                </h3>
                <Badge variant={selectedVersion.status === "ACTIVE" ? "ok" : "neutral"}>
                  {selectedVersion.status}
                </Badge>
              </div>
              <p className="text-xs text-ink-soft mt-1">
                Published on {formatDateTime(selectedVersion.published_at)}
              </p>
            </div>
            <Button size="sm" variant="ghost" onClick={() => setSelectedVersion(null)}>
              Close details
            </Button>
          </div>

          <div className="grid md:grid-cols-2 gap-4 text-xs mb-4">
            <div className="p-3 bg-paper rounded border border-line">
              <span className="text-ink-soft block mb-1">Change Summary</span>
              <p className="text-ink font-medium">{selectedVersion.change_summary || "—"}</p>
              {selectedVersion.human_explanation && (
                <p className="text-ink-soft italic mt-2">{selectedVersion.human_explanation}</p>
              )}
            </div>
            <div className="p-3 bg-paper rounded border border-line space-y-1">
              <div>
                <span className="text-ink-soft">Tree Hash: </span>
                <code className="font-mono text-ink text-[11px] break-all">{selectedVersion.tree_hash}</code>
              </div>
              <div>
                <span className="text-ink-soft">Publisher: </span>
                <span className="font-mono text-ink text-[11px]">
                  {selectedVersion.publisher_email || selectedVersion.published_by_user_id || "—"}
                </span>
              </div>
              <div>
                <span className="text-ink-soft">Approver: </span>
                <span className="font-mono text-ink text-[11px]">
                  {selectedVersion.approver_email || selectedVersion.approved_by_user_id || "—"}
                </span>
              </div>
              {selectedVersion.candidate_id && (
                <div>
                  <span className="text-ink-soft">Source Candidate: </span>
                  <span className="font-mono text-ink text-[11px]">{selectedVersion.candidate_id}</span>
                </div>
              )}
            </div>
          </div>

          <div>
            <h4 className="text-xs font-semibold text-ink uppercase tracking-wider mb-2">
              Rule Tree Policy
            </h4>
            <div className="max-h-96 overflow-y-auto">
              <NodeRenderer node={selectedVersion.rule_tree} />
            </div>
          </div>
        </Card>
      )}

      {versions.length === 0 ? (
        <EmptyState
          title="No versioned rule policies"
          message="No versioned rule policies have been published yet for this scheme. Eligibility is currently evaluated against legacy scheme rules."
        />
      ) : (
        <div className="overflow-x-auto border border-line rounded-sm">
          <table className="w-full text-left text-sm">
            <thead className="bg-paper-raised text-xs text-ink-soft border-b border-line">
              <tr>
                <th className="py-2.5 px-3">Version</th>
                <th className="py-2.5 px-3">Status</th>
                <th className="py-2.5 px-3">Change Summary</th>
                <th className="py-2.5 px-3">Conditions</th>
                <th className="py-2.5 px-3">Published At</th>
                <th className="py-2.5 px-3">Tree Hash</th>
                <th className="py-2.5 px-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {versions.map((ver) => {
                const isActive = ver.status === "ACTIVE";
                const condCount = ver.criteria_count ?? ver.criterion_count ?? 0;
                return (
                  <tr
                    key={ver.version_id}
                    className={`hover:bg-paper-raised/40 transition-colors ${
                      isActive ? "bg-accent/5" : ""
                    }`}
                  >
                    <td className="py-2.5 px-3 font-semibold text-ink">
                      v{ver.version_number}
                    </td>
                    <td className="py-2.5 px-3">
                      <Badge variant={isActive ? "ok" : ver.status === "ROLLED_BACK" ? "excl" : "neutral"}>
                        {ver.status}
                      </Badge>
                    </td>
                    <td className="py-2.5 px-3 max-w-xs truncate text-ink" title={ver.change_summary}>
                      {ver.change_summary}
                    </td>
                    <td className="py-2.5 px-3 text-xs text-ink-soft">
                      {condCount}
                    </td>
                    <td className="py-2.5 px-3 text-xs text-ink-soft whitespace-nowrap">
                      {formatDateTime(ver.published_at)}
                    </td>
                    <td className="py-2.5 px-3">
                      <code className="text-[11px] font-mono text-ink-muted">
                        {ver.tree_hash ? `${ver.tree_hash.slice(0, 8)}...` : "—"}
                      </code>
                    </td>
                    <td className="py-2.5 px-3 text-right">
                      <div className="inline-flex items-center gap-2">
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => viewDetail(ver.version_id)}
                          disabled={loadingDetail && selectedVersion?.version_id === ver.version_id}
                        >
                          {loadingDetail && selectedVersion?.version_id === ver.version_id
                            ? "Loading..."
                            : "View details"}
                        </Button>
                        {!isActive && (
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => openRollbackDialog(ver)}
                          >
                            Roll back
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {rollbackTarget && (
        <ConfirmDialog
          title={`Roll back to Version v${rollbackTarget.version_number}`}
          confirmLabel="Confirm Rollback"
          busy={rollbackBusy}
          onConfirm={confirmRollback}
          onCancel={() => {
            setRollbackTarget(null);
            setRollbackError("");
          }}
          body={
            <div className="space-y-3">
              {rollbackError && (
                <p role="alert" className="text-xs text-excl-ink bg-excl-tint/30 p-2 rounded border border-excl/40">
                  {rollbackError}
                </p>
              )}
              <p>
                This creates a new ACTIVE version restoring the immutable rules from{" "}
                <strong>v{rollbackTarget.version_number}</strong> without deleting any historical versions.
              </p>
              <div>
                <label
                  htmlFor="rollback-reason-input"
                  className="block text-xs font-semibold text-ink mb-1"
                >
                  Rollback Reason (Required for audit trail):
                </label>
                <textarea
                  id="rollback-reason-input"
                  className="w-full text-xs p-2 border border-line rounded-sm bg-white"
                  rows={3}
                  placeholder="e.g. Restoring prior income cap after inadvertent exclusion."
                  value={rollbackReason}
                  onChange={(e) => setRollbackReason(e.target.value)}
                />
              </div>
            </div>
          }
        />
      )}
    </div>
  );
}
