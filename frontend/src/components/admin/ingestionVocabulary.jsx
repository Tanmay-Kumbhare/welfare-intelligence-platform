// Shared ingestion vocabulary for the admin source/resource/run screens.
// Values mirror the backend constants (app/models/scheme_source.py) and the
// admin API validators; nothing here invents a new state machine.

export const SOURCE_TYPES = [
  "GOVERNMENT_WEBSITE",
  "GOVERNMENT_PORTAL",
  "GOVERNMENT_API",
  "GOVERNMENT_PDF",
  "OTHER_AUTHORIZED_SOURCE",
];

export const SOURCE_STATUSES = ["ACTIVE", "INACTIVE", "RETIRED"];

export const RESOURCE_TYPES = [
  "CATALOGUE_PAGE",
  "SCHEME_PAGE",
  "PDF",
  "APPLICATION_PORTAL",
  "API_ENDPOINT",
  "DOCUMENT_ARCHIVE",
  "OTHER",
];

export const RESOURCE_STATUSES = ["ACTIVE", "INACTIVE", "RETIRED"];

export const RUN_STATUSES = ["RUNNING", "COMPLETED", "FAILED", "CANCELLED"];

export const ITEM_STATUSES = ["PENDING", "RUNNING", "SUCCEEDED", "FAILED", "SKIPPED"];

export const RUN_STATUS_STYLES = {
  COMPLETED: "bg-ok-tint text-ok-ink",
  RUNNING: "bg-accent-tint text-accent-ink",
  FAILED: "bg-excl-tint text-excl-ink",
  CANCELLED: "bg-excl-tint text-excl-ink",
};

export const ITEM_STATUS_STYLES = {
  SUCCEEDED: "bg-ok-tint text-ok-ink",
  RUNNING: "bg-accent-tint text-accent-ink",
  PENDING: "bg-paper text-ink-soft border border-line",
  FAILED: "bg-excl-tint text-excl-ink",
  SKIPPED: "bg-paper text-ink-soft border border-line",
};

export const PROCESSING_STATUS_STYLES = {
  PROCESSED: "bg-ok-tint text-ok-ink",
  PROCESSING: "bg-accent-tint text-accent-ink",
  PENDING: "bg-paper text-ink-soft border border-line",
  FAILED: "bg-excl-tint text-excl-ink",
};

export function StatusPill({ value, styles, className = "" }) {
  if (!value) return <span className="text-xs text-ink-soft">—</span>;
  return (
    <span
      className={`text-xs px-2 py-0.5 rounded-sm whitespace-nowrap ${
        styles?.[value] || "bg-paper text-ink-soft border border-line"
      } ${className}`}
    >
      {value}
    </span>
  );
}

export function formatDateTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString();
}

export function formatDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleDateString();
}

export function formatDuration(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  const minutes = Math.floor(seconds / 60);
  return `${minutes}m ${Math.round(seconds % 60)}s`;
}

export function shortId(value) {
  if (!value) return "—";
  return `${String(value).slice(0, 8)}…`;
}
