import { useLanguage } from "../../i18n/LanguageContext";
import { useEffect, useState } from "react";
import Button from "../../components/ui/Button";
import Card from "../../components/ui/Card";
import Input from "../../components/ui/Input";
import Select from "../../components/ui/Select";
import { extractApiErrorMessage } from "../../utils/apiError";
import { api } from "../../services/api";
import AdminListTable from "../../components/admin/AdminListTable";
import useAdminList from "../../components/admin/useAdminList";

// Mirrors backend SUBMISSION_STATUSES (api/v1/admin.py).
const STATUS_FILTERS = ["ALL", "COMPLETED", "IN_PROGRESS", "DRAFT", "ABANDONED"];

const STATUS_STYLES = {
  COMPLETED: "bg-ok-tint text-ok-ink",
  IN_PROGRESS: "bg-accent-tint text-accent-ink",
  DRAFT: "bg-paper text-ink-soft border border-line",
  ABANDONED: "bg-excl-tint text-excl-ink",
};

function formatValue(value) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function SubmissionDetail({ submissionId }) {
  const { t } = useLanguage();
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    setDetail(null);
    setError("");
    api
      .get(`/admin/submissions/${submissionId}`)
      .then((response) => {
        if (!cancelled) setDetail(response.data);
      })
      .catch((requestError) => {
        if (!cancelled) {
          setError(
            extractApiErrorMessage(requestError, "Could not load submission detail.")
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [submissionId]);

  if (error) return <p className="text-sm text-excl-ink mt-2">{error}</p>;
  if (!detail) return <p className="text-sm text-ink-soft mt-2">{t("admin.loading_answers", "Loading answers…")}</p>;
  if (detail.answers.length === 0) {
    return <p className="text-sm text-ink-soft mt-2">{t("admin.no_answers_yet", "No answers saved yet.")}</p>;
  }

  return (
    <div className="mt-3 border border-line rounded-sm p-4 bg-paper">
      <div className="flex justify-between text-xs text-ink-soft mb-3 flex-wrap gap-2">
        <span>
          {detail.form_code || "form"} · v{detail.form_version} ·{" "}
          {detail.answers.length} answers
        </span>
        <span className="notranslate" translate="no">
          {detail.completed_at
            ? `${t("admin.completed_prefix", "Completed")} ${new Date(detail.completed_at).toLocaleString()}`
            : t("admin.not_completed", "Not completed")}
        </span>
      </div>
      <ul className="space-y-2.5">
        {detail.answers.map((answer, index) => (
          <li key={index} className="text-sm">
            <p className="text-ink">{answer.question_text || answer.question_code}</p>
            <p className="text-xs text-ink-soft mt-0.5">
              <span className="font-mono text-ink notranslate" translate="no">{formatValue(answer.value)}</span>
              {answer.source !== "USER_INPUT" && (
                <span className="ml-2 italic">{t("admin.via_source", "via")} <span className="notranslate" translate="no">{answer.source}</span></span>
              )}
            </p>
          </li>
        ))}
      </ul>
      <p className="text-xs text-ink-soft italic mt-4">
        {t("admin.read_only_answers_note", "Read-only — citizen answers can only be changed by the citizen through their own submission flow.")}
      </p>
    </div>
  );
}

export default function AdminSubmissionsPage() {
  const { t } = useLanguage();
  const list = useAdminList("/admin/submissions", {
    initialSortBy: "updated_at",
    initialSortOrder: "desc",
    initialFilters: { status: "ALL" },
  });
  const [selectedId, setSelectedId] = useState(null);

  const columns = [
    {
      key: "status",
      label: "Status",
      sortKey: "status",
      render: (submission) => (
        <span
          className={`text-xs px-2 py-0.5 rounded-sm ${
            STATUS_STYLES[submission.status] || "bg-paper text-ink-soft"
          }`}
        >
          {submission.status}
        </span>
      ),
    },
    {
      key: "citizen_name",
      label: "Citizen",
      render: (submission) => (
        <div className="min-w-0">
          <p className="text-ink truncate">
            {submission.citizen_name || "Unnamed citizen"}
          </p>
          <p className="text-xs text-ink-soft font-mono">
            {submission.citizen_id.slice(0, 8)}…
          </p>
        </div>
      ),
    },
    {
      key: "form",
      label: "Form",
      className: "text-xs text-ink-soft",
      render: (submission) =>
        `${submission.form_code || "form"} · v${submission.form_version}`,
    },
    {
      key: "completion_percentage",
      label: "Complete",
      className: "text-xs text-ink-soft",
      render: (submission) => `${submission.completion_percentage}%`,
    },
    {
      key: "updated_at",
      label: "Updated",
      sortKey: "updated_at",
      className: "text-xs text-ink-soft",
      render: (submission) =>
        submission.updated_at
          ? new Date(submission.updated_at).toLocaleString()
          : "—",
    },
    {
      key: "actions",
      label: "Actions",
      render: (submission) => (
        <Button
          size="sm"
          variant={selectedId === submission.submission_id ? "secondary" : "ghost"}
          onClick={() =>
            setSelectedId((current) =>
              current === submission.submission_id
                ? null
                : submission.submission_id
            )
          }
        >
          {selectedId === submission.submission_id ? "Hide answers" : "View answers"}
        </Button>
      ),
    },
  ];

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-[30px] mb-2">{t("admin.submissions", "Submissions")}</h1>
        <p className="max-w-[60ch]">
          {t("admin.submissions_desc", "Read-only monitoring of citizen form submissions. Answers are shown for inspection only — they are never edited from here.")}
        </p>
      </div>

      <div className="flex gap-3 items-end mb-5 flex-wrap">
        <div className="w-full md:w-72">
          <Input
            id="submission-search"
            label="Search by citizen name"
            value={list.search}
            onChange={(event) => list.setSearch(event.target.value)}
          />
        </div>
        <Select
          id="submission-status-filter"
          label="Status"
          className="w-48"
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
        <p className="text-xs text-ink-soft pb-6" data-testid="submissions-total">
          {list.loading
            ? "Loading…"
            : `${list.total} submission${list.total === 1 ? "" : "s"}`}
        </p>
      </div>

      <AdminListTable
        columns={columns}
        rows={list.items}
        rowKey={(submission) => submission.submission_id}
        loading={list.loading}
        error={list.error}
        onRetry={list.reload}
        emptyTitle={list.hasFilters ? "No submissions match" : "No submissions yet"}
        emptyMessage={
          list.hasFilters
            ? "Try changing the status filter or search term."
            : "Submissions appear here once citizens start filling forms."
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

      {selectedId && (
        <Card className="mt-4">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-base text-ink">Answers</h2>
            <Button size="sm" variant="ghost" onClick={() => setSelectedId(null)}>
              Close
            </Button>
          </div>
          <SubmissionDetail submissionId={selectedId} />
        </Card>
      )}
    </div>
  );
}
