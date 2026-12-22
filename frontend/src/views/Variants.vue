<!-- src/views/Variants.vue -->
<template>
  <v-container fluid>
    <LoadErrorAlert
      v-if="error"
      class="mb-4"
      :error="error"
      label="variants"
      :stale="variants.length > 0"
      :loading="loading"
      @retry="table.load"
    />
    <!-- Unified Table with Column-Based Filtering -->
    <AppDataTable
      class="table-fixed"
      :headers="displayHeaders"
      :items="variants"
      :loading="loading"
      :items-length="pagination.totalRecords"
      :items-per-page="pagination.pageSize"
      :sort-by="sortBy"
      must-sort
      hide-default-footer
      title="Variants Registry"
      @update:sort-by="table.setSortBy"
      @click:row="handleRowClick"
    >
      <!-- Simplified Search Toolbar -->
      <template #toolbar>
        <AppTableToolbar
          v-model:search-query="searchQuery"
          search-placeholder="Search HGVS, gene symbol, or variant ID..."
          :result-count="pagination.totalRecords"
          :show-result-count="!error"
          result-label="variants"
          :loading="loading"
          @search="table.commitSearch"
          @clear-search="table.commitSearch('')"
        >
          <template #actions>
            <!-- Clear filters button -->
            <v-btn
              v-if="hasActiveFilters"
              variant="text"
              size="small"
              color="warning"
              @click="urlState.clearAllFilters"
            >
              <v-icon start size="small">mdi-filter-off</v-icon>
              Clear Filters ({{ activeFilterCount }})
            </v-btn>
            <SavedFiltersMenu
              scope-key="variants"
              :current-filters="currentFilterState"
              @apply="onApplyPreset"
            />
          </template>
        </AppTableToolbar>
      </template>

      <!-- Pagination controls above table (desktop only; mobile uses single bottom paginator) -->
      <template v-if="!$vuetify.display.smAndDown" #top>
        <AppPagination
          :current-count="variants.length"
          :current-page="pagination.currentPage"
          :page-size="pagination.pageSize"
          :total-pages="pagination.totalPages"
          :total-records="pagination.totalRecords"
          :items-per-page-options="ITEMS_PER_PAGE_OPTIONS"
          @go-to-page="table.goToPage"
          @update:page-size="table.setPageSize"
        />
      </template>

      <!-- Pagination controls below table -->
      <template #bottom>
        <AppPagination
          :current-count="variants.length"
          :current-page="pagination.currentPage"
          :page-size="pagination.pageSize"
          :total-pages="pagination.totalPages"
          :total-records="pagination.totalRecords"
          :items-per-page-options="ITEMS_PER_PAGE_OPTIONS"
          @go-to-page="table.goToPage"
          @update:page-size="table.setPageSize"
        />
      </template>

      <!-- Column Header: Type with filter menu -->
      <template #header.variant_type="{ column, getSortIcon, toggleSort, isSorted }">
        <ColumnHeaderFilter
          v-model="typeFilter"
          :title="column.title"
          :options="VARIANT_TYPES"
          select-label="Select type"
          filter-icon="mdi-dna"
          :sort-icon="isSorted(column) ? getSortIcon(column) : null"
          @sort="toggleSort(column)"
          @clear="typeFilter = null"
        />
      </template>

      <!-- Column Header: Classification with filter menu -->
      <template #header.classificationVerdict="{ column, getSortIcon, toggleSort, isSorted }">
        <ColumnHeaderFilter
          v-model="classificationFilter"
          :title="column.title"
          :options="CLASSIFICATIONS"
          select-label="Select classification"
          filter-icon="mdi-alert-circle"
          :sort-icon="isSorted(column) ? getSortIcon(column) : null"
          @sort="toggleSort(column)"
          @clear="classificationFilter = null"
        />
      </template>

      <!-- Render simple_id as a clickable chip -->
      <template #item.simple_id="{ item }">
        <v-chip
          :to="`/variants/${encodeURIComponent(item.variant_id)}`"
          color="pink-lighten-3"
          size="x-small"
          variant="flat"
        >
          {{ item.simple_id }}
          <v-icon end size="x-small">mdi-dna</v-icon>
        </v-chip>
      </template>

      <!-- Render transcript with only c. notation -->
      <template #item.transcript="{ item }">
        <span class="text-body-2">{{ extractCNotation(item.transcript) }}</span>
      </template>

      <!-- Render protein with only p. notation -->
      <!-- On mobile, hide empty values gracefully so cards don't show "PROTEIN: –" -->
      <template #item.protein="{ item }">
        <span :class="proteinDisplay(item).class">{{ proteinDisplay(item).text }}</span>
      </template>

      <!-- Render variant type with color coding -->
      <template #item.variant_type="{ item }">
        <v-chip :color="getVariantTypeColor(getVariantType(item))" size="x-small" variant="flat">
          {{ getVariantType(item) }}
        </v-chip>
      </template>

      <!-- Render HG38 with truncation for long values -->
      <template #item.hg38="{ item }">
        <v-tooltip
          v-if="item.hg38 && item.hg38.length > 30"
          location="top"
          :aria-label="`Full HG38 coordinate: ${item.hg38}`"
        >
          <template #activator="{ props }">
            <span
              v-bind="props"
              class="text-truncate d-inline-block text-body-2"
              style="max-width: 200px; cursor: help"
              role="button"
              tabindex="0"
              :aria-label="`HG38 coordinate: ${item.hg38}`"
            >
              {{ item.hg38 }}
            </span>
          </template>
          <span style="word-break: break-all; max-width: 400px; display: block">{{
            item.hg38
          }}</span>
        </v-tooltip>
        <span v-else class="text-body-2">{{ item.hg38 || '-' }}</span>
      </template>

      <!-- Render classification with color coding -->
      <template #item.classificationVerdict="{ item }">
        <v-chip
          v-if="item.classificationVerdict"
          :color="getPathogenicityColor(item.classificationVerdict)"
          size="x-small"
          variant="flat"
        >
          {{ item.classificationVerdict }}
        </v-chip>
        <span v-else class="text-body-2 text-medium-emphasis">-</span>
      </template>

      <!-- Render individual count as a badge -->
      <template #item.individualCount="{ item }">
        <v-chip color="light-green-lighten-3" size="x-small" variant="flat">
          {{ item.individualCount || 0 }}
        </v-chip>
      </template>

      <template #no-data>
        <span v-if="error" class="text-body-2 text-medium-emphasis">
          Variants could not be loaded.
        </span>
        <v-empty-state
          v-else-if="hasActiveFilters"
          icon="mdi-filter-off"
          title="No variants found"
          text="Try adjusting your search or filters."
        >
          <template #actions>
            <v-btn color="primary" size="small" @click="urlState.clearAllFilters">
              Clear Filters
            </v-btn>
          </template>
        </v-empty-state>
        <span v-else class="text-body-2 text-medium-emphasis">No variants found.</span>
      </template>
    </AppDataTable>
  </v-container>
</template>

<script setup>
import { computed } from 'vue';
import { useRouter } from 'vue-router';
import { useDisplay } from 'vuetify';
import { getVariants } from '@/api';
import { extractCNotation, extractPNotation } from '@/utils/hgvs';
import { getPathogenicityColor, getVariantTypeColor } from '@/utils/colors';
import { getVariantType } from '@/utils/variants';
import { useServerTable } from '@/composables/useServerTable';
import { useTableUrlState } from '@/composables/useTableUrlState';
import AppDataTable from '@/components/common/AppDataTable.vue';
import AppTableToolbar from '@/components/common/AppTableToolbar.vue';
import AppPagination from '@/components/common/AppPagination.vue';
import ColumnHeaderFilter from '@/components/common/ColumnHeaderFilter.vue';
import LoadErrorAlert from '@/components/common/LoadErrorAlert.vue';
import SavedFiltersMenu from '@/components/common/SavedFiltersMenu.vue';

defineOptions({ name: 'Variants' });

const DEFAULT_SORT = '-simple_id';
const ITEMS_PER_PAGE_OPTIONS = [10, 20, 50, 100];
const VARIANT_TYPES = ['SNV', 'CNV', 'deletion', 'duplication', 'insertion', 'indel'];
const CLASSIFICATIONS = [
  'PATHOGENIC',
  'LIKELY_PATHOGENIC',
  'UNCERTAIN_SIGNIFICANCE',
  'LIKELY_BENIGN',
  'BENIGN',
];

// Widths sum to the narrowest desktop table, 975px, in the proportions auto
// layout chose; the table uses fixed layout so columns don't jump when rows load.
// All sortable columns are sorted by the server; the keys are the API's sort fields.
const HEADERS = [
  { title: 'Variant ID', value: 'simple_id', sortable: true, width: '100px' },
  { title: 'Transcript (c.)', value: 'transcript', sortable: true, width: '150px' },
  { title: 'Protein (p.)', value: 'protein', sortable: true, width: '135px' },
  { title: 'Type', value: 'variant_type', sortable: true, width: '95px' },
  { title: 'HG38', value: 'hg38', sortable: true, width: '190px' },
  { title: 'Classification', value: 'classificationVerdict', sortable: true, width: '175px' },
  {
    title: 'Individuals',
    value: 'individualCount',
    sortable: true,
    width: '125px',
    align: 'center',
  },
];
// Importance-ordered subset: drops the long, often empty Transcript and HG38
// columns so the mobile cards stay tight.
const MOBILE_COLUMNS = [
  'simple_id',
  'protein',
  'variant_type',
  'classificationVerdict',
  'individualCount',
];

const router = useRouter();
const { smAndDown } = useDisplay();

const urlState = useTableUrlState({
  defaultPageSize: 10,
  defaultSort: DEFAULT_SORT,
  filters: { type: null, classification: null, consequence: null, domain: null },
});

const table = useServerTable({
  urlState,
  fetchPage,
  headers: HEADERS,
  defaultSort: DEFAULT_SORT,
  label: 'variants',
});
const { rows: variants, loading, error, pagination, searchQuery, sortBy } = table;

const typeFilter = table.filterModel('type');
const classificationFilter = table.filterModel('classification');
const consequenceFilter = table.filterModel('consequence');
const domainFilter = table.filterModel('domain');

const hasActiveFilters = computed(() => urlState.activeFilterCount.value > 0);
const activeFilterCount = urlState.activeFilterCount;

const currentFilterState = computed(() => {
  const state = {};
  if (urlState.search.value) state.q = urlState.search.value;
  if (typeFilter.value) state.variant_type = typeFilter.value;
  if (classificationFilter.value) state.classification = classificationFilter.value;
  if (consequenceFilter.value) state.consequence = consequenceFilter.value;
  if (domainFilter.value) state.domain = domainFilter.value;
  return state;
});

const displayHeaders = computed(() =>
  smAndDown.value
    ? MOBILE_COLUMNS.map((value) => HEADERS.find((header) => header.value === value))
    : HEADERS
);

async function fetchPage({ page, pageSize, sort, search, filters }) {
  const response = await getVariants({
    page,
    pageSize,
    sort,
    ...(search && { query: search }),
    ...(filters.type && { variant_type: filters.type }),
    ...(filters.classification && { classification: filters.classification }),
    ...(filters.consequence && { consequence: filters.consequence }),
    ...(filters.domain && { domain: filters.domain }),
  });
  return { rows: response.data, meta: response.meta };
}

function onApplyPreset(preset) {
  if (!preset || typeof preset !== 'object') return;
  table.commitSearch(preset.q || preset.query || preset.search || '');
  typeFilter.value = preset.variant_type || preset.type || null;
  classificationFilter.value = preset.classification || null;
  consequenceFilter.value = preset.consequence || null;
  domainFilter.value = preset.domain || null;
}

// On mobile, suppress empty/placeholder values to a muted em dash so cards
// don't render a noisy "PROTEIN: –" row. Desktop keeps the original value.
function proteinDisplay(item) {
  const value = extractPNotation(item.protein);
  const isEmpty = ['', '-', '–', '—'].includes(String(value ?? '').trim());
  if (smAndDown.value && isEmpty) {
    return { text: '—', class: 'text-body-2 text-medium-emphasis' };
  }
  return { text: value, class: 'text-body-2' };
}

function handleRowClick(event, { item }) {
  // Encoded: variant ids contain colons and slashes.
  if (item?.variant_id) router.push(`/variants/${encodeURIComponent(item.variant_id)}`);
}
</script>

<style scoped>
:deep(tbody tr) {
  cursor: pointer;
}
</style>
