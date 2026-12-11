import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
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
  PROCESSING_STATUS_STYLES,
  RESOURCE_STATUSES,
  RESOURCE_TYPES,
  RUN_STATUS_STYLES,
  SOURCE_STATUSES,
  SOURCE_TYPES,
  StatusPill,
  formatDate,
  formatDateTime,
  formatDuration,
  shortId,
} from "../../components/admin/ingestionVocabulary";

function SummaryCard({ source }) {
  const facts = [
    ["Status", <StatusPill key="status" value={source.status} />],
    ["Type", source.source_type],
    ["Discovery type", source.source_kind?.replaceAll("_", " ") || "PORTAL"],
    ["Authority", source.authority_name || "—"],
    ["Resources", source.resource_count ?? 0],
    ["Snapshots", source.document_count ?? 0],
    ["Ingestion runs", source.run_count ?? 0],
    ["Last success", formatDateTime(source.last_success_at)],
    ["Last failure", formatDateTime(source.last_failed_at)],
    ["Registered", formatDateTime(source.created_at)],
    ["Updated", formatDateTime(source.updated_at)],
  ];
  return (
    <Card className="mb-5">
      <div className="grid grid-cols-2 md:grid-cols-5 gap-4 text-xs">
        {facts.map(([label, value]) => (
          <div key={label}>
            <p className="text-ink-soft">{label}</p>
            <p className="text-ink mt-0.5 break-words">{value}</p>
          </div>
        ))}
      </div>
      <p className="text-xs text-ink-soft mt-4 font-mono break-all">
        {source.base_url || "No base URL recorded"}
      </p>
    </Card>
  );
}

function EditSourceForm({ source, onSaved }) {
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [draft, setDraft] = useState({
    source_name: source.source_name,
    source_type: source.source_type,
    base_url: source.base_url || "",
    authority_name: source.authority_name || "",
    status: source.status,
    crawl_max_depth: source.crawl_max_depth ?? 2,
    crawl_page_limit: source.crawl_page_limit ?? 250,
  });

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const response = await api.patch(`/admin/sources/${source.source_id}`, draft);
      setEditing(false);
      onSaved(response.data);
    } catch (requestError) {
      // URL validation / duplicate-name conflicts surface verbatim; the
      // draft (including the rejected URL) is kept so it can be corrected.
      setError(extractApiErrorMessage(requestError, "Save failed."));
    } finally {
      setSaving(false);
    }
  };

  if (!editing) {
    return (
      <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
        Edit metadata
      </Button>
    );
  }

  return (
    <div className="w-full border border-line rounded-sm p-4 mt-4 bg-paper-raised">
      <h3 className="text-base text-ink mb-3">Edit source</h3>
      {error && (
        <p role="alert" className="text-sm text-excl-ink mb-3">
          {error}
        </p>
      )}
      <div className="grid md:grid-cols-2 gap-x-5">
        <Input
          id="edit-source-name"
          label="Source name"
          value={draft.source_name}
          onChange={(e) => setDraft({ ...draft, source_name: e.target.value })}
        />
        <Select
          id="edit-source-type"
          label="Source type"
          value={draft.source_type}
          onChange={(e) => setDraft({ ...draft, source_type: e.target.value })}
        >
          {SOURCE_TYPES.map((type) => (
            <option key={type} value={type}>
              {type}
            </option>
          ))}
        </Select>
        <Input
          id="edit-source-url"
          label="Base URL (https://…)"
          type="url"
          value={draft.base_url}
          onChange={(e) => setDraft({ ...draft, base_url: e.target.value })}
        />
        <Input
          id="edit-source-authority"
          label="Authority name"
          value={draft.authority_name}
          onChange={(e) => setDraft({ ...draft, authority_name: e.target.value })}
        />
        <Select
          id="edit-source-status"
          label="Status"
          value={draft.status}
          onChange={(e) => setDraft({ ...draft, status: e.target.value })}
        >
          {SOURCE_STATUSES.map((status) => (
            <option key={status} value={status}>
              {status}
            </option>
          ))}
        </Select>
        <Input id="edit-source-depth" label="Crawl depth (0–5)" type="number" min="0" max="5"
          value={draft.crawl_max_depth} onChange={(e) => setDraft({ ...draft, crawl_max_depth: Number(e.target.value) })} />
        <Input id="edit-source-limit" label="Page limit (1–300)" type="number" min="1" max="300"
          value={draft.crawl_page_limit} onChange={(e) => setDraft({ ...draft, crawl_page_limit: Number(e.target.value) })} />
      </div>
      <div className="flex gap-2">
        <Button size="sm" onClick={save} disabled={saving || !draft.source_name || !draft.base_url}>
          {saving ? "Saving…" : "Save changes"}
        </Button>
        <Button
          size="sm"
          variant="secondary"
          onClick={() => {
            setEditing(false);
            setError("");
          }}
        >
          Cancel
        </Button>
      </div>
    </div>
  );
}

function AddResourceForm({ sourceId, onCreated }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState({
    resource_name: "",
    resource_url: "",
    resource_type: "CATALOGUE_PAGE",
    notes: "",
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  if (!open) {
    return (
      <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
        + Add resource
      </Button>
    );
  }

  const create = async () => {
    setSaving(true);
    setError("");
    try {
      await api.post(`/admin/sources/${sourceId}/resources`, draft);
      setOpen(false);
      setDraft({
        resource_name: "",
        resource_url: "",
        resource_type: "CATALOGUE_PAGE",
        notes: "",
      });
      onCreated();
    } catch (requestError) {
      // Duplicate normalized URL / invalid type are backend-validated and
      // surfaced verbatim; the draft stays populated.
      setError(extractApiErrorMessage(requestError, "Could not create resource."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="border border-line rounded-sm p-4 mb-4 bg-paper-raised">
      <h3 className="text-base text-ink mb-3">Register a resource</h3>
      {error && (
        <p role="alert" className="text-sm text-excl-ink mb-3">
          {error}
        </p>
      )}
      <div className="grid md:grid-cols-2 gap-x-5">
        <Input
          id="new-resource-name"
          label="Resource name"
          value={draft.resource_name}
          onChange={(e) => setDraft({ ...draft, resource_name: e.target.value })}
        />
        <Select
          id="new-resource-type"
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
          id="new-resource-url"
          label="Resource URL (https://…)"
          type="url"
          value={draft.resource_url}
          onChange={(e) => setDraft({ ...draft, resource_url: e.target.value })}
        />
        <Input
          id="new-resource-notes"
          label="Notes (optional)"
          value={draft.notes}
          onChange={(e) => setDraft({ ...draft, notes: e.target.value })}
        />
      </div>
      <div className="flex gap-2">
        <Button size="sm" onClick={create} disabled={saving || !draft.resource_name || !draft.resource_url}>
          {saving ? "Creating…" : "Create resource"}
        </Button>
        <Button size="sm" variant="secondary" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function ResourcesTab({ sourceId, onChanged }) {
  const list = useAdminList("/admin/resources", {
    initialFilters: { source_id: sourceId },
    initialPageSize: 25,
  });

  const columns = [
    {
      key: "resource_name",
      label: "Resource",
      render: (resource) => (
        <div className="min-w-0">
          <Link
            to={`/admin/resources/${resource.resource_id}`}
            className="text-accent-ink hover:underline"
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
      key: "resource_type",
      label: "Type",
      className: "text-xs text-ink-soft",
      render: (resource) => resource.resource_type,
    },
    {
      key: "status",
      label: "Status",
      render: (resource) => <StatusPill value={resource.status} />,
    },
    {
      key: "created_at",
      label: "Registered",
      className: "text-xs text-ink-soft",
      render: (resource) => formatDate(resource.created_at),
    },
    {
      key: "actions",
      label: "Actions",
      render: (resource) => (
        <Button size="sm" variant="ghost" to={`/admin/resources/${resource.resource_id}`}>
          Open
        </Button>
      ),
    },
  ];

  return (
    <div>
      <div className="flex justify-between items-center gap-3 mb-3 flex-wrap">
        <p className="text-xs text-ink-soft">
          {list.loading ? "Loading…" : `${list.total} resource${list.total === 1 ? "" : "s"}`}
        </p>
        <AddResourceForm
          sourceId={sourceId}
          onCreated={() => {
            list.reload();
            onChanged?.();
          }}
        />
      </div>
      <AdminListTable
        columns={columns}
        rows={list.items}
        rowKey={(resource) => resource.resource_id}
        loading={list.loading}
        error={list.error}
        onRetry={list.reload}
        emptyTitle="No resources registered"
        emptyMessage="Add the catalogue page, scheme pages or PDFs this source serves."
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

function RunsTab({ sourceId }) {
  const list = useAdminList("/admin/ingestion-runs", {
    initialFilters: { source_id: sourceId },
  });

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
      key: "status",
      label: "Status",
      render: (run) => <StatusPill value={run.status} styles={RUN_STATUS_STYLES} />,
    },
    {
      key: "started_at",
      label: "Started",
      className: "text-xs text-ink-soft",
      render: (run) => formatDateTime(run.started_at),
    },
    {
      key: "duration",
      label: "Duration",
      className: "text-xs text-ink-soft",
      render: (run) => formatDuration(run.duration_seconds),
    },
    {
      key: "counters",
      label: "Items (ok / failed / skipped)",
      className: "text-xs text-ink-soft",
      render: (run) => (
        <span>
          {run.item_count ?? 0} ({run.succeeded_count ?? 0} / {run.failed_count ?? 0} /{" "}
          {run.skipped_count ?? 0})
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
    <AdminListTable
      columns={columns}
      rows={list.items}
      rowKey={(run) => run.ingestion_run_id}
      loading={list.loading}
      error={list.error}
      onRetry={list.reload}
      emptyTitle="No ingestion runs yet"
      emptyMessage="Use “Fetch now” to create the first run for this source."
      page={list.page}
      pageSize={list.pageSize}
      total={list.total}
      totalPages={list.totalPages}
      onPage={list.setPage}
      onPageSize={list.setPageSize}
    />
  );
}

function SnapshotsTab({ sourceId }) {
  const list = useAdminList(`/admin/sources/${sourceId}/snapshots`, {
    initialPageSize: 25,
  });

  const columns = [
    {
      key: "snapshot",
      label: "Snapshot",
      render: (snapshot) => (
        <div className="min-w-0">
          <Link
            to={`/admin/snapshots/${snapshot.source_document_id}`}
            className="text-accent-ink hover:underline"
          >
            {snapshot.resource_name || snapshot.document_name}
          </Link>
          <p className="text-xs text-ink-soft">{snapshot.document_url} · v{snapshot.version}</p>
        </div>
      ),
    },
    {
      key: "resource",
      label: "Resource",
      className: "text-xs text-ink-soft",
      render: (snapshot) =>
        snapshot.resource_id ? (
          <Link
            to={`/admin/resources/${snapshot.resource_id}`}
            className="text-accent-ink hover:underline"
          >
            {snapshot.resource_name || shortId(snapshot.resource_id)}
          </Link>
        ) : (
          "base URL"
        ),
    },
    {
      key: "run",
      label: "Run",
      className: "text-xs",
      render: (snapshot) =>
        snapshot.ingestion_run_id ? (
          <Link
            to={`/admin/ingestion-runs/${snapshot.ingestion_run_id}`}
            className="font-mono text-accent-ink hover:underline"
          >
            {shortId(snapshot.ingestion_run_id)}
          </Link>
        ) : (
          <span className="text-ink-soft">—</span>
        ),
    },
    {
      key: "http_status",
      label: "HTTP",
      className: "text-xs text-ink-soft font-mono",
      render: (snapshot) => snapshot.http_status ?? "—",
    },
    {
      key: "processing_status",
      label: "Processing",
      render: (snapshot) => (
        <StatusPill
          value={snapshot.processing_status}
          styles={PROCESSING_STATUS_STYLES}
        />
      ),
    },
    {
      key: "retrieved_at",
      label: "Fetched",
      className: "text-xs text-ink-soft",
      render: (snapshot) => formatDateTime(snapshot.retrieved_at),
    },
  ];

  return (
    <AdminListTable
      columns={columns}
      rows={list.items}
      rowKey={(snapshot) => snapshot.source_document_id}
      loading={list.loading}
      error={list.error}
      onRetry={list.reload}
      emptyTitle="No snapshots yet"
      emptyMessage="A successful fetch stores one raw snapshot per resource."
      page={list.page}
      pageSize={list.pageSize}
      total={list.total}
      totalPages={list.totalPages}
      onPage={list.setPage}
      onPageSize={list.setPageSize}
    />
  );
}

const TABS = [
  ["resources", "Resources"],
  ["runs", "Ingestion runs"],
  ["snapshots", "Snapshots"],
];

export default function AdminSourceDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [source, setSource] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [activeTab, setActiveTab] = useState("resources");
  const [version, setVersion] = useState(0);
  const [fetching, setFetching] = useState(false);
  const [discovering, setDiscovering] = useState(false);
  const [uploadingPdf, setUploadingPdf] = useState(false);
  const [pdfSchemeName, setPdfSchemeName] = useState("");
  const [pdfSourceUrl, setPdfSourceUrl] = useState("");
  const [pdfFile, setPdfFile] = useState(null);
  const [message, setMessage] = useState("");
  const [actionError, setActionError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const response = await api.get(`/admin/sources/${id}`);
      setSource(response.data);
    } catch (requestError) {
      setError(extractApiErrorMessage(requestError, "Could not load source."));
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  const triggerFetch = async () => {
    setFetching(true);
    setMessage("");
    setActionError("");
    try {
      const response = await api.post(`/admin/sources/${id}/fetch-jobs`);
      setMessage(`Fetch job ${shortId(response.data.job_id)} queued.`);
      navigate(`/admin/jobs/${response.data.job_id}`);
    } catch (requestError) {
      setActionError(extractApiErrorMessage(requestError, "Fetch request failed."));
    } finally {
      setFetching(false);
    }
  };

  const triggerDiscovery = async () => {
    setDiscovering(true);
    setMessage("");
    setActionError("");
    try {
      const response = await api.post(`/admin/sources/${id}/discover`);
      navigate(`/admin/jobs/${response.data.job_id}`);
    } catch (requestError) {
      setActionError(extractApiErrorMessage(requestError, "Discovery request failed."));
    } finally {
      setDiscovering(false);
    }
  };

  const uploadOfficialPdf = async () => {
    if (!pdfFile || !pdfSchemeName.trim()) return;
    setUploadingPdf(true);
    setMessage("");
    setActionError("");
    try {
      const form = new FormData();
      form.append("file", pdfFile);
      form.append("scheme_name", pdfSchemeName.trim());
      form.append("document_name", pdfFile.name.replace(/\.pdf$/i, ""));
      form.append("document_type", "RESOLUTION");
      if (pdfSourceUrl.trim()) form.append("document_url", pdfSourceUrl.trim());
      await api.post(`/admin/sources/${id}/upload-pdf`, form);
      navigate("/admin/discovery");
    } catch (requestError) {
      setActionError(extractApiErrorMessage(requestError, "Official PDF upload failed."));
    } finally {
      setUploadingPdf(false);
    }
  };

  if (loading) return <LoadingState label="Loading source…" />;
  if (error) {
    return <ErrorState title={error} message="" onRetry={load} />;
  }

  return (
    <div>
      <div className="mb-5 flex items-start justify-between gap-4 flex-wrap">
        <div>
          <Link to="/admin/sources" className="text-xs text-accent-ink hover:underline">
            ← All sources
          </Link>
          <h1 className="text-[30px] mt-1 mb-1">{source.source_name}</h1>
          <p className="text-xs text-ink-soft font-mono break-all">{source.source_id}</p>
        </div>
        <div className="flex gap-2 flex-wrap">
          <Button size="sm" onClick={triggerDiscovery} disabled={discovering || source.status !== "ACTIVE"}>
            {discovering ? "Queueing…" : "Discover schemes"}
          </Button>
          <Button
            size="sm"
            onClick={triggerFetch}
            disabled={fetching || source.status !== "ACTIVE"}
            title={
              source.status !== "ACTIVE"
                ? "Only ACTIVE sources can be fetched"
                : undefined
            }
          >
            {fetching ? "Queueing…" : "Fetch now"}
          </Button>
          <EditSourceForm
            source={source}
            onSaved={(updated) => {
              setSource((current) => ({ ...current, ...updated }));
              setMessage("Source updated.");
            }}
          />
        </div>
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

      <SummaryCard source={source} />

      <Card className="mb-5">
        <h2 className="text-base font-semibold mb-1">Upload an official GR / PDF</h2>
        <p className="text-xs text-ink-soft mb-3">The original file is stored as a snapshot and added to Discovery Review for this scheme. It is not published.</p>
        <div className="grid md:grid-cols-2 gap-x-5 items-end">
          <Input id="discovery-pdf-scheme" label="Scheme name" required value={pdfSchemeName} onChange={(event) => setPdfSchemeName(event.target.value)} />
          <Input id="discovery-pdf-file" label="Official PDF" type="file" accept="application/pdf,.pdf" onChange={(event) => setPdfFile(event.target.files?.[0] || null)} />
          <Input id="discovery-pdf-url" label="Official document URL (optional)" type="url" value={pdfSourceUrl} onChange={(event) => setPdfSourceUrl(event.target.value)} />
        </div>
        <Button size="sm" onClick={uploadOfficialPdf} disabled={uploadingPdf || !pdfSchemeName.trim() || !pdfFile || source.status !== "ACTIVE"}>{uploadingPdf ? "Uploading…" : "Upload and add to review"}</Button>
      </Card>

      <div className="flex gap-1 border-b border-line mb-4" role="tablist">
        {TABS.map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={activeTab === key}
            className={`px-4 py-2 text-sm border-b-2 -mb-px transition-colors ${
              activeTab === key
                ? "border-accent text-ink font-medium"
                : "border-transparent text-ink-soft hover:text-ink"
            }`}
            onClick={() => setActiveTab(key)}
          >
            {label}
          </button>
        ))}
      </div>

      {activeTab === "resources" && (
        <ResourcesTab
          key={`resources-${version}`}
          sourceId={id}
          onChanged={load}
        />
      )}
      {activeTab === "runs" && (
        <div key={`runs-${version}`}>
          <RunsTab sourceId={id} />
        </div>
      )}
      {activeTab === "snapshots" && (
        <div key={`snapshots-${version}`}>
          <SnapshotsTab sourceId={id} />
        </div>
      )}
    </div>
  );
}
