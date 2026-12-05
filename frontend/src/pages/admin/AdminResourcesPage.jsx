import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import Button from "../../components/ui/Button";
import Card from "../../components/ui/Card";
import Input from "../../components/ui/Input";
import Select from "../../components/ui/Select";
import { extractApiErrorMessage } from "../../utils/apiError";
import { api } from "../../services/api";
import AdminListTable from "../../components/admin/AdminListTable";
import ConfirmDialog from "../../components/admin/ConfirmDialog";
import useAdminList from "../../components/admin/useAdminList";
import {
  RESOURCE_STATUSES,
  RESOURCE_TYPES,
  StatusPill,
  formatDate,
} from "../../components/admin/ingestionVocabulary";

const STATUS_FILTERS = ["ALL", ...RESOURCE_STATUSES];

function CreateResourceForm({ sources, onCreated }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState({
    source_id: "",
    resource_name: "",
    resource_url: "",
    resource_type: "CATALOGUE_PAGE",
    notes: "",
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!draft.source_id && sources.length > 0) {
      setDraft((current) => ({ ...current, source_id: sources[0].source_id }));
    }
  }, [sources, draft.source_id]);

  if (!open) {
    return (
      <Button variant="secondary" onClick={() => setOpen(true)}>
        + Register resource
      </Button>
    );
  }

  const create = async () => {
    setSaving(true);
    setError("");
    try {
      await api.post("/admin/resources", draft);
      setOpen(false);
      setDraft({
        source_id: draft.source_id,
        resource_name: "",
        resource_url: "",
        resource_type: "CATALOGUE_PAGE",
        notes: "",
      });
      onCreated();
    } catch (requestError) {
      // Duplicate normalized URLs (409) and validation errors (400) are shown
      // exactly as the backend phrased them; values are preserved.
      setError(extractApiErrorMessage(requestError, "Could not create resource."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card>
      <h3 className="text-lg text-ink mb-3">Register a resource</h3>
      {error && (
        <p role="alert" className="text-sm text-excl-ink mb-3">
          {error}
        </p>
      )}
      <div className="grid md:grid-cols-2 gap-x-5">
        <Select
          id="resource-source"
          label="Source"
          value={draft.source_id}
          onChange={(e) => setDraft({ ...draft, source_id: e.target.value })}
        >
          {sources.map((source) => (
            <option key={source.source_id} value={source.source_id}>
              {source.source_name}
            </option>
          ))}
        </Select>
        <Select
          id="resource-type"
          label="Resource type"
          value={draft.resource_type}
          onChange={(e) => setDraft({ ...draft, resource_type: e.target.value })}
        >
          {RESOURCE_TYPES.map((type) => (
            <option key={type} value={type}>
              {type}
            </option>
          ))}
        </Select>
        <Input
          id="resource-name"
          label="Resource name"
          value={draft.resource_name}
          onChange={(e) => setDraft({ ...draft, resource_name: e.target.value })}
        />
        <Input
          id="resource-url"
          label="Resource URL (https://…)"
          type="url"
          value={draft.resource_url}
          onChange={(e) => setDraft({ ...draft, resource_url: e.target.value })}
        />
        <Input
          id="resource-notes"
          label="Notes (optional)"
          value={draft.notes}
          onChange={(e) => setDraft({ ...draft, notes: e.target.value })}
        />
      </div>
      <div className="flex gap-2">
        <Button
          onClick={create}
          disabled={
            saving || !draft.source_id || !draft.resource_name || !draft.resource_url
          }
        >
          {saving ? "Creating…" : "Create resource"}
        </Button>
        <Button variant="secondary" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
      <p className="text-xs text-ink-soft mt-3">
        URLs are normalized (lowercase host, no fragment/trailing slash, session
        params stripped) before the duplicate check.
      </p>
    </Card>
  );
}

export default function AdminResourcesPage() {
  const list = useAdminList("/admin/resources", {
    initialSortBy: "created_at",
    initialSortOrder: "desc",
    initialFilters: { status: "ALL", source_id: "ALL" },
  });
  const [sources, setSources] = useState([]);
  const [message, setMessage] = useState("");
  const [actionError, setActionError] = useState("");
  const [pendingRetire, setPendingRetire] = useState(null);
  const [retiring, setRetiring] = useState(false);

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
        // The source list is a filter convenience; the registry still works
        // without it, so a failure here never blocks the page.
        if (!cancelled) setSources([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const confirmRetire = async () => {
    if (!pendingRetire) return;
    setRetiring(true);
    setActionError("");
    setMessage("");
    try {
      await api.post(`/admin/resources/${pendingRetire.resource_id}/retire`);
      setMessage(`${pendingRetire.resource_name} retired.`);
      setPendingRetire(null);
      list.reload();
    } catch (requestError) {
      setActionError(extractApiErrorMessage(requestError, "Retire failed."));
    } finally {
      setRetiring(false);
    }
  };

  const columns = [
    {
      key: "resource_name",
      label: "Resource",
      sortKey: "name",
      render: (resource) => (
        <div className="min-w-0">
          <Link
            to={`/admin/resources/${resource.resource_id}`}
            className="text-ink hover:text-accent-ink"
          >
            {resource.resource_name}
          </Link>
          <p className="text-xs text-ink-soft font-mono break-all">
            {resource.resource_url}
          </p>
        </div>
      ),
    },
    {
      key: "source",
      label: "Source",
      className: "text-xs text-ink-soft",
      render: (resource) => (
        <Link
          to={`/admin/sources/${resource.source_id}`}
          className="text-accent-ink hover:underline"
        >
          {resource.source_name || "—"}
        </Link>
      ),
    },
    {
      key: "resource_type",
      label: "Type",
      className: "text-xs text-ink-soft",
      render: (resource) => resource.resource_type,
    },
    {
      key: "status",
      label: "Status",
      sortKey: "status",
      render: (resource) => <StatusPill value={resource.status} />,
    },
    {
      key: "last_checked_at",
      label: "Last fetched",
      className: "text-xs text-ink-soft",
      render: (resource) => formatDate(resource.last_checked_at),
    },
    {
      key: "created_at",
      label: "Registered",
      sortKey: "created_at",
      className: "text-xs text-ink-soft",
      render: (resource) => formatDate(resource.created_at),
    },
    {
      key: "actions",
      label: "Actions",
      render: (resource) => (
        <div className="flex gap-2 flex-wrap">
          <Button size="sm" variant="ghost" to={`/admin/resources/${resource.resource_id}`}>
            Open
          </Button>
          {resource.status !== "RETIRED" && (
            <Button size="sm" variant="danger" onClick={() => setPendingRetire(resource)}>
              Retire
            </Button>
          )}
        </div>
      ),
    },
  ];

  return (
    <div>
      <div className="mb-6 flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[30px] mb-2">Resources</h1>
          <p className="max-w-[60ch]">
            The catalogue pages, scheme pages, PDFs and portals each source
            serves. Ingestion fetches ACTIVE resources one by one and records a
            snapshot per resource.
          </p>
        </div>
        <CreateResourceForm sources={sources} onCreated={list.reload} />
      </div>

      {message && (
        <div className="mb-4 text-[13px] text-ok-ink bg-ok-tint border border-ok-tint rounded-sm px-3 py-2">
          {message}
        </div>
      )}
      {actionError && (
        <div
          role="alert"
          className="mb-4 text-[13px] text-excl-ink bg-excl-tint border border-excl-tint rounded-sm px-3 py-2"
        >
          {actionError}
        </div>
      )}

      <div className="flex gap-3 items-end mb-5 flex-wrap">
        <div className="w-full md:w-72">
          <Input
            id="resource-search"
            label="Search"
            placeholder="Resource name or URL…"
            value={list.search}
            onChange={(event) => list.setSearch(event.target.value)}
          />
        </div>
        <Select
          id="resource-source-filter"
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
          id="resource-status-filter"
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
        <p className="text-xs text-ink-soft pb-6" data-testid="resources-total">
          {list.loading
            ? "Loading…"
            : `${list.total} resource${list.total === 1 ? "" : "s"}`}
        </p>
      </div>

      <AdminListTable
        columns={columns}
        rows={list.items}
        rowKey={(resource) => resource.resource_id}
        loading={list.loading}
        error={list.error}
        onRetry={list.reload}
        emptyTitle={list.hasFilters ? "No resources match" : "No resources yet"}
        emptyMessage={
          list.hasFilters
            ? "Try changing the search term or filters."
            : "Register a resource under a source to start ingesting."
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

      {pendingRetire && (
        <ConfirmDialog
          title={`Retire ${pendingRetire.resource_name}?`}
          body={
            <>
              <p>
                The resource becomes <strong>RETIRED</strong>. Ingestion stops
                fetching it, but it remains visible in the registry.
              </p>
              <p>
                Existing snapshots and ingestion history are preserved. This can
                be reversed by setting the status back to ACTIVE from the
                resource detail page.
              </p>
            </>
          }
          confirmLabel="Retire resource"
          danger
          busy={retiring}
          onConfirm={confirmRetire}
          onCancel={() => setPendingRetire(null)}
        />
      )}
    </div>
  );
}
