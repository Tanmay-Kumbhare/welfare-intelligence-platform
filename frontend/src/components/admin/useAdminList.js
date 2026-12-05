import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../services/api";
import { extractApiErrorMessage } from "../../utils/apiError";

/**
 * One shared server-side list state machine for admin lists.
 *
 * Owns page / page_size / debounced search / filters / whitelisted sort and
 * fetches through the project's single axios `api` client. The backend does
 * the filtering, searching, sorting and slicing — this hook only carries the
 * parameters and the resulting envelope ({items,total,page,page_size,total_pages}).
 */
export default function useAdminList(
  path,
  {
    initialFilters = {},
    initialSortBy = null,
    initialSortOrder = "asc",
    initialPageSize = 25,
    debounceMs = 300,
    emptyFilters = {},
  } = {}
) {
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSizeState] = useState(initialPageSize);
  const [search, setSearchState] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [filters, setFiltersState] = useState(initialFilters);
  const [sortBy, setSortBy] = useState(initialSortBy);
  const [sortOrder, setSortOrder] = useState(initialSortOrder);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const requestRef = useRef(0);

  // Debounced, trimmed search; changing it always returns to page 1.
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(search.trim());
      setPage(1);
    }, debounceMs);
    return () => clearTimeout(timer);
  }, [search, debounceMs]);

  const filtersKey = useMemo(() => JSON.stringify(filters), [filters]);

  useEffect(() => {
    const requestId = ++requestRef.current;
    let cancelled = false;
    setLoading(true);
    setError("");

    const params = { page, page_size: pageSize };
    if (debouncedSearch) params.search = debouncedSearch;
    if (sortBy) {
      params.sort_by = sortBy;
      params.sort_order = sortOrder;
    }
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== "" && value !== "ALL") {
        params[key] = value;
      }
    });

    api
      .get(path, { params })
      .then((response) => {
        if (cancelled || requestId !== requestRef.current) return;
        const envelope = response.data || {};
        setItems(envelope.items || []);
        setTotal(envelope.total || 0);
        setTotalPages(envelope.total_pages || 1);
      })
      .catch((requestError) => {
        if (cancelled || requestId !== requestRef.current) return;
        setItems([]);
        setTotal(0);
        setTotalPages(1);
        setError(extractApiErrorMessage(requestError, "Could not load results."));
      })
      .finally(() => {
        if (cancelled || requestId !== requestRef.current) return;
        setLoading(false);
      });

    return () => {
      cancelled = true;
    };
    // filtersKey is the stable identity of the filter object.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, page, pageSize, debouncedSearch, filtersKey, sortBy, sortOrder, reloadKey]);

  const setSearch = useCallback((value) => setSearchState(value), []);

  const setFilter = useCallback(
    (key, value) => {
      setFiltersState((current) => ({ ...current, [key]: value }));
      setPage(1);
    },
    []
  );

  const setPageSize = useCallback((size) => {
    setPageSizeState(size);
    setPage(1);
  }, []);

  const toggleSort = useCallback((key) => {
    setSortBy((current) => {
      setSortOrder((order) => (current === key ? (order === "asc" ? "desc" : "asc") : "asc"));
      return key;
    });
    setPage(1);
  }, []);

  const reload = useCallback(() => setReloadKey((value) => value + 1), []);

  const resetFilters = useCallback(() => {
    setFiltersState(emptyFilters);
    setSearchState("");
    setPage(1);
  }, [emptyFilters]);

  const hasFilters = Boolean(debouncedSearch) ||
    Object.entries(filters).some(
      ([, value]) => value !== undefined && value !== null && value !== "" && value !== "ALL"
    );

  return {
    items,
    total,
    totalPages,
    page,
    pageSize,
    setPage,
    setPageSize,
    search,
    setSearch,
    filters,
    setFilter,
    sortBy,
    sortOrder,
    toggleSort,
    reload,
    resetFilters,
    hasFilters,
    loading,
    error,
  };
}
