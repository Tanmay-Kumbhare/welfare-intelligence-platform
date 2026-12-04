import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import Button from "../../components/ui/Button";
import Input from "../../components/ui/Input";
import Select from "../../components/ui/Select";
import { api } from "../../services/api";
import AdminListTable from "../../components/admin/AdminListTable";
import useAdminList from "../../components/admin/useAdminList";
import {
  RUN_STATUSES,
  RUN_STATUS_STYLES,
  StatusPill,
  formatDateTime,
  formatDuration,
  shortId,
} from "../../components/admin/ingestionVocabulary";

const STATUS_FILTERS = ["ALL", ...RUN_STATUSES];

export default function AdminIngestionRunsPage() {
  const list = useAdminList("/admin/ingestion-runs", {
    initialSortBy: "started_at",
    initialSortOrder: "desc",
    initialFilters: { status: "ALL", source_id: "ALL" },
  });
  const [sources, setSources] = useState([]);

  useEffect(() => {
    let cancelled = false;
    api
      .get("/admin/sources", {
        params: { page_size: 100, sort_by: "name", sort_order: "asc" },
      })
      .then((response) => {
        if (!cancelled) setSources(response.data?.items || []);
      })
      .catch(() => {
        if (!cancelled) setSources([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const columns = [
    {
      key: "run",
      label: "Run",
      render: (run) => (
        <Link
          to={`/admin/ingestion-runs/${run.ingestion_run_id}`}
          className="font-mono text-xs text-accent-ink hover:underline"
        >
          {shortId(run.ingestion_run_id)}
        </Link>
      ),
    },
    {
      key: "source",
      label: "Source",
      className: "text-xs",
      render: (run) => (
        <Link
          to={`/admin/sources/${run.source_id}`}
          className="text-accent-ink hover:underline"
        >
          {run.source_name || shortId(run.source_id)}
        </Link>
      ),
    },
    {
      key: "status",
      label: "Status",
      sortKey: "status",
      render: (run) => <StatusPill value={run.status} styles={RUN_STATUS_STYLES} />,
    },
    {
      key: "started_at",
      label: "Started",
      sortKey: "started_at",
      className: "text-xs text-ink-soft",
      render: (run) => formatDateTime(run.started_at),
    },
    {
      key: "completed_at",
      label: "Completed",
      className: "text-xs text-ink-soft",
      render: (run) => formatDateTime(run.completed_at),
    },
    {
      key: "duration",
      label: "Duration",
      className: "text-xs text-ink-soft",
      render: (run) => formatDuration(run.duration_seconds),
    },
    {
      key: "counters",
      label: "Items ok / failed / skipped",
      className: "text-xs text-ink-soft",
      render: (run) => (
        <span>
          {run.succeeded_count ?? 0} / {run.failed_count ?? 0} /{" "}
          {run.skipped_count ?? 0}
        </span>
      ),
    },
    {
      key: "snapshots",
      label: "Snapshots",
      className: "text-xs text-ink-soft",
      render: (run) => run.snapshot_count ?? 0,
    },
    {
      key: "actions",
      label: "Actions",
      render: (run) => (
        <Button size="sm" variant="ghost" to={`/admin/ingestion-runs/${run.ingestion_run_id}`}>
          Detail
        </Button>
      ),
    },
  ];

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-[30px] mb-2">Ingestion runs</h1>
        <p className="max-w-[65ch]">
          Every manual fetch attempt, newest first. Open a run to see its
          per-resource items, HTTP evidence and the snapshots it produced.
          Scheduling, retry and cancel are not implemented yet.
        </p>
      </div>

      <div className="flex gap-3 items-end mb-5 flex-wrap">
        <div className="w-full md:w-64">
          <Input
            id="run-search"
            label="Search source"
            placeholder="Source name…"
            value={list.search}
            onChange={(event) => list.setSearch(event.target.value)}
          />
        </div>
        <Select
          id="run-source-filter"
          label="Source"
          className="w-64"
          value={list.filters.source_id || "ALL"}
          onChange={(event) => list.setFilter("source_id", event.target.value)}
        >
          <option value="ALL">All sources</option>
          {sources.map((source) => (
            <option key={source.source_id} value={source.source_id}>
              {source.source_name}
            </option>
          ))}
        </Select>
        <Select
          id="run-status-filter"
          label="Status"
          className="w-44"
          value={list.filters.status || "ALL"}
          onChange={(event) => list.setFilter("status", event.target.value)}
        >
          {STATUS_FILTERS.map((status) => (
            <option key={status} value={status}>
              {status}
            </option>
          ))}
        </Select>
        {list.hasFilters && (
          <div className="pb-6">
            <Button variant="ghost" size="sm" onClick={list.resetFilters}>
              Clear filters
            </Button>
          </div>
        )}
        <p className="text-xs text-ink-soft pb-6" data-testid="runs-total">
          {list.loading ? "Loading…" : `${list.total} run${list.total === 1 ? "" : "s"}`}
        </p>
      </div>

      <AdminListTable
        columns={columns}
        rows={list.items}
        rowKey={(run) => run.ingestion_run_id}
        loading={list.loading}
        error={list.error}
        onRetry={list.reload}
        emptyTitle={list.hasFilters ? "No runs match" : "No ingestion runs yet"}
        emptyMessage={
          list.hasFilters
            ? "Try changing the source or status filter."
            : "Trigger a manual fetch from a source to create the first run."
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
    </div>
  );
}
