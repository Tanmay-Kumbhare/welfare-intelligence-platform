import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import Badge from "../../components/ui/Badge";
import Button from "../../components/ui/Button";
import Card from "../../components/ui/Card";
import Input from "../../components/ui/Input";
import Select from "../../components/ui/Select";
import AdminListTable from "../../components/admin/AdminListTable";
import useAdminList from "../../components/admin/useAdminList";
import { formatDateTime, shortId } from "../../components/admin/ingestionVocabulary";
import { adminService } from "../../services/api";
import { extractApiErrorMessage } from "../../utils/apiError";

export const COMMON_ACTIONS = [
  "ALL",
  "SCHEME_CREATED",
  "SCHEME_UPDATED",
  "SCHEME_ARCHIVED",
  "SCHEME_RESTORED",
  "SCHEME_DELETED",
  "SCHEME_VERIFIED",
  "RULE_GROUP_CREATED",
  "RULE_GROUP_UPDATED",
  "RULE_GROUP_DELETED",
  "RULE_CREATED",
  "RULE_UPDATED",
  "RULE_DELETED",
  "DOCUMENT_CREATED",
  "DOCUMENT_UPDATED",
  "DOCUMENT_DELETED",
  "SOURCE_CREATED",
  "SOURCE_UPDATED",
  "SOURCE_ACTIVATED",
  "SOURCE_DEACTIVATED",
  "RESOURCE_CREATED",
  "RESOURCE_UPDATED",
  "RESOURCE_RETIRED",
  "SOURCE_FETCHED",
  "SNAPSHOT_LINKED",
  "SNAPSHOT_UNLINKED",
  "CITATION_LINKED",
  "CITATION_UNLINKED",
  "CITATION_VERIFIED",
  "FORM_QUESTION_UPDATED",
  "ADMIN_GRANTED",
  "ADMIN_REVOKED",
  "USER_ROLES_UPDATED",
  "ADMIN_ROLE_CHANGE_DENIED",
  "CITIZEN_VERIFICATION_UPDATED",
  "CACHE_CLEARED",
];

export const COMMON_ENTITY_TYPES = [
  "ALL",
  "SCHEME",
  "SOURCE",
  "RESOURCE",
  "INGESTION_RUN",
  "SNAPSHOT",
  "RULE",
  "RULE_GROUP",
  "DOCUMENT",
  "CITATION",
  "FORM_QUESTION",
  "USER",
  "CITIZEN",
  "CACHE",
];

export const OUTCOMES = ["ALL", "SUCCESS", "FAILED", "DENIED"];

export function getEntityRoute(entityType, entityId) {
  if (!entityId) return null;
  const type = String(entityType || "").toUpperCase();
  switch (type) {
    case "SCHEME":
      return `/admin/schemes/${entityId}`;
    case "SOURCE":
      return `/admin/sources/${entityId}`;
    case "RESOURCE":
      return `/admin/resources/${entityId}`;
    case "INGESTION_RUN":
      return `/admin/ingestion-runs/${entityId}`;
    case "SNAPSHOT":
      return `/admin/snapshots/${entityId}`;
    case "USER":
      return "/admin/users";
    default:
      return null;
  }
}

export function getActionVariant(action, outcome) {
  if (outcome === "DENIED" || outcome === "FAILED") return "excl";
  const act = String(action || "").toUpperCase();
  if (
    act.includes("DELETE") ||
    act.includes("RETIRE") ||
    act.includes("REVOKE") ||
    act.includes("ARCHIVE")
  ) {
    return "excl";
  }
  if (
    act.includes("CREATE") ||
    act.includes("RESTORE") ||
    act.includes("VERIF") ||
    act.includes("GRANT")
  ) {
    return "ok";
  }
  return "neutral";
}

function JsonBlock({ title, data }) {
  if (!data || (typeof data === "object" && Object.keys(data).length === 0)) {
    return (
      <div>
        <h4 className="text-xs font-semibold text-ink-soft uppercase tracking-wider mb-1">
          {title}
        </h4>
        <p className="text-xs text-ink-soft italic">None recorded</p>
      </div>
    );
  }

  return (
    <div>
      <h4 className="text-xs font-semibold text-ink-soft uppercase tracking-wider mb-1">
        {title}
      </h4>
      <pre
        data-testid={`json-${title.toLowerCase()}`}
        className="bg-paper border border-line rounded-sm p-3 text-xs font-mono text-ink overflow-x-auto max-h-64"
      >
        {JSON.stringify(data, null, 2)}
      </pre>
    </div>
  );
}

function AuditDetailModal({ auditId, initialItem, onClose }) {
  const [detail, setDetail] = useState(initialItem || null);
  const [loading, setLoading] = useState(!initialItem?.before_state && !initialItem?.after_state);
  const [error, setError] = useState("");
  const closeBtnRef = useRef(null);

  useEffect(() => {
    closeBtnRef.current?.focus();
    const handleKeyDown = (e) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  useEffect(() => {
    if (!auditId) return;
    let cancelled = false;
    adminService
      .getAuditLog(auditId)
      .then((res) => {
        if (!cancelled && res.data) {
          setDetail(res.data);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(extractApiErrorMessage(err, "Failed to load audit detail."));
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [auditId]);

  const entityRoute = detail ? getEntityRoute(detail.entity_type, detail.entity_id) : null;
  const outcomeVariant = detail?.outcome === "SUCCESS" ? "ok" : "excl";

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6"
      role="presentation"
    >
      <div className="absolute inset-0 bg-ink/50" onClick={onClose} />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="audit-detail-title"
        className="relative bg-paper-raised border border-line rounded-sm shadow-xl w-full max-w-3xl max-h-[90vh] flex flex-col p-6 overflow-hidden"
      >
        <div className="flex items-start justify-between gap-4 border-b border-line pb-4 mb-4">
          <div>
            <h2 id="audit-detail-title" className="text-xl text-ink font-semibold">
              Audit Event Detail
            </h2>
            <p className="text-xs text-ink-soft font-mono mt-0.5 break-all">
              ID: {auditId}
            </p>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            className="text-ink-soft hover:text-ink text-sm px-2 py-1 rounded border border-line"
            onClick={onClose}
          >
            ✕ Close
          </button>
        </div>

        <div className="overflow-y-auto space-y-5 pr-1 flex-1">
          {error && (
            <p role="alert" className="text-sm text-excl-ink bg-excl-tint p-3 rounded">
              {error}
            </p>
          )}

          {detail && (
            <>
              {/* Event Metadata */}
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-4 text-xs bg-paper p-4 rounded border border-line">
                <div>
                  <span className="text-ink-soft block font-medium">Timestamp</span>
                  <span className="text-ink">{formatDateTime(detail.created_at)}</span>
                </div>
                <div>
                  <span className="text-ink-soft block font-medium">Actor</span>
                  <span className="text-ink truncate block" title={detail.actor_email || "System"}>
                    {detail.actor_email || "System"}
                  </span>
                  {detail.actor_user_id && (
                    <span className="text-[10px] text-ink-soft font-mono block">
                      {detail.actor_user_id}
                    </span>
                  )}
                </div>
                <div>
                  <span className="text-ink-soft block font-medium">Outcome</span>
                  <Badge variant={outcomeVariant}>{detail.outcome}</Badge>
                </div>
                <div>
                  <span className="text-ink-soft block font-medium">Action</span>
                  <Badge variant={getActionVariant(detail.action, detail.outcome)}>
                    {detail.action}
                  </Badge>
                </div>
                <div>
                  <span className="text-ink-soft block font-medium">Entity Type</span>
                  <span className="text-ink font-medium">{detail.entity_type}</span>
                </div>
                <div>
                  <span className="text-ink-soft block font-medium">Entity ID</span>
                  {detail.entity_id ? (
                    <div>
                      <span className="font-mono text-ink text-[11px] block">
                        {detail.entity_id}
                      </span>
                      {entityRoute && (
                        <Link
                          to={entityRoute}
                          className="text-accent-ink hover:underline text-[11px] font-sans inline-block mt-0.5"
                        >
                          View Entity →
                        </Link>
                      )}
                    </div>
                  ) : (
                    <span className="text-ink-soft">—</span>
                  )}
                </div>
              </div>

              {/* Context if present */}
              {detail.context && Object.keys(detail.context).length > 0 && (
                <JsonBlock title="Context & Metadata" data={detail.context} />
              )}

              {/* Before / After State */}
              <div>
                <h3 className="text-sm font-semibold text-ink mb-2">Change Information</h3>
                {!detail.before_state && !detail.after_state ? (
                  <Card>
                    <p className="text-xs text-ink-soft py-2">
                      No before/after state recorded for this event.
                    </p>
                  </Card>
                ) : (
                  <div className="grid sm:grid-cols-2 gap-4">
                    <JsonBlock title="Before State" data={detail.before_state} />
                    <JsonBlock title="After State" data={detail.after_state} />
                  </div>
                )}
              </div>
            </>
          )}

          {loading && !detail && (
            <p className="text-sm text-ink-soft py-4 text-center">Loading audit details…</p>
          )}
        </div>

        <div className="border-t border-line pt-4 mt-4 flex justify-end">
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </div>
  );
}

export default function AdminAuditPage() {
  const [selectedAuditId, setSelectedAuditId] = useState(null);
  const [selectedAuditRow, setSelectedAuditRow] = useState(null);

  const list = useAdminList("/admin/audit-logs", {
    initialFilters: {
      action: "ALL",
      entity_type: "ALL",
      outcome: "ALL",
      from_date: "",
      to_date: "",
    },
    initialSortBy: "created_at",
    initialSortOrder: "desc",
    initialPageSize: 25,
    emptyFilters: {
      action: "ALL",
      entity_type: "ALL",
      outcome: "ALL",
      from_date: "",
      to_date: "",
    },
  });

  const openDetail = (row) => {
    setSelectedAuditRow(row);
    setSelectedAuditId(row.audit_id);
  };

  const closeDetail = () => {
    setSelectedAuditId(null);
    setSelectedAuditRow(null);
  };

  const columns = [
    {
      key: "created_at",
      label: "Time",
      sortKey: "created_at",
      className: "text-xs text-ink-soft whitespace-nowrap",
      render: (row) => formatDateTime(row.created_at),
    },
    {
      key: "actor_email",
      label: "Actor",
      sortKey: "actor_email",
      className: "text-xs",
      render: (row) => (
        <span className="text-ink font-medium truncate block max-w-[180px]" title={row.actor_email || "System"}>
          {row.actor_email || "System"}
        </span>
      ),
    },
    {
      key: "action",
      label: "Action",
      sortKey: "action",
      render: (row) => (
        <Badge variant={getActionVariant(row.action, row.outcome)}>
          {row.action}
        </Badge>
      ),
    },
    {
      key: "entity_type",
      label: "Entity",
      sortKey: "entity_type",
      className: "text-xs text-ink-soft font-mono",
      render: (row) => row.entity_type,
    },
    {
      key: "entity_id",
      label: "Entity ID",
      className: "text-xs font-mono",
      render: (row) => {
        if (!row.entity_id) return <span className="text-ink-soft">—</span>;
        const route = getEntityRoute(row.entity_type, row.entity_id);
        if (route) {
          return (
            <Link
              to={route}
              className="text-accent-ink hover:underline"
              title={row.entity_id}
            >
              {shortId(row.entity_id)}
            </Link>
          );
        }
        return <span title={row.entity_id}>{shortId(row.entity_id)}</span>;
      },
    },
    {
      key: "outcome",
      label: "Outcome",
      sortKey: "outcome",
      render: (row) => (
        <Badge variant={row.outcome === "SUCCESS" ? "ok" : "excl"}>
          {row.outcome}
        </Badge>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      className: "text-right",
      render: (row) => (
        <Button
          size="sm"
          variant="ghost"
          onClick={() => openDetail(row)}
        >
          Details
        </Button>
      ),
    },
  ];

  return (
    <div>
      <div className="mb-6 flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[30px] mb-2 font-display">Audit Log Explorer</h1>
          <p className="max-w-[65ch] text-sm text-ink-soft">
            Append-only administrative activity records. Trace changes, investigate
            governance and security events, inspect before/after state transitions,
            and monitor administrative actions.
          </p>
        </div>
      </div>

      {/* Filter UI */}
      <Card className="mb-6">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 items-end">
          <Input
            id="audit-search"
            label="Search"
            placeholder="Action, entity, actor, or ID…"
            value={list.search}
            onChange={(e) => list.setSearch(e.target.value)}
          />

          <Select
            id="audit-action-filter"
            label="Action"
            value={list.filters.action || "ALL"}
            onChange={(e) => list.setFilter("action", e.target.value)}
          >
            {COMMON_ACTIONS.map((action) => (
              <option key={action} value={action}>
                {action === "ALL" ? "All actions" : action}
              </option>
            ))}
          </Select>

          <Select
            id="audit-entity-filter"
            label="Entity type"
            value={list.filters.entity_type || "ALL"}
            onChange={(e) => list.setFilter("entity_type", e.target.value)}
          >
            {COMMON_ENTITY_TYPES.map((type) => (
              <option key={type} value={type}>
                {type === "ALL" ? "All entities" : type}
              </option>
            ))}
          </Select>

          <Select
            id="audit-outcome-filter"
            label="Outcome"
            value={list.filters.outcome || "ALL"}
            onChange={(e) => list.setFilter("outcome", e.target.value)}
          >
            {OUTCOMES.map((outcome) => (
              <option key={outcome} value={outcome}>
                {outcome === "ALL" ? "All outcomes" : outcome}
              </option>
            ))}
          </Select>

          <Input
            id="audit-from-date"
            label="From date"
            type="date"
            value={list.filters.from_date || ""}
            onChange={(e) => list.setFilter("from_date", e.target.value)}
          />

          <Input
            id="audit-to-date"
            label="To date"
            type="date"
            value={list.filters.to_date || ""}
            onChange={(e) => list.setFilter("to_date", e.target.value)}
          />

          <div className="flex gap-2 sm:col-span-2 lg:col-span-2">
            {list.hasFilters && (
              <Button
                variant="secondary"
                size="sm"
                onClick={list.resetFilters}
                className="mt-auto"
              >
                Reset filters
              </Button>
            )}
            <Button
              variant="secondary"
              size="sm"
              onClick={list.reload}
              className="mt-auto ml-auto"
            >
              Refresh
            </Button>
          </div>
        </div>
      </Card>

      {/* Main audit table */}
      <AdminListTable
        columns={columns}
        rows={list.items}
        rowKey={(row) => row.audit_id}
        loading={list.loading}
        error={list.error}
        onRetry={list.reload}
        emptyTitle="No audit records found"
        emptyMessage={
          list.hasFilters
            ? "Try broadening your filters or search query."
            : "No administrative activity recorded yet."
        }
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

      {/* Detail Modal */}
      {selectedAuditId && (
        <AuditDetailModal
          auditId={selectedAuditId}
          initialItem={selectedAuditRow}
          onClose={closeDetail}
        />
      )}
    </div>
  );
}
