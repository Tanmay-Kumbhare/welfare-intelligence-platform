import { useLanguage } from "../../i18n/LanguageContext";
import { useState } from "react";
import Button from "../../components/ui/Button";
import Card from "../../components/ui/Card";
import Input from "../../components/ui/Input";
import Select from "../../components/ui/Select";
import { extractApiErrorMessage } from "../../utils/apiError";
import { api } from "../../services/api";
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
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState({
    source_name: "",
    source_type: "GOVERNMENT_WEBSITE",
    base_url: "",
    authority_name: "",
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
      await api.post("/admin/sources", draft);
      setOpen(false);
      setDraft({
        source_name: "",
        source_type: "GOVERNMENT_WEBSITE",
        base_url: "",
        authority_name: "",
      });
      onCreated();
    } catch (requestError) {
      // URL validation and duplicate-name conflicts surface verbatim.
      setError(extractApiErrorMessage(requestError, "Could not create source."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card>
      <h3 className="text-lg text-ink mb-3">Register a scheme source</h3>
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
          translate="no"
          value={draft.authority_name}
          onChange={(e) => setDraft({ ...draft, authority_name: e.target.value })}
        />
      </div>
      <div className="flex gap-2 mt-4">
        <Button onClick={create} disabled={saving || !draft.source_name || !draft.base_url}>
          {saving ? t("admin.creating", "Creating…") : t("admin.create_source_btn", "Create source")}
        </Button>
        <Button variant="secondary" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
      <p className="text-xs text-ink-soft mt-3">
        Sources hold registry metadata only. Fetching a source stores a raw
        snapshot with its HTTP evidence; it never edits published scheme rules.
      </p>
    </Card>
  );
}

export default function AdminSourcesPage() {
  const { t } = useLanguage();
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
      key: "last_outcomes",
      label: "Last success / failed",
      className: "text-xs text-ink-soft",
      render: (source) => (
        <span>
          <span className="text-ok-ink">{formatDate(source.last_success_at)}</span>
          {" / "}
          <span className="text-excl-ink">{formatDate(source.last_failed_at)}</span>
        </span>
      ),
    },
    {
      key: "created_at",
      label: "Registered",
      sortKey: "created_at",
      className: "text-xs text-ink-soft",
      render: (source) => formatDate(source.created_at),
    },
    {
      key: "updated_at",
      label: "Updated",
      sortKey: "updated_at",
      className: "text-xs text-ink-soft",
      render: (source) => formatDate(source.updated_at),
    },
    {
      key: "actions",
      label: "Actions",
      render: (source) => (
        <Button size="sm" variant="ghost" to={`/admin/sources/${source.source_id}`}>
          Open
        </Button>
      ),
    },
  ];

  return (
    <div>
      <div className="mb-6 flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[30px] mb-2">{t("admin.sources", "Sources")}</h1>
          <p className="max-w-[60ch]">
            Authoritative government sources for scheme information. Open a
            source to manage its resources, run ingestion and browse snapshots.
          </p>
        </div>
        <AddSourceForm onCreated={list.reload} />
      </div>

      <div className="grid md:grid-cols-4 gap-3 mb-6" aria-label="Scheme intake workflow">
        {[
          ["01", "Register authority", "Record the government department and official portal."],
          ["02", "Add scheme pages", "Choose official URLs or upload a government PDF/GR."],
          ["03", "Snapshot and extract", "Keep the source evidence, then create rule candidates."],
          ["04", "Review and publish", "Verify candidates and preview the version before publishing."],
        ].map(([number, title, detail]) => (
          <div key={number} className="rounded-xl border border-line bg-paper-raised p-4">
            <span className="text-xs font-semibold text-accent-ink">{number}</span>
            <h2 className="text-sm font-semibold mt-2 mb-1">{title}</h2>
            <p className="text-xs text-ink-soft">{detail}</p>
          </div>
        ))}
      </div>

      <div className="flex gap-3 items-end mb-5 flex-wrap">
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
        <p className="text-xs text-ink-soft pb-6" data-testid="sources-total">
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
