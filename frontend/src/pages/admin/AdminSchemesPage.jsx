import { useState } from "react";
import { Link } from "react-router-dom";
import Button from "../../components/ui/Button";
import Card from "../../components/ui/Card";
import Input from "../../components/ui/Input";
import Select from "../../components/ui/Select";
import Badge from "../../components/ui/Badge";
import AdminListTable from "../../components/admin/AdminListTable";
import useAdminList from "../../components/admin/useAdminList";
import ConfirmDialog from "../../components/admin/ConfirmDialog";
import useAdminDraft from "../../components/admin/useAdminDraft";
import { extractApiErrorMessage } from "../../utils/apiError";
import { adminService } from "../../services/api";
import {
  APPLICATION_WINDOW_TYPES,
  GROUP_OPERATORS,
  SCHEME_CATEGORIES,
  SCHEME_PERSONAS,
  SCHEME_SOURCE_TYPES,
  SCHEME_STATUSES,
} from "../../components/admin/rulesVocabulary";
import { useLanguage } from "../../i18n/LanguageContext";

const STATUS_BADGE_VARIANT = { ACTIVE: "ok", INACTIVE: "excl" };

/** ISO date (YYYY-MM-DD) or "" — client-side affordance only. */
function isValidIsoDate(value) {
  if (!value) return true;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  return !Number.isNaN(new Date(`${value}T00:00:00`).getTime());
}

export function CreateSchemeForm({ onCreated }) {
  const { t } = useLanguage();
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const { fields, setField, dirty, reset } = useAdminDraft({
    scheme_name: "",
    department_name: "",
    scheme_category: "EDUCATION",
    target_persona: "STUDENT",
    description: "",
    benefit_description: "",
    start_date: "",
    end_date: "",
    status: "ACTIVE",
    official_source_url: "",
    application_url: "",
    official_scheme_identifier: "",
    source_type: "MANUAL_SEED",
    source_name: "",
    application_window_type: "",
    source_url: "",
    group_combining_operator: "AND",
  });

  const fieldErrors = {};
  if (!fields.scheme_name.trim()) {
    fieldErrors.scheme_name = "Scheme name is required";
  } else if (fields.scheme_name.length > 255) {
    fieldErrors.scheme_name = "Must be at most 255 characters";
  }
  if (!isValidIsoDate(fields.start_date)) {
    fieldErrors.start_date = "Use YYYY-MM-DD";
  }
  if (!isValidIsoDate(fields.end_date)) {
    fieldErrors.end_date = "Use YYYY-MM-DD";
  }
  if (
    isValidIsoDate(fields.start_date) &&
    isValidIsoDate(fields.end_date) &&
    fields.start_date &&
    fields.end_date &&
    fields.end_date < fields.start_date
  ) {
    fieldErrors.end_date = "End date must not be before the start date";
  }

  const canSubmit =
    !saving &&
    fields.scheme_name.trim() &&
    Object.keys(fieldErrors).length === 0;

  if (!open) {
    return (
      <Button variant="secondary" onClick={() => setOpen(true)}>
        {t("admin.create_scheme", "+ Create scheme")}
      </Button>
    );
  }

  const create = async () => {
    setSaving(true);
    setError("");
    try {
      // Send only non-empty optional strings; empty date strings must not
      // become ISO-date validation errors on the server.
      const payload = {};
      for (const [key, value] of Object.entries(fields)) {
        if (value !== "") payload[key] = value;
      }
      const response = await adminService.createScheme(payload);
      setOpen(false);
      onCreated(response.data);
      // Fresh empty draft for the next creation (never leaks the old values).
      reset();
    } catch (requestError) {
      setError(extractApiErrorMessage(requestError, "Could not create scheme."));
    } finally {
      setSaving(false);
    }
  };

  const cancel = () => {
    if (dirty && !window.confirm("Discard unsaved scheme details?")) return;
    setOpen(false);
    reset();
    setError("");
  };

  return (
    <Card>
      <div className="flex items-start justify-between gap-3 mb-3">
        <h3 className="text-lg text-ink">{t("admin.create_a_scheme", "Create a scheme")}</h3>
        <Button variant="ghost" size="sm" onClick={cancel}>
          {t("common.close", "Close")}
        </Button>
      </div>
      <p className="text-xs text-ink-soft mb-4 max-w-[70ch]">
        {t("admin.create_scheme_note", "Creates curated scheme metadata only — no eligibility rules and no required documents yet. An active scheme with zero rules is evaluated as not eligible for citizens until rules are added in the scheme's detail view. Nothing here claims the scheme was verified against official sources — that is a separate deliberate action.")}
      </p>
      {error && <p className="text-sm text-excl-ink mb-3">{error}</p>}
      <div className="grid md:grid-cols-2 gap-x-5">
        <Input
          id="new-scheme-name"
          label={t("admin.scheme_name", "Scheme name")}
          required
          translate="no"
          value={fields.scheme_name}
          error={fieldErrors.scheme_name}
          onChange={(e) => setField("scheme_name", e.target.value)}
        />
        <Input
          id="new-scheme-department"
          label={t("admin.department", "Department")}
          translate="no"
          value={fields.department_name}
          onChange={(e) => setField("department_name", e.target.value)}
        />
        <Select
          id="new-scheme-category"
          label={t("schemes.category_label", "Category")}
          value={fields.scheme_category}
          onChange={(e) => setField("scheme_category", e.target.value)}
        >
          {SCHEME_CATEGORIES.map((category) => (
            <option key={category} value={category}>{category}</option>
          ))}
        </Select>
        <Select
          id="new-scheme-persona"
          label={t("admin.target_persona", "Target persona")}
          value={fields.target_persona}
          onChange={(e) => setField("target_persona", e.target.value)}
        >
          {SCHEME_PERSONAS.map((persona) => (
            <option key={persona} value={persona}>{persona}</option>
          ))}
        </Select>
        <div className="md:col-span-2">
          <Input
            id="new-scheme-description"
            label={t("admin.description", "Description")}
            translate="no"
            value={fields.description}
            onChange={(e) => setField("description", e.target.value)}
          />
        </div>
        <div className="md:col-span-2">
          <Input
            id="new-scheme-benefit"
            label={t("admin.benefit_desc", "Benefit description")}
            translate="no"
            value={fields.benefit_description}
            onChange={(e) => setField("benefit_description", e.target.value)}
          />
        </div>
        <Input
          id="new-scheme-start"
          label="Start date"
          type="date"
          hint="ISO date — leave empty when unknown"
          value={fields.start_date}
          error={fieldErrors.start_date}
          onChange={(e) => setField("start_date", e.target.value)}
        />
        <Input
          id="new-scheme-end"
          label="End date"
          type="date"
          value={fields.end_date}
          error={fieldErrors.end_date}
          onChange={(e) => setField("end_date", e.target.value)}
        />
        <Select
          id="new-scheme-status"
          label="Status"
          value={fields.status}
          onChange={(e) => setField("status", e.target.value)}
        >
          {SCHEME_STATUSES.map((status) => (
            <option key={status} value={status}>{status}</option>
          ))}
        </Select>
        <Select
          id="new-scheme-window"
          label="Application window type"
          hint="Leave empty when unknown"
          value={fields.application_window_type}
          onChange={(e) => setField("application_window_type", e.target.value)}
        >
          <option value="">— not specified —</option>
          {APPLICATION_WINDOW_TYPES.map((windowType) => (
            <option key={windowType} value={windowType}>{windowType}</option>
          ))}
        </Select>
        <Input
          id="new-scheme-official-url"
          label="Official source URL"
          type="url"
          hint="https://…"
          value={fields.official_source_url}
          onChange={(e) => setField("official_source_url", e.target.value)}
        />
        <Input
          id="new-scheme-apply-url"
          label="Application URL"
          type="url"
          hint="https://…"
          value={fields.application_url}
          onChange={(e) => setField("application_url", e.target.value)}
        />
        <Select
          id="new-scheme-source-type"
          label="Source type (provenance)"
          hint="MANUAL_SEED is the honest default for hand-curated records"
          value={fields.source_type}
          onChange={(e) => setField("source_type", e.target.value)}
        >
          {SCHEME_SOURCE_TYPES.map((sourceType) => (
            <option key={sourceType} value={sourceType}>{sourceType}</option>
          ))}
        </Select>
        <Input
          id="new-scheme-source-name"
          label="Source name"
          value={fields.source_name}
          onChange={(e) => setField("source_name", e.target.value)}
        />
        <Input
          id="new-scheme-source-url"
          label="Source URL"
          type="url"
          value={fields.source_url}
          onChange={(e) => setField("source_url", e.target.value)}
        />
        <Input
          id="new-scheme-identifier"
          label="Official scheme identifier"
          hint="As named by the authority, when known"
          value={fields.official_scheme_identifier}
          onChange={(e) => setField("official_scheme_identifier", e.target.value)}
        />
        <Select
          id="new-scheme-combining"
          label="Group combining operator"
          hint="How the scheme's eligibility groups combine (eligible if AND: all groups pass / OR: any group passes)"
          value={fields.group_combining_operator}
          onChange={(e) => setField("group_combining_operator", e.target.value)}
        >
          {GROUP_OPERATORS.map((operator) => (
            <option key={operator} value={operator}>{operator}</option>
          ))}
        </Select>
      </div>
      <div className="flex gap-2 mt-4">
        <Button onClick={create} disabled={!canSubmit}>
          {saving ? t("admin.creating", "Creating…") : t("admin.create_scheme_btn", "Create scheme")}
        </Button>
        <Button variant="secondary" onClick={cancel}>
          {t("common.cancel", "Cancel")}
        </Button>
      </div>
    </Card>
  );
}

export default function AdminSchemesPage() {
  const { t } = useLanguage();
  const list = useAdminList("/admin/schemes", {
    initialSortBy: "name",
    initialSortOrder: "asc",
    initialFilters: { status: "ALL", category: "ALL", verified: "ALL" },
  });
  const [bannerError, setBannerError] = useState("");
  const [actionNotice, setActionNotice] = useState("");
  // { scheme, action } while the archive/restore confirmation is open.
  const [pendingToggle, setPendingToggle] = useState(null);
  const [busy, setBusy] = useState(false);
  const [rowError, setRowError] = useState("");

  const clearFilters = () => {
    list.resetFilters();
    list.setFilter("status", "ALL");
  };

  const runToggle = async () => {
    if (!pendingToggle) return;
    const { scheme, action } = pendingToggle;
    setBusy(true);
    setRowError("");
    setBannerError("");
    try {
      if (action === "archive") {
        await adminService.archiveScheme(scheme.scheme_id);
        setActionNotice(`“${scheme.scheme_name}” archived — hidden from citizens.`);
      } else {
        await adminService.restoreScheme(scheme.scheme_id);
        setActionNotice(`“${scheme.scheme_name}” restored — visible to citizens again.`);
      }
      setPendingToggle(null);
      list.reload();
    } catch (requestError) {
      const message = extractApiErrorMessage(requestError, "Action failed.");
      setRowError(message);
      setBannerError(message);
    } finally {
      setBusy(false);
    }
  };

  const columns = [
    {
      key: "scheme_name",
      label: "Scheme",
      sortKey: "name",
      render: (scheme) => (
        <Link
          to={`/admin/schemes/${scheme.scheme_id}`}
          className="text-accent-ink hover:underline"
        >
          {scheme.scheme_name}
        </Link>
      ),
    },
    {
      key: "department_name",
      label: "Department",
      className: "text-xs text-ink-soft",
      render: (scheme) => scheme.department_name || "—",
    },
    {
      key: "scheme_category",
      label: "Category",
      className: "text-xs text-ink-soft",
      render: (scheme) =>
        scheme.scheme_category ? <Badge pill>{scheme.scheme_category}</Badge> : "—",
    },
    {
      key: "status",
      label: "Status",
      sortKey: "status",
      render: (scheme) => (
        <Badge variant={STATUS_BADGE_VARIANT[scheme.status] || "neutral"}>
          {scheme.status}
        </Badge>
      ),
    },
    {
      key: "last_verified_at",
      label: "Verified",
      sortKey: "verified",
      className: "text-xs",
      render: (scheme) =>
        scheme.last_verified_at ? (
          <span className="text-ok-ink">
            {new Date(scheme.last_verified_at).toLocaleDateString()}
          </span>
        ) : (
          <span className="text-accent-ink">unverified</span>
        ),
    },
    {
      key: "rule_count",
      label: "Rules",
      className: "text-xs text-ink-soft",
      render: (scheme) => scheme.rule_count ?? 0,
    },
    {
      key: "document_count",
      label: "Docs",
      className: "text-xs text-ink-soft",
      render: (scheme) => scheme.document_count ?? 0,
    },
    {
      key: "last_updated_at",
      label: "Updated",
      sortKey: "updated",
      className: "text-xs text-ink-soft",
      render: (scheme) =>
        scheme.last_updated_at
          ? new Date(scheme.last_updated_at).toLocaleDateString()
          : "—",
    },
    {
      key: "actions",
      label: "Actions",
      render: (scheme) => {
        const active = scheme.status === "ACTIVE";
        return (
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="ghost"
              to={`/admin/schemes/${scheme.scheme_id}`}
            >
              Open
            </Button>
            <Button
              size="sm"
              variant={active ? "secondary" : "primary"}
              onClick={() =>
                setPendingToggle({ scheme, action: active ? "archive" : "restore" })
              }
            >
              {active ? "Archive" : "Restore"}
            </Button>
          </div>
        );
      },
    },
  ];

  return (
    <div>
      <div className="mb-6 flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[30px] mb-2">{t("admin.schemes", "Schemes")}</h1>
          <p className="max-w-[60ch]">
            {t("admin.schemes_desc", "Full catalogue — active and archived. Metadata editing, rules, required documents, sources and verification live in each scheme's detail view.")}
          </p>
        </div>
        <CreateSchemeForm
          onCreated={(created) => {
            setActionNotice(
              t("admin.scheme_created_notice", "Scheme “{name}” created — open it to add rules and required documents.", { name: created.scheme_name })
            );
            list.reload();
          }}
        />
      </div>

      {actionNotice && (
        <div className="mb-4 border border-ok-tint bg-ok-tint/40 text-ok-ink text-sm rounded-sm p-3 flex justify-between gap-3">
          <span>{actionNotice}</span>
          <button
            type="button"
            className="text-xs underline"
            onClick={() => setActionNotice("")}
          >
            {t("admin.dismiss", "Dismiss")}
          </button>
        </div>
      )}
      {bannerError && (
        <p role="alert" className="text-sm text-excl-ink mb-4">
          {bannerError}
        </p>
      )}

      <div className="flex gap-3 items-end mb-5 flex-wrap">
        <div className="w-full md:w-72">
          <Input
            id="scheme-search"
            label="Search"
            placeholder="Name, department, category…"
            value={list.search}
            onChange={(event) => list.setSearch(event.target.value)}
          />
        </div>
        <Select
          id="scheme-status-filter"
          label="Status"
          className="w-40"
          value={list.filters.status || "ALL"}
          onChange={(event) => list.setFilter("status", event.target.value)}
        >
          <option value="ALL">ALL</option>
          {SCHEME_STATUSES.map((status) => (
            <option key={status} value={status}>
              {status}
            </option>
          ))}
        </Select>
        <Select
          id="scheme-category-filter"
          label="Category"
          className="w-48"
          value={list.filters.category || "ALL"}
          onChange={(event) => list.setFilter("category", event.target.value)}
        >
          <option value="ALL">ALL</option>
          {SCHEME_CATEGORIES.map((category) => (
            <option key={category} value={category}>
              {category}
            </option>
          ))}
        </Select>
        <Select
          id="scheme-verified-filter"
          label="Verification"
          className="w-44"
          value={list.filters.verified || "ALL"}
          onChange={(event) => list.setFilter("verified", event.target.value)}
        >
          <option value="ALL">ALL</option>
          <option value="true">Verified</option>
          <option value="false">Unverified</option>
        </Select>
        {list.hasFilters && (
          <div className="pb-6">
            <Button variant="ghost" size="sm" onClick={clearFilters}>
              Clear filters
            </Button>
          </div>
        )}
        <p className="text-xs text-ink-soft pb-6" data-testid="schemes-total">
          {list.loading
            ? "Loading…"
            : `${list.total} scheme${list.total === 1 ? "" : "s"}`}
        </p>
      </div>

      {rowError && <p className="text-sm text-excl-ink mb-4">{rowError}</p>}

      <AdminListTable
        columns={columns}
        rows={list.items}
        rowKey={(scheme) => scheme.scheme_id}
        loading={list.loading}
        error={list.error}
        onRetry={list.reload}
        emptyTitle={list.hasFilters ? "No schemes match" : "No schemes yet"}
        emptyMessage={
          list.hasFilters
            ? "Try changing the search term or filters."
            : "Create the first scheme above."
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

      {pendingToggle && (
        <ConfirmDialog
          danger={pendingToggle.action === "archive"}
          title={
            pendingToggle.action === "archive"
              ? "Archive this scheme?"
              : "Restore this scheme?"
          }
          confirmLabel={pendingToggle.action === "archive" ? "Archive" : "Restore"}
          busy={busy}
          onConfirm={runToggle}
          onCancel={() => setPendingToggle(null)}
          body={
            <>
              <p>
                {pendingToggle.action === "archive" ? (
                  <>
                    <strong>{pendingToggle.scheme.scheme_name}</strong> becomes
                    INACTIVE and disappears from all citizen-facing listings.
                  </>
                ) : (
                  <>
                    <strong>{pendingToggle.scheme.scheme_name}</strong> becomes
                    ACTIVE and is visible to citizens again.
                  </>
                )}
              </p>
              <p>
                Reversible. Assessments, source documents and provenance are
                never touched by archive/restore.
              </p>
            </>
          }
        />
      )}
    </div>
  );
}
