<!-- src/views/Publications.vue -->
<!--
  Publications Registry with server-side pagination following JSON:API v1.1 spec.

  Features:
  - Server-side pagination with page numbers (1, 2, 3... n)
  - Server-side sorting via JSON:API sort parameter
  - Server-side search over title, authors, PMID and DOI
  - Go to Last Page button
  - Consistent UI/UX with Variants and Phenopackets tables
-->
<template>
  <v-container fluid>
    <LoadErrorAlert
      v-if="error"
      class="mb-4"
      :error="error"
      label="publications"
      :stale="publications.length > 0"
      :loading="loading"
      @retry="table.load"
    />
    <!-- Desktop: unified table with integrated search toolbar -->
    <AppDataTable
      v-if="!$vuetify.display.smAndDown"
      class="table-fixed"
      :headers="HEADERS"
      :items="publications"
      :loading="loading"
      :items-length="pagination.totalRecords"
      :items-per-page="pagination.pageSize"
      :sort-by="sortBy"
      must-sort
      hide-default-footer
      title="Publications Registry"
      :row-height="55"
      row-class="clickable-row"
      @update:sort-by="table.setSortBy"
      @click:row="handleRowClick"
    >
      <!-- Integrated Search Toolbar -->
      <template #toolbar>
        <AppTableToolbar
          v-model:search-query="searchQuery"
          search-placeholder="Search PMID, DOI, title, or author..."
          :result-count="pagination.totalRecords"
          :show-result-count="!error"
          result-label="publications"
          :loading="loading"
          @search="table.commitSearch"
          @clear-search="table.commitSearch('')"
        />
      </template>

      <!-- Pagination controls above table -->
      <template #top>
        <AppPagination
          :current-count="publications.length"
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
          :current-count="publications.length"
          :current-page="pagination.currentPage"
          :page-size="pagination.pageSize"
          :total-pages="pagination.totalPages"
          :total-records="pagination.totalRecords"
          :items-per-page-options="ITEMS_PER_PAGE_OPTIONS"
          @go-to-page="table.goToPage"
          @update:page-size="table.setPageSize"
        />
      </template>

      <!-- Render PMID as internal navigation chip (links to our detail page) -->
      <!-- Clamp to 2 lines (full title on hover) so every row has the same height -->
      <template #item.title="{ item }">
        <span class="pub-title" :title="item.title">{{ item.title }}</span>
      </template>

      <template #item.pmid="{ item }">
        <v-chip
          v-if="item.pmid"
          :to="`/publications/${extractPmidNumber(item.pmid)}`"
          color="orange-lighten-3"
          size="x-small"
          variant="flat"
        >
          <v-icon start size="x-small">mdi-book-open-variant</v-icon>
          {{ item.pmid }}
        </v-chip>
        <span v-else class="text-body-2 text-medium-emphasis">-</span>
      </template>

      <!-- External links column with PubMed and DOI icons -->
      <template #item.external_links="{ item }">
        <div class="d-flex align-center ga-1">
          <!-- PubMed external link -->
          <v-tooltip
            v-if="item.pmid"
            location="top"
            text="View on PubMed"
            aria-label="View on PubMed"
          >
            <template #activator="{ props }">
              <v-btn
                v-bind="props"
                :href="`https://pubmed.ncbi.nlm.nih.gov/${extractPmidNumber(item.pmid)}`"
                target="_blank"
                rel="noopener noreferrer"
                icon
                size="x-small"
                variant="text"
                color="orange-darken-2"
                aria-label="View on PubMed"
              >
                <v-icon size="small">mdi-book-open-variant</v-icon>
              </v-btn>
            </template>
          </v-tooltip>
          <!-- DOI external link -->
          <v-tooltip v-if="item.doi" location="top" text="View DOI" aria-label="View DOI">
            <template #activator="{ props }">
              <v-btn
                v-bind="props"
                :href="`https://doi.org/${item.doi}`"
                target="_blank"
                rel="noopener noreferrer"
                icon
                size="x-small"
                variant="text"
                color="blue-darken-2"
                aria-label="View DOI"
              >
                <v-icon size="small">mdi-link-variant</v-icon>
              </v-btn>
            </template>
          </v-tooltip>
          <span v-if="!item.pmid && !item.doi" class="text-body-2 text-medium-emphasis">-</span>
        </div>
      </template>

      <!-- Render phenopacket count as clickable chip -->
      <template #item.phenopacket_count="{ item }">
        <v-chip
          color="green-lighten-3"
          size="x-small"
          variant="flat"
          :to="`/publications/${extractPmidNumber(item.pmid)}`"
          link
        >
          <v-icon start size="x-small">mdi-account-multiple</v-icon>
          {{ item.phenopacket_count }}
        </v-chip>
      </template>

      <!-- Format date -->
      <template #item.first_added="{ item }">
        <span class="text-body-2">{{ formatDate(item.first_added) }}</span>
      </template>

      <template #no-data>
        <span v-if="error" class="text-body-2 text-medium-emphasis">
          Publications could not be loaded.
        </span>
        <v-alert v-else type="info" variant="tonal" density="compact">
          No publications found. Publications are extracted from phenopacket metadata.
        </v-alert>
      </template>
    </AppDataTable>

    <!-- Mobile: dedicated title-led card list (avoids crushed 300px title column) -->
    <div v-else class="pub-mobile">
      <v-card variant="outlined" rounded="lg" class="pub-mobile__shell">
        <!-- Title bar mirrors the desktop AppDataTable heading -->
        <v-toolbar color="primary" density="comfortable" flat>
          <v-toolbar-title class="text-subtitle-1 font-weight-medium">
            Publications Registry
          </v-toolbar-title>
        </v-toolbar>

        <!-- Search toolbar (reused) -->
        <AppTableToolbar
          v-model:search-query="searchQuery"
          search-placeholder="Search PMID, DOI, title, or author..."
          :result-count="pagination.totalRecords"
          :show-result-count="!error"
          result-label="publications"
          :loading="loading"
          @search="table.commitSearch"
          @clear-search="table.commitSearch('')"
        />

        <!-- Card list — fixed-height container reserved during load to slash CLS -->
        <div class="pub-mobile__list pa-3">
          <!-- Skeletons while loading (height-matched to real cards) -->
          <template v-if="loading">
            <v-skeleton-loader
              v-for="n in pagination.pageSize"
              :key="`pub-skeleton-${n}`"
              type="article, actions"
              class="pub-card pub-card--skeleton mb-2"
            />
          </template>

          <!-- Empty state -->
          <v-alert
            v-else-if="publications.length === 0 && !error"
            type="info"
            variant="tonal"
            density="compact"
          >
            No publications found. Publications are extracted from phenopacket metadata.
          </v-alert>

          <!-- Publication cards -->
          <template v-else>
            <v-card
              v-for="item in publications"
              :key="extractPmidNumber(item.pmid) || item.title"
              :to="item.pmid ? `/publications/${extractPmidNumber(item.pmid)}` : undefined"
              variant="outlined"
              rounded="lg"
              class="pub-card mb-2"
            >
              <div class="pa-3">
                <!-- Title heading: line-clamped to 3 lines, left-aligned -->
                <div class="pub-card__title">{{ item.title || 'Untitled publication' }}</div>

                <!-- Meta row: PMID chip + individuals chip + date -->
                <div class="d-flex flex-wrap align-center ga-2 mt-2">
                  <v-chip
                    v-if="item.pmid"
                    color="orange-lighten-3"
                    size="small"
                    variant="flat"
                    label
                  >
                    <v-icon start size="x-small">mdi-book-open-variant</v-icon>
                    {{ item.pmid }}
                  </v-chip>
                  <v-chip color="green-lighten-3" size="small" variant="flat" label>
                    <v-icon start size="x-small">mdi-account-multiple</v-icon>
                    {{ item.phenopacket_count }}
                  </v-chip>
                  <span class="text-caption text-medium-emphasis">
                    {{ formatDate(item.first_added) }}
                  </span>
                </div>

                <!-- Authors -->
                <div v-if="item.authors" class="pub-card__authors text-body-2 mt-2">
                  {{ item.authors }}
                </div>

                <!-- Actions row: external links as labelled ≥44px buttons -->
                <div v-if="item.pmid || item.doi" class="d-flex flex-wrap ga-2 mt-3" @click.stop>
                  <v-btn
                    v-if="item.pmid"
                    :href="`https://pubmed.ncbi.nlm.nih.gov/${extractPmidNumber(item.pmid)}`"
                    target="_blank"
                    rel="noopener noreferrer"
                    variant="tonal"
                    color="orange-darken-2"
                    size="default"
                    class="pub-card__action"
                    prepend-icon="mdi-book-open-variant"
                    aria-label="View on PubMed"
                    @click.stop
                  >
                    PubMed
                  </v-btn>
                  <v-btn
                    v-if="item.doi"
                    :href="`https://doi.org/${item.doi}`"
                    target="_blank"
                    rel="noopener noreferrer"
                    variant="tonal"
                    color="blue-darken-2"
                    size="default"
                    class="pub-card__action"
                    prepend-icon="mdi-link-variant"
                    aria-label="View DOI"
                    @click.stop
                  >
                    DOI
                  </v-btn>
                </div>
              </div>
            </v-card>
          </template>
        </div>

        <!-- Pagination (reused, responsive) -->
        <AppPagination
          :current-count="publications.length"
          :current-page="pagination.currentPage"
          :page-size="pagination.pageSize"
          :total-pages="pagination.totalPages"
          :total-records="pagination.totalRecords"
          :items-per-page-options="ITEMS_PER_PAGE_OPTIONS"
          @go-to-page="table.goToPage"
          @update:page-size="table.setPageSize"
        />
      </v-card>
    </div>
  </v-container>
</template>

<script setup>
import { useRouter } from 'vue-router';
import { getPublications } from '@/api';
import { extractPaginationMeta } from '@/utils/pagination';
import { useServerTable } from '@/composables/useServerTable';
import { useTableUrlState } from '@/composables/useTableUrlState';
import AppDataTable from '@/components/common/AppDataTable.vue';
import AppTableToolbar from '@/components/common/AppTableToolbar.vue';
import AppPagination from '@/components/common/AppPagination.vue';
import LoadErrorAlert from '@/components/common/LoadErrorAlert.vue';

defineOptions({ name: 'Publications' });

const DEFAULT_SORT = '-phenopacket_count';
const ITEMS_PER_PAGE_OPTIONS = [10, 20, 50, 100];
// All sortable columns are sorted by the server; the keys are the API's sort fields.
const HEADERS = [
  { title: 'PMID', value: 'pmid', sortable: true, width: '140px' },
  { title: 'Title', value: 'title', sortable: true, width: '300px' },
  { title: 'Authors', value: 'authors', sortable: false, width: '180px' },
  {
    title: 'Individuals',
    value: 'phenopacket_count',
    sortable: true,
    width: '100px',
    align: 'center',
  },
  { title: 'First Added', value: 'first_added', sortable: true, width: '120px' },
  { title: 'Links', value: 'external_links', sortable: false, width: '80px', align: 'center' },
];

const router = useRouter();
const urlState = useTableUrlState({ defaultPageSize: 10, defaultSort: DEFAULT_SORT });

const table = useServerTable({
  urlState,
  fetchPage,
  headers: HEADERS,
  defaultSort: DEFAULT_SORT,
  label: 'publications',
});
const { rows: publications, loading, error, pagination, searchQuery, sortBy } = table;

async function fetchPage({ page, pageSize, sort, search }) {
  const response = await getPublications({
    'page[number]': page,
    'page[size]': pageSize,
    sort,
    ...(search && { q: search }),
  });
  return { rows: response.data?.data || [], meta: extractPaginationMeta(response) };
}

function formatDate(dateString) {
  if (!dateString) return '-';
  return new Date(dateString).toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });
}

/** Numeric part of "PMID:12345678" or "12345678". */
function extractPmidNumber(pmid) {
  return pmid ? String(pmid).replace('PMID:', '') : '';
}

function handleRowClick(event, { item }) {
  if (item?.pmid) router.push(`/publications/${extractPmidNumber(item.pmid)}`);
}
</script>

<style scoped>
.pub-title {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
  min-height: 2lh;
}

/* Clickable row styling for publication navigation */
:deep(.clickable-row) {
  cursor: pointer;
  transition: background-color 0.15s ease;
}

:deep(.clickable-row:hover) {
  background-color: rgba(var(--v-theme-primary), 0.08) !important;
}

/* Mobile title-led card list */
.pub-mobile__shell {
  overflow: hidden;
}

/* Reserve vertical space during load so cards do not shift content in (low CLS) */
.pub-mobile__list {
  min-height: 320px;
}

.pub-card {
  /* Stable floor keeps row height predictable before/after data arrives */
  min-height: 132px;
}

.pub-card--skeleton {
  /* Match the real card footprint so swapping skeleton → card does not jump */
  min-height: 132px;
}

/* Title heading: full-width, left-aligned, clamped to 3 lines */
.pub-card__title {
  font-size: 1rem;
  font-weight: 600;
  line-height: 1.35;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

/* Authors: clamp to two lines to keep card heights tidy */
.pub-card__authors {
  color: rgba(var(--v-theme-on-surface), 0.7);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

/* External-link buttons keep a ≥44px touch target on mobile */
.pub-card__action {
  min-height: 44px;
}
</style>
