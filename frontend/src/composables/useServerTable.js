import { computed, onScopeDispose, reactive, ref, shallowRef, watch } from 'vue';

import { createLatestRequest } from '@/utils/latestRequest';

const identityFields = (headers) =>
  Object.fromEntries(headers.filter((h) => h.sortable).map((h) => [h.value, h.value]));

/**
 * URL-backed, strictly server-driven table state.
 *
 * The URL (through `useTableUrlState`) is the only source of page, size, sort,
 * search and filters; one watcher turns any change into exactly one request.
 * Changing search, a filter, the sort or the page size goes back to page 1.
 * A failed request keeps the rows already shown and sets `error`.
 *
 * @param {Object} options
 * @param {Object} options.urlState - Result of `useTableUrlState`
 * @param {Function} options.fetchPage - `async ({ page, pageSize, sort, search, filters })`
 *   returning `{ rows, meta: { currentPage, totalPages, totalRecords } }`
 * @param {Object} [options.sortFields] - Column key to API sort field
 * @param {Array} [options.headers] - Used to derive `sortFields` when keys equal API fields
 * @param {string|null} [options.defaultSort] - API sort used when the URL has none, or an unknown one
 * @param {string} options.label - Name used in log messages
 */
export function useServerTable({
  urlState,
  fetchPage,
  sortFields = null,
  headers = [],
  defaultSort = null,
  label,
}) {
  const fieldByColumn = sortFields || identityFields(headers);
  const columnByField = Object.fromEntries(
    Object.entries(fieldByColumn).map(([column, field]) => [field, column])
  );

  const rows = shallowRef([]);
  const loading = ref(false);
  const error = shallowRef(null);
  const pagination = reactive({
    currentPage: Math.max(1, urlState.page.value),
    pageSize: urlState.pageSize.value,
    totalPages: 0,
    totalRecords: 0,
  });
  // What is in the search box. It reaches the URL (and so the server) only
  // through `commitSearch`, which the toolbar calls debounced or on Enter.
  const searchQuery = ref(urlState.search.value);
  const latest = createLatestRequest();

  const isKnownSort = (sort) => !!sort && sort.replace(/^-/, '') in columnByField;
  const sort = computed(() =>
    isKnownSort(urlState.sort.value) ? urlState.sort.value : defaultSort
  );
  /** Vuetify's `sort-by` shape, so the header icons match the URL. */
  const sortBy = computed(() => {
    if (!sort.value) return [];
    const descending = sort.value.startsWith('-');
    const field = sort.value.replace(/^-/, '');
    return [{ key: columnByField[field], order: descending ? 'desc' : 'asc' }];
  });

  async function load() {
    const isCurrent = latest.begin();
    loading.value = true;
    try {
      const page = Math.max(1, urlState.page.value);
      const { rows: nextRows, meta } = await fetchPage({
        page,
        pageSize: urlState.pageSize.value,
        sort: sort.value,
        search: (urlState.search.value ?? '').trim(),
        filters: Object.fromEntries(
          Object.entries(urlState.filters).map(([key, filter]) => [key, filter.value])
        ),
      });
      if (!isCurrent()) return;

      rows.value = nextRows;
      pagination.currentPage = meta.currentPage || page;
      pagination.pageSize = urlState.pageSize.value;
      pagination.totalPages = meta.totalPages || 0;
      pagination.totalRecords = meta.totalRecords || 0;
      error.value = null;

      // A bookmarked page can lie past the end once records are removed.
      if (!nextRows.length && page > 1 && pagination.totalPages > 0) {
        if (page > pagination.totalPages) urlState.page.value = pagination.totalPages;
      }
    } catch (requestError) {
      if (!isCurrent()) return;
      error.value = requestError;
      window.logService?.error(`Failed to fetch ${label}`, {
        error: requestError?.message,
        status: requestError?.response?.status,
      });
    } finally {
      if (isCurrent()) loading.value = false;
    }
  }

  function goToPage(page) {
    if (page < 1 || page > pagination.totalPages) return;
    // Same page in the URL means its last load failed: the watcher stays silent.
    if (page === urlState.page.value) void load();
    else urlState.page.value = page;
  }

  function setPageSize(pageSize) {
    urlState.pageSize.value = pageSize;
    urlState.resetPage();
  }

  function setSortBy(nextSortBy) {
    const [entry] = nextSortBy || [];
    const field = entry && fieldByColumn[entry.key];
    urlState.sort.value = field ? `${entry.order === 'desc' ? '-' : ''}${field}` : defaultSort;
    urlState.resetPage();
  }

  function commitSearch(value = searchQuery.value) {
    const next = value ?? '';
    searchQuery.value = next;
    if (next === (urlState.search.value ?? '')) return;
    urlState.search.value = next;
    urlState.resetPage();
  }

  /** Writable ref for one filter; writing it goes back to page 1. */
  function filterModel(key) {
    const filter = urlState.filters[key];
    return computed({
      get: () => filter.value,
      set: (value) => {
        if (value === filter.value) return;
        filter.value = value;
        urlState.resetPage();
      },
    });
  }

  watch(urlState.search, (value) => {
    searchQuery.value = value ?? '';
  });
  watch(
    [
      urlState.page,
      urlState.pageSize,
      urlState.sort,
      urlState.search,
      ...Object.values(urlState.filters),
    ],
    () => void load(),
    { immediate: true }
  );
  onScopeDispose(() => latest.invalidate());

  return {
    rows,
    loading,
    error,
    pagination,
    searchQuery,
    sortBy,
    load,
    goToPage,
    setPageSize,
    setSortBy,
    commitSearch,
    filterModel,
  };
}
