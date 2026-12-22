<!-- src/views/Phenopackets.vue -->
<!--
  Phenopacket Registry with server-side offset pagination following JSON:API v1.1 spec.

  Features:
  - Server-side pagination with page[number] and page[size]
  - Clickable page numbers for direct page navigation
  - Server-side sorting (subject_id, sex columns)
  - Sex and has-variants filters, combined with full-text search
-->
<template>
  <v-container fluid>
    <LoadErrorAlert
      v-if="error"
      class="mb-4"
      :error="error"
      label="phenopackets"
      :stale="phenopackets.length > 0"
      :loading="loading"
      @retry="table.load"
    />
    <!-- Unified Table with Integrated Search Toolbar -->
    <AppDataTable
      class="table-fixed"
      :headers="displayHeaders"
      :items="phenopackets"
      :loading="loading"
      :items-length="pagination.totalRecords"
      :items-per-page="pagination.pageSize"
      :sort-by="sortBy"
      hide-default-footer
      title="Phenopacket Registry"
      @update:sort-by="table.setSortBy"
      @click:row="handleRowClick"
    >
      <!-- Integrated Search Toolbar -->
      <template #toolbar>
        <AppTableToolbar
          v-model:search-query="searchQuery"
          search-placeholder="Search phenopackets..."
          :result-count="pagination.totalRecords"
          :show-result-count="!error"
          result-label="phenopackets"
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
              scope-key="phenopackets"
              :current-filters="currentFilterState"
              @apply="onApplyPreset"
            />
          </template>
        </AppTableToolbar>
      </template>

      <!-- Pagination controls above table (top paginator desktop-only; single paginator on mobile) -->
      <template #top>
        <div class="d-flex align-center justify-space-between">
          <AppPagination
            v-if="!$vuetify.display.smAndDown"
            :current-count="phenopackets.length"
            :current-page="pagination.currentPage"
            :page-size="pagination.pageSize"
            :total-pages="pagination.totalPages"
            :total-records="pagination.totalRecords"
            :items-per-page-options="ITEMS_PER_PAGE_OPTIONS"
            class="flex-grow-1"
            @go-to-page="table.goToPage"
            @update:page-size="table.setPageSize"
          />
          <!-- Create Button - Curator/Admin only -->
          <div v-if="canCreatePhenopacket" class="d-flex align-center pr-4">
            <v-divider vertical class="mx-2" />
            <v-tooltip text="Create New" location="bottom" aria-label="Create new phenopacket">
              <template #activator="{ props }">
                <v-btn
                  v-bind="props"
                  icon="mdi-plus"
                  variant="text"
                  color="success"
                  size="small"
                  aria-label="Create new phenopacket"
                  @click="navigateToCreate"
                />
              </template>
            </v-tooltip>
          </div>
        </div>
      </template>

      <!-- Pagination controls below table -->
      <template #bottom>
        <AppPagination
          :current-count="phenopackets.length"
          :current-page="pagination.currentPage"
          :page-size="pagination.pageSize"
          :total-pages="pagination.totalPages"
          :total-records="pagination.totalRecords"
          :items-per-page-options="ITEMS_PER_PAGE_OPTIONS"
          @go-to-page="table.goToPage"
          @update:page-size="table.setPageSize"
        />
      </template>

      <!-- Column Header: Sex with filter menu -->
      <template #header.sex="{ column, getSortIcon, toggleSort, isSorted }">
        <ColumnHeaderFilter
          v-model="sexFilter"
          :title="column.title"
          :options="SEX_OPTIONS"
          select-label="Select sex"
          filter-icon="mdi-gender-male-female"
          :sort-icon="isSorted(column) ? getSortIcon(column) : null"
          @sort="toggleSort(column)"
          @clear="sexFilter = null"
        />
      </template>

      <!-- Render subject ID with chip -->
      <template #item.subject_id="{ item }">
        <v-chip
          :to="{ name: 'PagePhenopacket', params: { phenopacket_id: item.phenopacket_id } }"
          color="teal-lighten-3"
          size="x-small"
          variant="flat"
        >
          <v-icon start size="x-small">mdi-card-account-details</v-icon>
          {{ item.subject_id || 'N/A' }}
        </v-chip>
      </template>

      <!-- Render sex with chip -->
      <template #item.sex="{ item }">
        <v-chip :color="getSexChipColor(item.sex)" size="x-small" variant="flat">
          <v-icon start size="x-small">{{ getSexIcon(item.sex) }}</v-icon>
          {{ formatSex(item.sex) }}
        </v-chip>
      </template>

      <!-- Render phenotypes count with badge -->
      <template #item.features_count="{ item }">
        <v-chip
          :color="item.features_count > 0 ? 'green-lighten-3' : 'grey-lighten-2'"
          size="x-small"
          variant="flat"
        >
          {{ item.features_count }}
        </v-chip>
      </template>

      <!-- Render has variant column -->
      <template #item.has_variant="{ item }">
        <v-chip
          :color="item.has_variant ? 'green-lighten-3' : 'grey-lighten-2'"
          size="x-small"
          variant="flat"
        >
          <v-icon start size="x-small">
            {{ item.has_variant ? 'mdi-dna' : 'mdi-minus' }}
          </v-icon>
          {{ item.has_variant ? 'Yes' : 'No' }}
        </v-chip>
      </template>

      <!-- Render state column with StateBadge (curator/admin only, Wave 7/D.1 §9.2) -->
      <template #item.state="{ item }">
        <StateBadge :state="item.state" />
      </template>

      <template #no-data>
        <span class="text-body-2 text-medium-emphasis">
          {{ error ? 'Phenopackets could not be loaded.' : 'No phenopackets found.' }}
        </span>
      </template>
    </AppDataTable>

    <!-- Message passed through router state, e.g. after a record was deleted -->
    <v-snackbar v-model="toast.show" :timeout="4000" color="success" location="bottom end">
      {{ toast.message }}
      <template #actions>
        <v-btn variant="text" @click="toast.show = false">Dismiss</v-btn>
      </template>
    </v-snackbar>
  </v-container>
</template>

<script setup>
import { computed, reactive, watch } from 'vue';
import { useRouter } from 'vue-router';
import { useDisplay } from 'vuetify';
import { getPhenopackets, searchPhenopackets } from '@/api';
import { extractPaginationMeta } from '@/utils/pagination';
import { getSexIcon, getSexChipColor, formatSex } from '@/utils/sex';
import { useAuthStore } from '@/stores/authStore';
import { useServerTable } from '@/composables/useServerTable';
import { useTableUrlState } from '@/composables/useTableUrlState';
import AppDataTable from '@/components/common/AppDataTable.vue';
import AppTableToolbar from '@/components/common/AppTableToolbar.vue';
import AppPagination from '@/components/common/AppPagination.vue';
import ColumnHeaderFilter from '@/components/common/ColumnHeaderFilter.vue';
import LoadErrorAlert from '@/components/common/LoadErrorAlert.vue';
import SavedFiltersMenu from '@/components/common/SavedFiltersMenu.vue';
import StateBadge from '@/components/state/StateBadge.vue';

defineOptions({ name: 'Phenopackets' });

const ITEMS_PER_PAGE_OPTIONS = [10, 20, 50, 100];

// Sex filter options (GA4GH Phenopackets v2 enum values)
const SEX_OPTIONS = [
  { title: 'Male', value: 'MALE' },
  { title: 'Female', value: 'FEMALE' },
  { title: 'Other', value: 'OTHER_SEX' },
  { title: 'Unknown', value: 'UNKNOWN_SEX' },
];

const router = useRouter();
const authStore = useAuthStore();
const { smAndDown } = useDisplay();

const urlState = useTableUrlState({
  defaultPageSize: 10,
  defaultSort: null,
  filters: { sex: null, has_variants: null },
});

const table = useServerTable({
  urlState,
  fetchPage,
  label: 'phenopackets',
  sortFields: {
    subject_id: 'subject_id',
    sex: 'subject_sex',
    features_count: 'features_count',
    has_variant: 'has_variant',
  },
});
const { rows: phenopackets, loading, error, pagination, searchQuery, sortBy } = table;

const sexFilter = table.filterModel('sex');

// The URL holds 'true' / 'false'; the rest of the page works with booleans.
const hasVariantsParam = table.filterModel('has_variants');
const hasVariantsFilter = computed({
  get: () => (hasVariantsParam.value ? hasVariantsParam.value === 'true' : null),
  set: (value) => {
    hasVariantsParam.value = value === null || value === undefined ? null : String(value);
  },
});

const hasActiveFilters = computed(() => urlState.activeFilterCount.value > 0);
const activeFilterCount = urlState.activeFilterCount;

const currentFilterState = computed(() => {
  const state = {};
  if (urlState.search.value) state.q = urlState.search.value;
  if (sexFilter.value) state.sex = sexFilter.value;
  if (hasVariantsFilter.value !== null) state.has_variants = hasVariantsFilter.value;
  return state;
});

const canCreatePhenopacket = computed(() => ['curator', 'admin'].includes(authStore.user?.role));

// State column: curators and admins only, and not on mobile, where it is card noise.
const displayHeaders = computed(() => {
  const headers = [
    { title: 'Subject ID', value: 'subject_id', sortable: true, width: '160px' },
    { title: 'Sex', value: 'sex', sortable: true, width: '100px' },
    {
      title: 'Phenotypes',
      value: 'features_count',
      sortable: true,
      width: '100px',
      align: 'center',
    },
    { title: 'Has Variant', value: 'has_variant', sortable: true, width: '120px' },
  ];
  if (canCreatePhenopacket.value && !smAndDown.value) {
    headers.push({ title: 'State', value: 'state', sortable: false, width: '130px' });
  }
  return headers;
});

async function fetchPage({ page, pageSize, sort, search, filters }) {
  const params = {
    'page[number]': page,
    'page[size]': pageSize,
    ...(sort && { sort }),
  };
  const hasVariants = filters.has_variants;

  if (search) {
    const response = await searchPhenopackets({
      q: search,
      ...params,
      ...(filters.sex && { sex: filters.sex }),
      ...(hasVariants && { has_variants: hasVariants }),
    });
    return {
      rows: (response.data?.data || []).map((result) =>
        toRow({ phenopacket_id: result.id, phenopacket: result.attributes })
      ),
      meta: extractPaginationMeta(response),
    };
  }

  const response = await getPhenopackets({
    ...params,
    ...(filters.sex && { 'filter[sex]': filters.sex }),
    ...(hasVariants && { 'filter[has_variants]': hasVariants }),
  });
  return {
    rows: (response.data?.data || []).map(toRow),
    meta: extractPaginationMeta(response),
  };
}

function toRow(record) {
  // The list wraps the document under `.phenopacket`; accept a bare document too.
  const content =
    record.phenopacket && typeof record.phenopacket === 'object' ? record.phenopacket : record;
  const subject = content.subject || {};

  return {
    phenopacket_id: record.phenopacket_id || content.id,
    state: record.state ?? null,
    subject_id: subject.id || 'N/A',
    sex: subject.sex || 'UNKNOWN_SEX',
    features_count: (content.phenotypicFeatures || []).filter((f) => !f.excluded).length,
    has_variant: (content.interpretations || []).length > 0,
  };
}

function navigateToCreate() {
  router.push('/phenopackets/create');
}

function handleRowClick(event, { item }) {
  router.push(`/phenopackets/${item.phenopacket_id}`);
}

function onApplyPreset(preset) {
  if (!preset || typeof preset !== 'object') return;
  table.commitSearch(preset.q || preset.search || '');
  sexFilter.value = preset.sex || null;
  hasVariantsFilter.value = preset.has_variants ?? preset.has_variant ?? null;
}

// Drafts are visible to curators only, so the list depends on who is signed in.
watch(
  () => authStore.isCurator,
  () => table.load()
);

const toast = reactive({ show: false, message: '' });
const toastMessage = window.history.state?.toast;
if (toastMessage) {
  toast.message = toastMessage;
  toast.show = true;
  // Router state outlives a reload; the message must not.
  window.history.replaceState({ ...window.history.state, toast: undefined }, '');
}
</script>

<style scoped>
:deep(tbody tr) {
  cursor: pointer;
}
</style>
