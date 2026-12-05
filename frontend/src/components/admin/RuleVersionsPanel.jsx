import { useCallback, useEffect, useState } from "react";
import Button from "../ui/Button";
import Card from "../ui/Card";
import Badge from "../ui/Badge";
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

  if (node.node_type === "LOGICAL_GROUP") {
    const operator = node.logical_operator || "AND";
    const children = node.children || [];
    return (
      <div className={`p-3 rounded-md border border-line/60 bg-paper-raised/40 ${depth > 0 ? "ml-4 mt-2" : ""}`}>
        <div className="flex items-center gap-2 mb-2">
          <Badge variant={operator === "AND" ? "neutral" : "excl"}>{operator}</Badge>
          <span className="text-xs text-ink-soft">
            {children.length} condition{children.length === 1 ? "" : "s"}
          </span>
          {node.description && (
            <span className="text-xs text-ink-muted italic">— {node.description}</span>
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

  // CONDITION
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
          {String(node.target_value)}
        </span>
        {node.unit && <span className="text-xs text-ink-muted">({node.unit})</span>}
      </div>
      {node.description && (
        <span className="text-xs text-ink-soft truncate max-w-xs">{node.description}</span>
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

  const loadVersions = useCallback(() => {
    setLoading(true);
    setError("");
    adminService
      .listSchemeRuleVersions(schemeId)
      .then((res) => {
        setVersions(res.data || []);
        if (onVersionsChanged) onVersionsChanged(res.data || []);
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
            </div>
            <div className="p-3 bg-paper rounded border border-line space-y-1">
              <div>
                <span className="text-ink-soft">Tree Hash: </span>
                <code className="font-mono text-ink text-[11px] break-all">{selectedVersion.tree_hash}</code>
              </div>
              <div>
                <span className="text-ink-soft">Publisher: </span>
                <span className="font-mono text-ink text-[11px]">{selectedVersion.published_by_user_id || "—"}</span>
              </div>
              <div>
                <span className="text-ink-soft">Approver: </span>
                <span className="font-mono text-ink text-[11px]">{selectedVersion.approved_by_user_id || "—"}</span>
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
                      <Badge variant={isActive ? "ok" : "neutral"}>
                        {ver.status}
                      </Badge>
                    </td>
                    <td className="py-2.5 px-3 max-w-xs truncate text-ink" title={ver.change_summary}>
                      {ver.change_summary}
                    </td>
                    <td className="py-2.5 px-3 text-xs text-ink-soft">
                      {ver.criterion_count}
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
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
