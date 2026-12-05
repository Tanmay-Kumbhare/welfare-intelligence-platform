import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import Button from "../../components/ui/Button";
import Card from "../../components/ui/Card";
import Input from "../../components/ui/Input";
import Select from "../../components/ui/Select";
import { ErrorState, LoadingState } from "../../components/ui/StatusStates";
import { extractApiErrorMessage } from "../../utils/apiError";
import { api } from "../../services/api";
import AdminListTable from "../../components/admin/AdminListTable";
import useAdminList from "../../components/admin/useAdminList";
import {
  ITEM_STATUSES,
  ITEM_STATUS_STYLES,
  PROCESSING_STATUS_STYLES,
  RUN_STATUS_STYLES,
  StatusPill,
  formatDateTime,
  formatDuration,
  shortId,
} from "../../components/admin/ingestionVocabulary";

const ITEM_STATUS_FILTERS = ["ALL", ...ITEM_STATUSES];

function Counters({ run }) {
  const cells = [
    ["Resources discovered", run.records_discovered ?? 0],
    ["Items", run.item_count ?? 0],
    ["Succeeded", run.succeeded_count ?? 0],
    ["Failed", run.failed_count ?? 0],
    ["Skipped", run.skipped_count ?? 0],
    ["Snapshots", run.snapshot_count ?? (run.records_created ?? 0)],
  ];
  return (
    <Card className="mb-5">
      <div className="grid grid-cols-2 md:grid-cols-6 gap-4 text-xs">
        {cells.map(([label, value]) => (
          <div key={label}>
            <p className="text-ink-soft">{label}</p>
            <p className="text-ink text-lg mt-0.5">{value}</p>
          </div>
        ))}
      </div>
    </Card>
  );
}

export default function AdminIngestionRunDetailPage() {
  const { id } = useParams();
  const [run, setRun] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const items = useAdminList(`/admin/ingestion-runs/${id}/items`, {
    initialFilters: { status: "ALL" },
    initialSortBy: "started_at",
    initialSortOrder: "asc",
  });

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const response = await api.get(`/admin/ingestion-runs/${id}`);
      setRun(response.data);
    } catch (requestError) {
      setError(extractApiErrorMessage(requestError, "Could not load ingestion run."));
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  const itemColumns = [
    {
      key: "resource",
      label: "Resource",
      render: (item) =>
        item.resource_id ? (
          <div className="min-w-0">
            <Link
              to={`/admin/resources/${item.resource_id}`}
              className="text-accent-ink hover:underline"
            >
              {item.resource_name || shortId(item.resource_id)}
            </Link>
            <p className="text-xs text-ink-soft font-mono break-all">
              {item.resource_url || "—"}
            </p>
          </div>
        ) : (
          <span className="text-xs text-ink-soft">Source base URL</span>
        ),
    },
    {
      key: "status",
      label: "Status",
      sortKey: "status",
      render: (item) => <StatusPill value={item.status} styles={ITEM_STATUS_STYLES} />,
    },
    {
      key: "started_at",
      label: "Started",
      sortKey: "started_at",
      className: "text-xs text-ink-soft",
      render: (item) => formatDateTime(item.started_at),
    },
    {
      key: "http_status",
      label: "HTTP",
      className: "text-xs text-ink-soft font-mono",
      render: (item) => item.http_status ?? "—",
    },
    {
      key: "duration",
      label: "Duration",
      className: "text-xs text-ink-soft",
      render: (item) => formatDuration(item.duration_seconds),
    },
    {
      key: "snapshot",
      label: "Snapshot",
      className: "text-xs",
      render: (item) =>
        item.source_document_id ? (
          <Link
            to={`/admin/snapshots/${item.source_document_id}`}
            className="text-accent-ink hover:underline"
          >
            {item.snapshot?.document_name || shortId(item.source_document_id)}
            {item.snapshot ? ` · v${item.snapshot.version}` : ""}
          </Link>
        ) : (
          <span className="text-ink-soft">—</span>
        ),
    },
    {
      key: "error",
      label: "Error",
      className: "text-xs text-excl-ink max-w-[24ch] truncate",
      render: (item) => item.error_detail || "",
    },
  ];

  const snapshotColumns = [
    {
      key: "snapshot",
      label: "Snapshot",
      render: (doc) => (
        <div className="min-w-0">
          <Link
            to={`/admin/snapshots/${doc.source_document_id}`}
            className="text-accent-ink hover:underline"
          >
            {doc.document_name}
          </Link>
          <p className="text-xs text-ink-soft">v{doc.version}</p>
        </div>
      ),
    },
    {
      key: "resource",
      label: "Resource",
      className: "text-xs",
      render: (doc) =>
        doc.resource_id ? (
          <Link
            to={`/admin/resources/${doc.resource_id}`}
            className="text-accent-ink hover:underline"
          >
            {doc.resource_name || shortId(doc.resource_id)}
          </Link>
        ) : (
          <span className="text-ink-soft">base URL</span>
        ),
    },
    {
      key: "http_status",
      label: "HTTP",
      className: "text-xs text-ink-soft font-mono",
      render: (doc) => doc.http_status ?? "—",
    },
    {
      key: "content",
      label: "Content",
      className: "text-xs text-ink-soft",
      render: (doc) =>
        doc.content_type
          ? `${doc.content_type}${doc.content_length ? ` · ${doc.content_length.toLocaleString()} B` : ""}`
          : "—",
    },
    {
      key: "processing_status",
      label: "Processing",
      render: (doc) => (
        <StatusPill value={doc.processing_status} styles={PROCESSING_STATUS_STYLES} />
      ),
    },
    {
      key: "retrieved_at",
      label: "Fetched",
      className: "text-xs text-ink-soft",
      render: (doc) => formatDateTime(doc.retrieved_at),
    },
  ];

  if (loading) return <LoadingState label="Loading ingestion run…" />;
  if (error) return <ErrorState title={error} message="" onRetry={load} />;

  return (
    <div>
      <div className="mb-5">
        <Link to="/admin/ingestion-runs" className="text-xs text-accent-ink hover:underline">
          ← All ingestion runs
        </Link>
        <h1 className="text-[30px] mt-1 mb-1">
          Ingestion run <span className="font-mono text-xl">{shortId(run.ingestion_run_id)}</span>
        </h1>
        <p className="text-xs text-ink-soft font-mono break-all">
          {run.ingestion_run_id}
        </p>
      </div>

      <Card className="mb-5">
        <div className="grid grid-cols-2 md:grid-cols-5 gap-4 text-xs">
          <div>
            <p className="text-ink-soft">Source</p>
            <p className="mt-0.5">
              <Link
                to={`/admin/sources/${run.source_id}`}
                className="text-accent-ink hover:underline"
              >
                {run.source_name || shortId(run.source_id)}
              </Link>
            </p>
          </div>
          <div>
            <p className="text-ink-soft">Status</p>
            <p className="mt-0.5">
              <StatusPill value={run.status} styles={RUN_STATUS_STYLES} />
            </p>
          </div>
          <div>
            <p className="text-ink-soft">Started</p>
            <p className="text-ink mt-0.5">{formatDateTime(run.started_at)}</p>
          </div>
          <div>
            <p className="text-ink-soft">Completed</p>
            <p className="text-ink mt-0.5">{formatDateTime(run.completed_at)}</p>
          </div>
          <div>
            <p className="text-ink-soft">Duration</p>
            <p className="text-ink mt-0.5">{formatDuration(run.duration_seconds)}</p>
          </div>
        </div>
        {run.error_summary && (
          <p className="text-xs text-excl-ink mt-4 whitespace-pre-wrap">
            {run.error_summary}
          </p>
        )}
      </Card>

      <Counters run={run} />

      <h2 className="text-xl mb-3">Items</h2>
      <div className="flex gap-3 items-end mb-4 flex-wrap">
        <div className="w-full md:w-72">
          <Input
            id="run-item-search"
            label="Search resource"
            placeholder="Resource name or URL…"
            value={items.search}
            onChange={(event) => items.setSearch(event.target.value)}
          />
        </div>
        <Select
          id="run-item-status-filter"
          label="Item status"
          className="w-44"
          value={items.filters.status || "ALL"}
          onChange={(event) => items.setFilter("status", event.target.value)}
        >
          {ITEM_STATUS_FILTERS.map((status) => (
            <option key={status} value={status}>
              {status}
            </option>
          ))}
        </Select>
        {items.hasFilters && (
          <div className="pb-6">
            <Button variant="ghost" size="sm" onClick={items.resetFilters}>
              Clear filters
            </Button>
          </div>
        )}
        <p className="text-xs text-ink-soft pb-6" data-testid="items-total">
          {items.loading ? "Loading…" : `${items.total} item${items.total === 1 ? "" : "s"}`}
        </p>
      </div>

      <AdminListTable
        columns={itemColumns}
        rows={items.items}
        rowKey={(item) => item.item_id}
        loading={items.loading}
        error={items.error}
        onRetry={items.reload}
        emptyTitle={
          items.hasFilters ? "No items match" : "No per-resource items recorded"
        }
        emptyMessage={
          items.hasFilters
            ? "Try changing the search term or item-status filter."
            : "This run produced no items. Runs created before per-resource tracking have no item history, so their snapshots cannot be attributed to a run."
        }
        sortBy={items.sortBy}
        sortOrder={items.sortOrder}
        onSort={items.toggleSort}
        page={items.page}
        pageSize={items.pageSize}
        total={items.total}
        totalPages={items.totalPages}
        onPage={items.setPage}
        onPageSize={items.setPageSize}
      />

      <h2 className="text-xl mt-8 mb-3">Snapshots produced by this run</h2>
      <AdminListTable
        columns={snapshotColumns}
        rows={run.documents || []}
        rowKey={(doc) => doc.source_document_id}
        loading={false}
        emptyTitle="No snapshots in this run"
        emptyMessage="The run failed before storing a snapshot, or its items were skipped."
      />

      {run.contents?.length > 0 && (
        <p className="text-xs text-ink-soft mt-3">
          {run.contents.length} content variant{run.contents.length === 1 ? "" : "s"}{" "}
          stored across these snapshots. Open a snapshot to view the raw text.
        </p>
      )}
    </div>
  );
}
