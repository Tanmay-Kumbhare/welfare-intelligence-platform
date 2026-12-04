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
import ConfirmDialog from "../../components/admin/ConfirmDialog";
import useAdminList from "../../components/admin/useAdminList";
import {
  PROCESSING_STATUS_STYLES,
  RESOURCE_STATUSES,
  RESOURCE_TYPES,
  StatusPill,
  formatDateTime,
  shortId,
} from "../../components/admin/ingestionVocabulary";

function EditResourceForm({ resource, onSaved }) {
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [draft, setDraft] = useState({
    resource_name: resource.resource_name,
    resource_url: resource.resource_url,
    resource_type: resource.resource_type,
    language: resource.language || "",
    status: resource.status || "ACTIVE",
    notes: resource.notes || "",
  });

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const response = await api.patch(`/admin/resources/${resource.resource_id}`, draft);
      setEditing(false);
      onSaved(response.data);
    } catch (requestError) {
      // Validation + duplicate-URL conflicts stay verbatim and the draft is
      // preserved so the admin can correct the field.
      setError(extractApiErrorMessage(requestError, "Save failed."));
    } finally {
      setSaving(false);
    }
  };

  if (!editing) {
    return (
      <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
        Edit resource
      </Button>
    );
  }

  return (
    <div className="w-full border border-line rounded-sm p-4 mt-4 bg-paper-raised">
      <h3 className="text-base text-ink mb-3">Edit resource</h3>
      {error && (
        <p role="alert" className="text-sm text-excl-ink mb-3">
          {error}
        </p>
      )}
      <div className="grid md:grid-cols-2 gap-x-5">
        <Input
          id="edit-resource-name"
          label="Resource name"
          value={draft.resource_name}
          onChange={(e) => setDraft({ ...draft, resource_name: e.target.value })}
        />
        <Select
          id="edit-resource-type"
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
          id="edit-resource-url"
          label="Resource URL (https://…)"
          type="url"
          value={draft.resource_url}
          onChange={(e) => setDraft({ ...draft, resource_url: e.target.value })}
        />
        <Input
          id="edit-resource-language"
          label="Language"
          value={draft.language}
          onChange={(e) => setDraft({ ...draft, language: e.target.value })}
        />
        <Select
          id="edit-resource-status"
          label="Status"
          value={draft.status}
          onChange={(e) => setDraft({ ...draft, status: e.target.value })}
        >
          {RESOURCE_STATUSES.map((status) => (
            <option key={status} value={status}>
              {status}
            </option>
          ))}
        </Select>
        <Input
          id="edit-resource-notes"
          label="Notes"
          value={draft.notes}
          onChange={(e) => setDraft({ ...draft, notes: e.target.value })}
        />
      </div>
      <div className="flex gap-2">
        <Button
          size="sm"
          onClick={save}
          disabled={saving || !draft.resource_name || !draft.resource_url}
        >
          {saving ? "Saving…" : "Save changes"}
        </Button>
        <Button size="sm" variant="secondary" onClick={() => setEditing(false)}>
          Cancel
        </Button>
      </div>
      <p className="text-xs text-ink-soft mt-3">
        Setting status to INACTIVE pauses fetching. Retiring is a separate,
        audited action.
      </p>
    </div>
  );
}

export default function AdminResourceDetailPage() {
  const { id } = useParams();
  const [resource, setResource] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [actionError, setActionError] = useState("");
  const [pendingRetire, setPendingRetire] = useState(false);
  const [retiring, setRetiring] = useState(false);
  const [version, setVersion] = useState(0);

  const snapshots = useAdminList(`/admin/resources/${id}/snapshots`, {
    initialPageSize: 25,
  });

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const response = await api.get(`/admin/resources/${id}`);
      setResource(response.data);
    } catch (requestError) {
      setError(extractApiErrorMessage(requestError, "Could not load resource."));
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  const confirmRetire = async () => {
    setRetiring(true);
    setActionError("");
    setMessage("");
    try {
      const response = await api.post(`/admin/resources/${id}/retire`);
      setResource((current) => ({ ...current, ...response.data }));
      setMessage("Resource retired. Ingestion will no longer fetch it.");
      setPendingRetire(false);
      setVersion((value) => value + 1);
    } catch (requestError) {
      setActionError(extractApiErrorMessage(requestError, "Retire failed."));
    } finally {
      setRetiring(false);
    }
  };

  const snapshotColumns = [
    {
      key: "snapshot",
      label: "Snapshot",
      render: (snapshot) => (
        <div className="min-w-0">
          <Link
            to={`/admin/snapshots/${snapshot.source_document_id}`}
            className="text-accent-ink hover:underline"
          >
            {snapshot.document_name}
          </Link>
          <p className="text-xs text-ink-soft">v{snapshot.version}</p>
        </div>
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

  if (loading) return <LoadingState label="Loading resource…" />;
  if (error) return <ErrorState title={error} message="" onRetry={load} />;

  return (
    <div>
      <div className="mb-5 flex items-start justify-between gap-4 flex-wrap">
        <div>
          <Link to="/admin/resources" className="text-xs text-accent-ink hover:underline">
            ← All resources
          </Link>
          <h1 className="text-[30px] mt-1 mb-1">{resource.resource_name}</h1>
          <p className="text-xs text-ink-soft font-mono break-all">
            {resource.resource_id}
          </p>
        </div>
        <div className="flex gap-2 flex-wrap">
          <EditResourceForm
            resource={resource}
            onSaved={(updated) => {
              setResource((current) => ({ ...current, ...updated }));
              setMessage("Resource updated.");
            }}
          />
          {resource.status !== "RETIRED" && (
            <Button size="sm" variant="danger" onClick={() => setPendingRetire(true)}>
              Retire resource
            </Button>
          )}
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

      <Card className="mb-5">
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-xs">
          <div>
            <p className="text-ink-soft">Status</p>
            <p className="mt-0.5">
              <StatusPill value={resource.status} />
            </p>
          </div>
          <div>
            <p className="text-ink-soft">Type</p>
            <p className="text-ink mt-0.5">{resource.resource_type}</p>
          </div>
          <div>
            <p className="text-ink-soft">Source</p>
            <p className="mt-0.5">
              <Link
                to={`/admin/sources/${resource.source_id}`}
                className="text-accent-ink hover:underline"
              >
                {resource.source_name || shortId(resource.source_id)}
              </Link>
            </p>
          </div>
          <div>
            <p className="text-ink-soft">Fetch method</p>
            <p className="text-ink mt-0.5 font-mono">{resource.fetch_method || "—"}</p>
          </div>
          <div>
            <p className="text-ink-soft">Snapshots</p>
            <p className="text-ink mt-0.5">{resource.snapshot_count ?? 0}</p>
          </div>
          <div>
            <p className="text-ink-soft">Runs</p>
            <p className="text-ink mt-0.5">{resource.run_count ?? 0}</p>
          </div>
          <div>
            <p className="text-ink-soft">Last fetched</p>
            <p className="text-ink mt-0.5">{formatDateTime(resource.last_checked_at)}</p>
          </div>
          <div>
            <p className="text-ink-soft">Registered</p>
            <p className="text-ink mt-0.5">{formatDateTime(resource.created_at)}</p>
          </div>
        </div>
        <p className="text-xs text-ink-soft mt-4 font-mono break-all">
          {resource.resource_url}
        </p>
        {resource.notes && (
          <p className="text-sm text-ink-soft mt-2 whitespace-pre-wrap">{resource.notes}</p>
        )}
      </Card>

      <h2 className="text-xl mb-3">Snapshots</h2>
      <AdminListTable
        key={`snapshots-${version}`}
        columns={snapshotColumns}
        rows={snapshots.items}
        rowKey={(snapshot) => snapshot.source_document_id}
        loading={snapshots.loading}
        error={snapshots.error}
        onRetry={snapshots.reload}
        emptyTitle="No snapshots for this resource"
        emptyMessage="Run ingestion on the parent source to capture the first snapshot."
        page={snapshots.page}
        pageSize={snapshots.pageSize}
        total={snapshots.total}
        totalPages={snapshots.totalPages}
        onPage={snapshots.setPage}
        onPageSize={snapshots.setPageSize}
      />

      {pendingRetire && (
        <ConfirmDialog
          title={`Retire ${resource.resource_name}?`}
          body={
            <>
              <p>
                The resource becomes <strong>RETIRED</strong> and is skipped by
                future ingestion runs.
              </p>
              <p>
                Existing snapshots and run history are preserved. Set the status
                back to ACTIVE to resume fetching.
              </p>
            </>
          }
          confirmLabel="Retire resource"
          danger
          busy={retiring}
          onConfirm={confirmRetire}
          onCancel={() => setPendingRetire(false)}
        />
      )}
    </div>
  );
}
