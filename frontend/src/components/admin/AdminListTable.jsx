import Button from "../ui/Button";
import Card from "../ui/Card";
import { EmptyState, ErrorState, LoadingState } from "../ui/StatusStates";

// Backend enforces the same cap (MAX_PAGE_SIZE = 100 in api/v1/admin.py).
export const PAGE_SIZES = [25, 50, 100];

export function AdminPagination({
  page,
  pageSize,
  total,
  totalPages,
  onPage,
  onPageSize,
}) {
  const safePage = Math.max(1, Number(page) || 1);
  const safePages = Math.max(1, Number(totalPages) || 1);
  const first = total === 0 ? 0 : (safePage - 1) * pageSize + 1;
  const last = Math.min(safePage * pageSize, total);
  const atStart = safePage <= 1;
  const atEnd = safePage >= safePages;

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 mt-4">
      <p className="text-xs text-ink-soft" data-testid="pagination-summary">
        {total === 0
          ? "No results"
          : `Showing ${first}–${last} of ${total}`}
        <span className="ml-2">
          Page {safePage} of {safePages}
        </span>
      </p>
      <div className="flex items-center gap-2 flex-wrap">
        <label className="text-xs text-ink-soft flex items-center gap-1.5">
          Rows
          <select
            aria-label="Rows per page"
            className="font-sans text-xs px-2 py-1.5 bg-white text-ink border border-line rounded-sm"
            value={pageSize}
            onChange={(event) => onPageSize(Number(event.target.value))}
          >
            {PAGE_SIZES.map((size) => (
              <option key={size} value={size}>
                {size}
              </option>
            ))}
          </select>
        </label>
        <Button
          size="sm"
          variant="secondary"
          disabled={atStart}
          onClick={() => onPage(1)}
        >
          First
        </Button>
        <Button
          size="sm"
          variant="secondary"
          disabled={atStart}
          onClick={() => onPage(safePage - 1)}
        >
          Previous
        </Button>
        <Button
          size="sm"
          variant="secondary"
          disabled={atEnd}
          onClick={() => onPage(safePage + 1)}
        >
          Next
        </Button>
        <Button
          size="sm"
          variant="secondary"
          disabled={atEnd}
          onClick={() => onPage(safePages)}
        >
          Last
        </Button>
      </div>
    </div>
  );
}

/**
 * Shared admin list table: consistent loading / empty / error states, a
 * whitelisted-column sortable header, and the shared pager. Every admin list
 * page renders through this so behaviour cannot drift between screens.
 *
 * `columns`: [{ key, label, sortKey?, render?(row), className? }]
 * Sorting is server-side: `onSort(sortKey)` is called and the page refetches.
 */
export default function AdminListTable({
  columns,
  rows,
  rowKey,
  loading = false,
  error = "",
  onRetry,
  emptyTitle = "Nothing here yet",
  emptyMessage = "",
  emptyAction,
  sortBy,
  sortOrder,
  onSort,
  page,
  pageSize,
  total,
  totalPages,
  onPage,
  onPageSize,
}) {
  if (loading) return <LoadingState label="Loading…" />;
  if (error) return <ErrorState title={error} message="" onRetry={onRetry} />;
  if (!rows || rows.length === 0) {
    return (
      <EmptyState title={emptyTitle} message={emptyMessage} action={emptyAction} />
    );
  }

  return (
    <div>
      <Card>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs text-ink-soft">
                {columns.map((column) => {
                  const sortable = Boolean(column.sortKey) && Boolean(onSort);
                  const active = sortable && sortBy === column.sortKey;
                  return (
                    <th
                      key={column.key}
                      className={`py-2.5 pr-4 font-normal ${column.className || ""}`}
                      aria-sort={
                        active
                          ? sortOrder === "asc"
                            ? "ascending"
                            : "descending"
                          : undefined
                      }
                    >
                      {sortable ? (
                        <button
                          type="button"
                          className={`inline-flex items-center gap-1 ${
                            active ? "text-ink" : "text-ink-soft hover:text-ink"
                          }`}
                          onClick={() => onSort(column.sortKey)}
                        >
                          {column.label}
                          <span aria-hidden="true">
                            {active ? (sortOrder === "asc" ? "▲" : "▼") : "↕"}
                          </span>
                        </button>
                      ) : (
                        column.label
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((row) => (
                <tr key={rowKey(row)}>
                  {columns.map((column) => (
                    <td
                      key={column.key}
                      className={`py-2.5 pr-4 align-middle ${column.className || ""}`}
                    >
                      {column.render ? column.render(row) : row[column.key] ?? "—"}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      {onPage && (
        <AdminPagination
          page={page}
          pageSize={pageSize}
          total={total}
          totalPages={totalPages}
          onPage={onPage}
          onPageSize={onPageSize}
        />
      )}
    </div>
  );
}
