import { useLanguage } from "../../i18n/LanguageContext";
import { useCallback, useEffect, useState } from "react";
import Button from "../../components/ui/Button";
import Input from "../../components/ui/Input";
import Select from "../../components/ui/Select";
import { extractApiErrorMessage } from "../../utils/apiError";
import { api } from "../../services/api";
import { getUser } from "../../services/auth";
import ConfirmDialog from "../../components/admin/ConfirmDialog";
import AdminListTable from "../../components/admin/AdminListTable";
import useAdminList from "../../components/admin/useAdminList";

// Mirrors backend KNOWN_ROLES (api/v1/admin.py). Read-only dropdown source.
const ROLE_FILTERS = ["ALL", "ADMIN", "CITIZEN"];

export default function AdminUsersPage() {
  const { t } = useLanguage();
  const list = useAdminList("/admin/users", {
    initialSortBy: "created_at",
    initialSortOrder: "desc",
    initialFilters: { role: "ALL" },
  });
  const [message, setMessage] = useState("");
  const [actionError, setActionError] = useState("");
  const [busyId, setBusyId] = useState(null);
  // { user, hasAdmin } while the confirmation dialog is open.
  const [pendingRoleChange, setPendingRoleChange] = useState(null);
  const [showAccessRequests, setShowAccessRequests] = useState(false);
  const [accessRequests, setAccessRequests] = useState([]);
  const [requestsLoading, setRequestsLoading] = useState(false);
  const [requestError, setRequestError] = useState("");
  const [pendingRequestDecision, setPendingRequestDecision] = useState(null);
  const currentUser = getUser();

  const loadAccessRequests = useCallback(async () => {
    setRequestsLoading(true);
    setRequestError("");
    try {
      const response = await api.get("/admin/users/admin-access-requests");
      setAccessRequests(Array.isArray(response.data) ? response.data : []);
    } catch (err) {
      setRequestError(extractApiErrorMessage(err, "Could not load administrator access requests."));
    } finally {
      setRequestsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (message) setActionError("");
  }, [message]);

  // Opening the dialog is all the button does; the API call only happens after
  // explicit confirmation. The backend independently enforces self-demotion
  // and last-admin protection — this is UX, not the security boundary.
  const requestRoleChange = (user) => {
    setMessage("");
    setActionError("");
    setPendingRoleChange({
      user,
      hasAdmin: (user.roles || []).includes("ADMIN"),
    });
  };

  const confirmRoleChange = async () => {
    if (!pendingRoleChange) return;
    const { user, hasAdmin } = pendingRoleChange;
    setBusyId(user.user_id);
    setMessage("");
    setActionError("");
    try {
      const nextRoles = hasAdmin
        ? (user.citizen_id ? ["CITIZEN"] : [])
        : ["ADMIN"];
      await api.patch(`/admin/users/${user.user_id}/roles`, { roles: nextRoles });
      setMessage(
        hasAdmin
          ? t("admin.role_removed_msg", "ADMIN role removed from {email}.", { email: user.email })
          : t("admin.role_granted_msg", "ADMIN role granted to {email}.", { email: user.email })
      );
      setPendingRoleChange(null);
      list.reload();
    } catch (requestError) {
      // Surface the backend's message verbatim (e.g. last-admin / self-demotion
      // denials) and keep the dialog open so the admin can read it.
      setActionError(extractApiErrorMessage(requestError, "Role update failed."));
    } finally {
      setBusyId(null);
    }
  };

  const decideAccessRequest = async () => {
    if (!pendingRequestDecision) return;
    const { request, decision } = pendingRequestDecision;
    setBusyId(request.user_id);
    setRequestError("");
    try {
      await api.post(`/admin/users/admin-access-requests/${request.request_id}/decision`, { decision });
      setPendingRequestDecision(null);
      await loadAccessRequests();
      list.reload();
      setMessage(decision === "APPROVED" ? `Administrator access approved for ${request.email}.` : `Request rejected for ${request.email}.`);
    } catch (err) {
      setRequestError(extractApiErrorMessage(err, "Could not review this request."));
    } finally {
      setBusyId(null);
    }
  };

  const columns = [
    {
      key: "email",
      label: "Email",
      sortKey: "email",
      render: (user) => (
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-ink truncate">{user.email}</span>
          {currentUser?.user_id === user.user_id && (
            <span className="text-xs text-ink-soft">(you)</span>
          )}
        </div>
      ),
    },
    {
      key: "roles",
      label: "Roles",
      render: (user) => (
        <div className="flex gap-1 flex-wrap">
          {(user.roles || []).length > 0 ? (
            user.roles.map((role) => (
              <span
                key={role}
                className={`text-xs px-2 py-0.5 rounded-sm ${
                  role === "ADMIN"
                    ? "bg-accent text-white"
                    : "bg-accent-tint text-accent-ink"
                }`}
              >
                {role}
              </span>
            ))
          ) : (
            <span className="text-xs text-ink-soft">none</span>
          )}
        </div>
      ),
    },
    {
      key: "citizen_id",
      label: "Linked citizen",
      className: "text-xs text-ink-soft font-mono",
      render: (user) =>
        user.citizen_id ? `${user.citizen_id.slice(0, 8)}…` : "—",
    },
    {
      key: "created_at",
      label: "Created",
      sortKey: "created_at",
      className: "text-xs text-ink-soft",
      render: (user) =>
        user.created_at ? new Date(user.created_at).toLocaleDateString() : "—",
    },
    {
      key: "actions",
      label: "Actions",
      render: (user) => {
        const isSelf = currentUser?.user_id === user.user_id;
        const hasAdmin = (user.roles || []).includes("ADMIN");
        return (
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant={hasAdmin ? "secondary" : "primary"}
              disabled={busyId === user.user_id || (isSelf && hasAdmin)}
              title={
                isSelf && hasAdmin
                  ? "You cannot remove your own ADMIN role"
                  : undefined
              }
              onClick={() => requestRoleChange(user)}
            >
              {hasAdmin ? "Revoke admin" : "Make admin"}
            </Button>
            {isSelf && <span className="text-xs text-ink-soft">You</span>}
          </div>
        );
      },
    },
  ];

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-[30px] mb-2">{t("admin.users", "Users")}</h1>
        <p className="max-w-[60ch]">
          {t("admin.users_desc", "Each account has one access type. Administrator requests must be reviewed before access is granted.")}
        </p>
      </div>

      <div className="flex gap-2 border-b border-line mb-5">
        <button type="button" onClick={() => setShowAccessRequests(false)} className={`px-3 py-2 text-sm border-b-2 ${!showAccessRequests ? "border-accent text-ink font-semibold" : "border-transparent text-ink-soft"}`}>User accounts</button>
        <button type="button" onClick={() => { setShowAccessRequests(true); loadAccessRequests(); }} className={`px-3 py-2 text-sm border-b-2 ${showAccessRequests ? "border-accent text-ink font-semibold" : "border-transparent text-ink-soft"}`}>Admin access requests</button>
      </div>

      {showAccessRequests ? <section aria-label="Administrator access requests">
        <div className="flex items-center justify-between gap-3 mb-4"><div><h2 className="text-xl">Pending access requests</h2><p className="text-sm text-ink-soft">Approval grants ADMIN and removes any CITIZEN role.</p></div><Button size="sm" variant="secondary" onClick={loadAccessRequests}>Refresh</Button></div>
        {requestError && <p role="alert" className="mb-4 rounded-md bg-excl-tint p-3 text-sm text-excl-ink">{requestError}</p>}
        {requestsLoading ? <p className="py-8 text-center text-sm text-ink-soft">Loading requests…</p> : accessRequests.length === 0 ? <p className="rounded-xl border border-dashed border-line bg-paper-raised p-8 text-center text-sm text-ink-soft">No pending administrator requests.</p> : <div className="space-y-3">{accessRequests.map((request) => <article key={request.request_id} className="rounded-xl border border-line bg-paper-raised p-5"><div className="flex flex-wrap justify-between gap-4"><div><h3 className="font-semibold">{request.full_name || "Name not provided"}</h3><p className="text-sm text-ink-soft">{request.email} · Requested {request.requested_at ? new Date(request.requested_at).toLocaleString() : "—"}</p></div><span className="h-fit rounded-full bg-accent-tint px-2.5 py-1 text-xs font-medium text-accent-ink">PENDING</span></div><p className="mt-4 text-sm whitespace-pre-wrap">{request.reason}</p><div className="mt-4 flex flex-wrap gap-2"><Button size="sm" onClick={() => setPendingRequestDecision({ request, decision: "APPROVED" })}>Approve admin access</Button><Button size="sm" variant="danger" onClick={() => setPendingRequestDecision({ request, decision: "REJECTED" })}>Reject request</Button></div></article>)}</div>}
      </section> : <>

      <div className="flex gap-3 items-end mb-5 flex-wrap">
        <div className="w-full md:w-72">
          <Input
            id="admin-user-search"
            label="Search by email"
            placeholder="name@example.com"
            value={list.search}
            onChange={(event) => list.setSearch(event.target.value)}
          />
        </div>
        <Select
          id="admin-user-role-filter"
          label="Role"
          className="w-44"
          value={list.filters.role || "ALL"}
          onChange={(event) => list.setFilter("role", event.target.value)}
        >
          {ROLE_FILTERS.map((role) => (
            <option key={role} value={role}>
              {role}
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
        <p className="text-xs text-ink-soft pb-6" data-testid="users-total">
          {list.loading ? "Loading…" : `${list.total} user${list.total === 1 ? "" : "s"}`}
        </p>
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

      <AdminListTable
        columns={columns}
        rows={list.items}
        rowKey={(user) => user.user_id}
        loading={list.loading}
        error={list.error}
        onRetry={list.reload}
        emptyTitle={list.hasFilters ? "No users match" : "No users yet"}
        emptyMessage={
          list.hasFilters
            ? "Try changing the search term or role filter."
            : "Accounts appear here after their first sign-in."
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
      </>}

      {pendingRoleChange && (
        <ConfirmDialog
          title={
            pendingRoleChange.hasAdmin
              ? "Revoke administrator access?"
              : "Grant administrator access?"
          }
          body={
            pendingRoleChange.hasAdmin ? (
              <>
                <p>
                  <strong>{pendingRoleChange.user.email}</strong> will lose ADMIN
                  role and immediately lose access to this admin console.
                </p>
                <p>
                  This cannot be undone from the citizen site. Another
                  administrator would have to grant the role again.
                </p>
              </>
            ) : (
              <>
                <p>
                  <strong>{pendingRoleChange.user.email}</strong> will gain full
                  access to every admin screen, including schemes, sources, and
                  other users' roles.
                </p>
                <p>Only grant this to people who should administer the platform.</p>
              </>
            )
          }
          confirmLabel={
            pendingRoleChange.hasAdmin ? "Revoke admin" : "Grant admin"
          }
          danger={pendingRoleChange.hasAdmin}
          busy={busyId === pendingRoleChange.user.user_id}
          onConfirm={confirmRoleChange}
          onCancel={() => setPendingRoleChange(null)}
        />
      )}
      {pendingRequestDecision && <ConfirmDialog title={pendingRequestDecision.decision === "APPROVED" ? "Approve administrator access?" : "Reject administrator request?"} body={<div className="space-y-2"><p><strong>{pendingRequestDecision.request.email}</strong> requested administrator access.</p>{pendingRequestDecision.decision === "APPROVED" ? <p>Approval gives this account admin console access and replaces any CITIZEN role. The account will not retain citizen dashboard access.</p> : <p>The decision will be recorded in the audit log. A new requester remains without a role; an existing citizen account keeps its CITIZEN access.</p>}{requestError && <p role="alert" className="text-excl-ink">{requestError}</p>}</div>} confirmLabel={pendingRequestDecision.decision === "APPROVED" ? "Approve request" : "Reject request"} danger={pendingRequestDecision.decision === "REJECTED"} busy={busyId === pendingRequestDecision.request.user_id} onConfirm={decideAccessRequest} onCancel={() => { setPendingRequestDecision(null); setRequestError(""); }} />}
    </div>
  );
}
