import { useLanguage } from "../../i18n/LanguageContext";
import { useNavigate } from "react-router-dom";
import { useState } from "react";
import Button from "../../components/ui/Button";
import Card from "../../components/ui/Card";
import Input from "../../components/ui/Input";
import Select from "../../components/ui/Select";
import { extractApiErrorMessage } from "../../utils/apiError";
import { adminService, api } from "../../services/api";
import AdminPageHeader from "../../components/admin/AdminPageHeader";
import AdminListTable from "../../components/admin/AdminListTable";
import useAdminList from "../../components/admin/useAdminList";
import {
  RUN_STATUS_STYLES,
  SOURCE_STATUSES,
  SOURCE_TYPES,
  StatusPill,
  formatDate,
} from "../../components/admin/ingestionVocabulary";

const STATUS_FILTERS = ["ALL", ...SOURCE_STATUSES];

function AddSourceForm({ onCreated }) {
  const { t } = useLanguage();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState({
    source_name: "",
    source_type: "GOVERNMENT_WEBSITE",
    base_url: "",
    authority_name: "",
    source_kind: "PORTAL",
    seed_scheme_name: "",
    allowed_domains_text: "",
    monitor_interval_hours: 168,
    crawl_max_depth: 3,
    crawl_page_limit: 250,
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  if (!open) {
    return (
      <Button variant="secondary" onClick={() => setOpen(true)}>
        {t("admin.register_source", "+ Register source")}
      </Button>
    );
  }

  const create = async () => {
    setSaving(true);
    setError("");
    try {
      const { allowed_domains_text, ...sourceDraft } = draft;
      const response = await api.post("/admin/sources", {
        ...sourceDraft,
        allowed_domains: allowed_domains_text.split(/[\s,]+/).filter(Boolean),
      });
      setOpen(false);
      setDraft({
        source_name: "",
        source_type: "GOVERNMENT_WEBSITE",
        base_url: "",
        authority_name: "",
        source_kind: "PORTAL",
        seed_scheme_name: "",
        allowed_domains_text: "",
        monitor_interval_hours: 168,
        crawl_max_depth: 3,
        crawl_page_limit: 250,
      });
      onCreated();
      if (response.data?.initial_discovery_job_id) {
        navigate(`/admin/jobs/${response.data.initial_discovery_job_id}`);
      }
    } catch (requestError) {
      // URL validation and duplicate-name conflicts surface verbatim.
      setError(extractApiErrorMessage(requestError, "Could not create source."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-6">
    <button type="button" aria-label="Close source registration" className="absolute inset-0 bg-slate-950/45" onClick={() => setOpen(false)} />
    <Card as="section" role="dialog" aria-modal="true" aria-labelledby="source-dialog-title" className="relative z-10 max-h-[92vh] w-full max-w-3xl overflow-y-auto">
      <div className="mb-4 flex items-start justify-between gap-4"><div><p className="text-[10px] font-semibold uppercase tracking-widest text-slate-500">Source registry</p><h2 id="source-dialog-title" className="mt-1 text-lg font-semibold text-[#102947]">Register government source</h2></div><button type="button" aria-label="Close source registration" onClick={() => setOpen(false)} className="rounded p-2 text-slate-500 hover:bg-slate-100">×</button></div>
      {error && (
        <p role="alert" className="text-sm text-excl-ink mb-3">
          {error}
        </p>
      )}
      <div className="grid md:grid-cols-2 gap-x-5">
        <Input
          id="new-source-name"
          label={t("admin.source_name", "Source name")}
          translate="no"
          value={draft.source_name}
          onChange={(e) => setDraft({ ...draft, source_name: e.target.value })}
        />
        <Select
          id="new-source-type"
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
          id="new-source-url"
          label="Base URL (https://…)"
          type="url"
          value={draft.base_url}
          onChange={(e) => setDraft({ ...draft, base_url: e.target.value })}
        />
        <Input
          id="new-source-authority"
          label={t("admin.authority_name", "Authority name")}
          required
          translate="no"
          value={draft.authority_name}
          onChange={(e) => setDraft({ ...draft, authority_name: e.target.value })}
        />
        <Select id="new-source-kind" label="Discovery type" value={draft.source_kind}
          onChange={(e) => setDraft({ ...draft, source_kind: e.target.value })}>
          <option value="PORTAL">Government portal</option>
          <option value="SCHEME_PAGE">Scheme page</option>
          <option value="GR_PDF">Government resolution / PDF</option>
          <option value="NOTIFICATION">Notification</option>
        </Select>
        <Input id="new-source-scheme" label="Scheme name (optional)" value={draft.seed_scheme_name}
          onChange={(e) => setDraft({ ...draft, seed_scheme_name: e.target.value })} />
        <Input id="new-source-domains" label="Additional allowed domains (optional)"
          placeholder="example.gov.in, department.gov.in" value={draft.allowed_domains_text}
          onChange={(e) => setDraft({ ...draft, allowed_domains_text: e.target.value })} />
        <Input id="new-source-monitor" label="Monitoring interval (hours)" type="number" min="1" max="720"
          value={draft.monitor_interval_hours} onChange={(e) => setDraft({ ...draft, monitor_interval_hours: Number(e.target.value) })} />
        <Input id="new-source-depth" label="Crawl depth (0–5)" type="number" min="0" max="5"
          value={draft.crawl_max_depth} onChange={(e) => setDraft({ ...draft, crawl_max_depth: Number(e.target.value) })} />
        <Input id="new-source-limit" label="Page limit (1–300)" type="number" min="1" max="300"
          value={draft.crawl_page_limit} onChange={(e) => setDraft({ ...draft, crawl_page_limit: Number(e.target.value) })} />
      </div>
      <div className="flex gap-2 mt-4">
        <Button onClick={create} disabled={saving || !draft.source_name.trim() || !draft.base_url.trim() || !draft.authority_name.trim()}>
          {saving ? t("admin.creating", "Creating…") : t("admin.create_source_btn", "Create source")}
        </Button>
        <Button variant="secondary" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
      <p className="text-xs text-ink-soft mt-3">
        For a portal, leave Scheme name blank. Saving an active source queues a
        background discovery job; portal pages and linked official documents
        are snapshotted for review. Discovery never edits published scheme rules.
      </p>
    </Card>
    </div>
  );
}

export default function AdminSourcesPage() {
  const { t } = useLanguage();
  const navigate = useNavigate();
  const list = useAdminList("/admin/sources", {
    initialSortBy: "created_at",
    initialSortOrder: "desc",
    initialFilters: { status: "ALL" },
  });

  const columns = [
    {
      key: "source_name",
      label: "Source",
      sortKey: "name",
      render: (source) => (
        <div className="min-w-0">
          <p className="text-ink truncate">{source.source_name}</p>
          <p className="text-xs text-ink-soft font-mono break-all">
            {source.base_url || "—"}
          </p>
        </div>
      ),
    },
    {
      key: "authority_name",
      label: "Department / authority",
      className: "max-w-[190px] text-sm",
      render: (source) => <span className="line-clamp-2">{source.authority_name || "Not provided"}</span>,
    },
    {
      key: "source_type",
      label: "Type",
      className: "text-xs text-ink-soft",
      render: (source) => source.source_type,
    },
    {
      key: "status",
      label: "Status",
      sortKey: "status",
      render: (source) => <StatusPill value={source.status} />,
    },
    {
      key: "resource_count",
      label: "Resources",
      className: "text-xs text-ink-soft",
      render: (source) => source.resource_count ?? 0,
    },
    {
      key: "document_count",
      label: "Snapshots",
      className: "text-xs text-ink-soft",
      render: (source) => source.document_count ?? 0,
    },
    {
      key: "last_run",
      label: "Last fetch",
      className: "text-xs text-ink-soft",
      render: (source) =>
        source.last_run_status ? (
          <span className="inline-flex items-center gap-1.5">
            <StatusPill value={source.last_run_status} styles={RUN_STATUS_STYLES} />
            <span>{formatDate(source.last_run_at)}</span>
          </span>
        ) : (
          "never"
        ),
    },
    {
      key: "actions",
      label: "Actions",
      render: (source) => (
        <div className="flex flex-wrap gap-1"><Button size="sm" variant="ghost" to={`/admin/sources/${source.source_id}`}>Open</Button><Button size="sm" variant="secondary" disabled={source.status !== "ACTIVE"} onClick={async () => { try { const response = await adminService.monitorSource(source.source_id); navigate(`/admin/jobs/${response.data.job_id}`); } catch (error) { window.alert(error.response?.data?.detail || "Could not queue source monitoring."); } }}>Check now</Button></div>
      ),
    },
  ];

  return (
    <div>
      <AdminPageHeader title={t("admin.sources", "Government sources")} description="Manage official portals and documents used to discover and review welfare schemes." actions={<AddSourceForm onCreated={list.reload} />} />

      <div className="mb-5 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-slate-200 bg-white px-3 py-2.5 text-xs text-slate-600" aria-label="Scheme intake workflow">
        <span className="font-semibold text-[#102947]">Workflow</span><span className="text-slate-400">·</span><span>1 Register source</span><span aria-hidden="true">→</span><Button to="/admin/discovery" variant="ghost" size="sm">2 Discover documents</Button><span aria-hidden="true">→</span><Button to="/admin/intelligence" variant="ghost" size="sm">3 Extract and review</Button>
      </div>

      <div className="mb-4 flex flex-wrap items-end gap-3 rounded-lg border border-slate-200 bg-white p-3">
        <div className="w-full md:w-72">
          <Input
            id="source-search"
            label="Search"
            placeholder="Source name or base URL…"
            value={list.search}
            onChange={(event) => list.setSearch(event.target.value)}
          />
        </div>
        <Select
          id="source-status-filter"
          label="Status"
          className="w-full sm:w-40"
          value={list.filters.status || "ALL"}
          onChange={(event) => list.setFilter("status", event.target.value)}
        >
          {STATUS_FILTERS.map((status) => (
            <option key={status} value={status}>
              {status}
            </option>
          ))}
        </Select>
        {list.hasFilters && <Button variant="ghost" size="sm" onClick={list.resetFilters}>Clear filters</Button>}
        <p className="ml-auto pb-2 text-xs text-slate-500" data-testid="sources-total">
          {list.loading
            ? "Loading…"
            : `${list.total} source${list.total === 1 ? "" : "s"}`}
        </p>
      </div>

      <AdminListTable
        columns={columns}
        rows={list.items}
        rowKey={(source) => source.source_id}
        loading={list.loading}
        error={list.error}
        onRetry={list.reload}
        emptyTitle={list.hasFilters ? "No sources match" : "No sources registered yet"}
        emptyMessage={
          list.hasFilters
            ? "Try changing the search term or status filter."
            : "Register one to start ingesting."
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
