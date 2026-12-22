<!-- src/views/AggregationsDashboard.vue -->
<template>
  <v-container fluid>
    <div class="d-flex align-center justify-space-between mb-3 flex-wrap ga-2">
      <h1 class="text-h5 font-weight-bold text-primary mb-0">Aggregations</h1>
      <SavedFiltersMenu
        scope-key="aggregations"
        :current-filters="currentFilterState"
        @apply="onApplyPreset"
      />
    </div>
    <v-alert
      v-if="pageError"
      type="error"
      variant="tonal"
      class="mb-3"
      data-testid="aggregations-page-error"
    >
      <v-alert-title>Unable to load aggregations</v-alert-title>
      {{ pageError }}
    </v-alert>
    <v-row>
      <v-col cols="12">
        <v-sheet outlined>
          <v-card>
            <!-- Mobile: reserve the scroll arrows up front; added after measuring they shift the tabs -->
            <v-tabs
              v-model="activeTabLabel"
              bg-color="primary"
              :show-arrows="$vuetify.display.smAndDown ? 'always' : true"
            >
              <v-tab v-for="tabDef in AGGREGATION_TABS" :key="tabDef.slug" :value="tabDef.label">
                {{ tabDef.label }}
              </v-tab>
            </v-tabs>
            <v-card-text>
              <v-tabs-window v-model="activeTabLabel">
                <!-- Donut Chart Tab -->
                <v-tabs-window-item
                  value="Donut Chart"
                  :transition="false"
                  :reverse-transition="false"
                >
                  <v-row class="pa-3">
                    <v-col
                      cols="12"
                      :sm="isVariantAggregation ? 6 : 12"
                      :md="isVariantAggregation ? 4 : 6"
                    >
                      <v-select
                        v-model="category"
                        :items="donutCategories"
                        item-title="label"
                        item-value="label"
                        label="Category"
                      />
                    </v-col>
                    <v-col
                      cols="12"
                      :sm="isVariantAggregation ? 6 : 12"
                      :md="isVariantAggregation ? 4 : 6"
                    >
                      <v-select
                        v-model="aggregation"
                        :items="selectedAggregations"
                        item-title="label"
                        item-value="value"
                        label="Aggregation"
                      />
                    </v-col>
                    <v-col v-if="isVariantAggregation" cols="12" sm="6" md="4">
                      <v-select
                        v-model="countMode"
                        :items="countModeOptions"
                        item-title="label"
                        item-value="value"
                        label="Count Mode"
                        hint="'All' counts variant instances (e.g., 864), 'Unique' counts distinct variants"
                        persistent-hint
                      />
                    </v-col>
                  </v-row>
                  <div
                    ref="donutContainer"
                    class="chart-measure"
                    :class="{ 'chart-stale': donut.loading.value && donut.data.value }"
                  >
                    <DonutChart
                      v-if="!donut.error.value"
                      :chart-data="donut.data.value ?? {}"
                      :color-map="donut.data.value?.color_map ?? null"
                      :chart-name="
                        donut.data.value ? `Donut chart: ${donut.data.value.title}` : 'Donut chart'
                      "
                      :width="donutSize.width.value"
                      :height="donutSize.height.value"
                    />
                  </div>
                </v-tabs-window-item>

                <!-- Stacked Bar Chart Tab -->
                <v-tabs-window-item
                  value="Stacked Bar Chart"
                  :transition="false"
                  :reverse-transition="false"
                >
                  <v-row class="pa-3">
                    <v-col cols="12" md="6">
                      <v-select
                        v-model="displayLimitValue"
                        :items="displayLimitOptions"
                        item-title="label"
                        item-value="value"
                        label="Number of Features to Display"
                      />
                    </v-col>
                  </v-row>

                  <!-- Summary Statistics Panel -->
                  <!-- Always rendered (dashes while loading) so the chart below does not jump -->
                  <v-row class="pa-3 pt-0">
                    <v-col cols="12">
                      <v-card outlined>
                        <v-card-title class="text-subtitle-1 py-2 bg-blue-lighten-5">
                          <v-icon left color="primary" size="small"> mdi-chart-box </v-icon>
                          Summary Statistics
                        </v-card-title>
                        <v-card-text class="pa-3">
                          <v-row density="comfortable">
                            <v-col cols="6" sm="3">
                              <div class="text-caption text-grey">Total Features</div>
                              <div class="text-h6">{{ stackedBarStats?.totalFeatures ?? '—' }}</div>
                            </v-col>
                            <v-col cols="6" sm="3">
                              <div class="text-caption text-grey">Most Common</div>
                              <div class="text-body-2">
                                {{ stackedBarStats?.mostCommon.label ?? '—' }}
                              </div>
                              <div class="text-caption">
                                {{ stackedBarStats?.mostCommon.penetrance ?? '—' }}% penetrance
                              </div>
                            </v-col>
                            <v-col cols="6" sm="3">
                              <div class="text-caption text-grey">Avg. Penetrance</div>
                              <div class="text-h6">
                                {{ stackedBarStats?.avgPenetrance ?? '—' }}%
                              </div>
                              <div class="text-caption">(when reported)</div>
                            </v-col>
                            <v-col cols="6" sm="3">
                              <div class="text-caption text-grey">Data Completeness</div>
                              <div class="text-h6">
                                {{ stackedBarStats?.reportingRate ?? '—' }}%
                              </div>
                              <div class="text-caption">reporting rate</div>
                            </v-col>
                          </v-row>
                        </v-card-text>
                      </v-card>
                    </v-col>
                  </v-row>

                  <div ref="stackedBarContainer" class="chart-measure chart-scroll">
                    <StackedBarChart
                      :chart-data="stackedBar.data.value?.features ?? null"
                      :ckd-summary="stackedBar.data.value?.ckdSummary ?? null"
                      :display-limit="displayLimitValue"
                      :width="stackedBarSize.width.value"
                      :height="stackedBarSize.height.value"
                    />
                  </div>
                </v-tabs-window-item>

                <!-- Publications Timeline Tab -->
                <v-tabs-window-item
                  value="Publications Timeline"
                  :transition="false"
                  :reverse-transition="false"
                >
                  <PublicationsTimelineChart v-model:mode="timelineMode" />
                </v-tabs-window-item>

                <!-- Variant Comparison Tab -->
                <v-tabs-window-item
                  value="Variant Comparison"
                  :transition="false"
                  :reverse-transition="false"
                >
                  <v-row class="pa-3">
                    <v-col cols="12" md="4">
                      <v-select
                        v-model="comparison"
                        :items="comparisonTypes"
                        item-title="label"
                        item-value="value"
                        label="Comparison Type"
                      />
                    </v-col>
                    <v-col cols="12" md="4">
                      <v-select
                        v-model="organSystem"
                        :items="organSystemOptions"
                        item-title="label"
                        item-value="value"
                        label="Organ System"
                        hint="Filter phenotypes by affected organ system"
                        persistent-hint
                      />
                    </v-col>
                    <v-col cols="12" md="4">
                      <v-select
                        v-model="sortBy"
                        :items="sortByOptions"
                        item-title="label"
                        item-value="value"
                        label="Sort By"
                      />
                    </v-col>
                  </v-row>

                  <!-- Loading indicator -->
                  <v-row
                    v-if="comparisonRequest.loading.value"
                    class="pa-3 tab-loading reveal-delayed"
                  >
                    <v-col cols="12" class="text-center">
                      <v-progress-circular indeterminate color="primary" />
                      <p class="mt-2">Loading comparison data...</p>
                    </v-col>
                  </v-row>

                  <!-- Error message -->
                  <v-row v-else-if="comparisonRequest.error.value" class="pa-3">
                    <v-col cols="12">
                      <v-alert type="error" variant="tonal">
                        {{ comparisonErrorText }}
                      </v-alert>
                    </v-col>
                  </v-row>

                  <!-- Chart -->
                  <div
                    v-else-if="comparisonData"
                    ref="comparisonContainer"
                    class="chart-measure chart-scroll"
                  >
                    <VariantComparisonChart
                      :comparison-data="comparisonData"
                      :comparison-type="
                        comparisonData.metadata?.comparison_type ?? comparisonData.requested_type
                      "
                      :organ-system-filter="organSystem"
                      :width="comparisonSize.width.value"
                      :height="comparisonSize.height.value"
                    />
                  </div>
                </v-tabs-window-item>

                <!-- Survival Curves Tab -->
                <v-tabs-window-item
                  value="Survival Curves"
                  :transition="false"
                  :reverse-transition="false"
                >
                  <v-row class="pa-3">
                    <v-col cols="12" md="6">
                      <v-select
                        v-model="survivalComparison"
                        :items="survivalComparisonTypes"
                        item-title="label"
                        item-value="value"
                        label="Comparison Type"
                        hint="Choose how to group patients for survival analysis"
                        persistent-hint
                      >
                        <template #item="{ props, item }">
                          <v-list-item v-bind="props">
                            <v-list-item-subtitle>
                              {{ item.raw.description }}
                            </v-list-item-subtitle>
                          </v-list-item>
                        </template>
                      </v-select>
                    </v-col>
                    <v-col cols="12" md="6">
                      <v-select
                        v-model="survivalEndpoint"
                        :items="survivalEndpointOptions"
                        item-title="label"
                        item-value="value"
                        label="Clinical Endpoint"
                        hint="Choose the clinical outcome to measure"
                        persistent-hint
                      >
                        <template #item="{ props, item }">
                          <v-list-item v-bind="props">
                            <v-list-item-subtitle>
                              {{ item.raw.description }}
                            </v-list-item-subtitle>
                          </v-list-item>
                        </template>
                      </v-select>
                    </v-col>
                  </v-row>

                  <!-- Loading indicator -->
                  <v-row
                    v-if="survivalRequest.loading.value"
                    class="pa-3 tab-loading reveal-delayed"
                  >
                    <v-col cols="12" class="text-center">
                      <v-progress-circular indeterminate color="primary" />
                      <p class="mt-2">Loading survival data...</p>
                    </v-col>
                  </v-row>

                  <!-- Error message -->
                  <v-row v-else-if="survivalRequest.error.value" class="pa-3">
                    <v-col cols="12">
                      <v-alert type="error" variant="tonal">
                        {{ survivalErrorText }}
                      </v-alert>
                    </v-col>
                  </v-row>

                  <!-- Chart -->
                  <div
                    v-else-if="survivalData"
                    ref="survivalContainer"
                    class="chart-measure chart-scroll"
                  >
                    <KaplanMeierChart
                      :survival-data="survivalData"
                      :width="survivalSize.width.value"
                      :height="survivalSize.height.value"
                    />
                  </div>

                  <!-- Expandable Panels for Survival Data -->
                  <SurvivalDataPanels :survival-data="survivalData" />
                </v-tabs-window-item>

                <!-- DNA Distance Analysis Tab -->
                <v-tabs-window-item
                  value="DNA Distance Analysis"
                  :transition="false"
                  :reverse-transition="false"
                >
                  <DNADistanceAnalysis :width="1200" :height="450" />
                </v-tabs-window-item>
              </v-tabs-window>
            </v-card-text>
          </v-card>
        </v-sheet>
      </v-col>
    </v-row>
  </v-container>
</template>

<script setup>
import { ref, computed, watch, onBeforeUnmount, onMounted, nextTick } from 'vue';
import DonutChart from '@/components/analyses/DonutChart.vue';
import StackedBarChart from '@/components/analyses/StackedBarChart.vue';
import PublicationsTimelineChart from '@/components/analyses/PublicationsTimelineChart.vue';
import VariantComparisonChart from '@/components/analyses/VariantComparisonChart.vue';
import KaplanMeierChart from '@/components/analyses/KaplanMeierChart.vue';
import DNADistanceAnalysis from '@/components/analyses/DNADistanceAnalysis.vue';
import SurvivalDataPanels from '@/components/analyses/SurvivalDataPanels.vue';
import SavedFiltersMenu from '@/components/common/SavedFiltersMenu.vue';
import * as API from '@/api';
import { useKeyedRequest } from '@/composables/useKeyedRequest';
import { formatErrorDetail } from '@/utils/apiError';
import { useUrlState } from '@/composables/useUrlState';
import { useResponsiveChartWidth } from '@/composables/useResponsiveChartWidth';
import {
  AGGREGATION_TABS,
  DEFAULT_TAB,
  getTabLabel,
  getTabSlug,
  AGGREGATION_COLOR_MAPS,
  DONUT_CATEGORIES,
  COUNT_MODE_OPTIONS,
  DISPLAY_LIMIT_OPTIONS,
  COMPARISON_TYPES,
  SORT_BY_OPTIONS,
  ORGAN_SYSTEM_OPTIONS,
  SURVIVAL_COMPARISON_TYPES,
  SURVIVAL_ENDPOINT_OPTIONS,
  formatLabel,
  calculateStackedBarStats,
  combineCkdFeatures,
  resolveDonutSelection,
} from '@/utils/aggregationConfig';

// URL State Schema - defines all URL-synced parameters with their defaults
const URL_STATE_DEFAULTS = {
  // Tab selection
  tab: DEFAULT_TAB,
  // Donut chart options
  category: 'Phenopackets',
  aggregation: 'getSexDistribution',
  countMode: 'all',
  // Stacked bar options
  displayLimit: 20,
  // Publications timeline options
  timelineMode: 'cumulative',
  // Variant comparison options
  comparison: 'truncating_vs_non_truncating',
  organSystem: 'all',
  sortBy: 'p_value',
  // Survival options
  survivalComparison: 'variant_type',
  survivalEndpoint: 'ckd_stage_3_plus',
};

// The only API calls the `aggregation` URL parameter can select.
const DONUT_LOADERS = {
  getSexDistribution: () => API.getSexDistribution(),
  getAgeOfOnsetAggregation: () => API.getAgeOfOnsetAggregation(),
  getKidneyStages: () => API.getKidneyStages(),
  getVariantPathogenicity: (params) => API.getVariantPathogenicity(params),
  getVariantTypes: (params) => API.getVariantTypes(params),
  getPublicationTypes: () => API.getPublicationTypes(),
};

// Define which parameters belong to which tab (for cleanup on tab switch)
const TAB_SPECIFIC_PARAMS = {
  donut: ['category', 'aggregation', 'countMode'],
  'stacked-bar': ['displayLimit'],
  publications: ['timelineMode'],
  'variant-comparison': ['comparison', 'organSystem', 'sortBy'],
  survival: ['survivalComparison', 'survivalEndpoint'],
  'dna-distance': [],
};

// Build schema from defaults
const urlStateSchema = {
  tab: { default: URL_STATE_DEFAULTS.tab, type: 'string' },
  category: { default: URL_STATE_DEFAULTS.category, type: 'string' },
  aggregation: { default: URL_STATE_DEFAULTS.aggregation, type: 'string' },
  countMode: { default: URL_STATE_DEFAULTS.countMode, type: 'string' },
  displayLimit: { default: URL_STATE_DEFAULTS.displayLimit, type: 'number' },
  timelineMode: { default: URL_STATE_DEFAULTS.timelineMode, type: 'string' },
  comparison: { default: URL_STATE_DEFAULTS.comparison, type: 'string' },
  organSystem: { default: URL_STATE_DEFAULTS.organSystem, type: 'string' },
  sortBy: { default: URL_STATE_DEFAULTS.sortBy, type: 'string' },
  survivalComparison: { default: URL_STATE_DEFAULTS.survivalComparison, type: 'string' },
  survivalEndpoint: { default: URL_STATE_DEFAULTS.survivalEndpoint, type: 'string' },
};

// Initialize URL state with schema
const {
  tab,
  category,
  aggregation,
  countMode,
  displayLimit,
  timelineMode,
  comparison,
  organSystem,
  sortBy,
  survivalComparison,
  survivalEndpoint,
} = useUrlState(urlStateSchema);

// Computed property to convert between URL slug and v-tabs label value
const activeTabLabel = computed({
  get: () => getTabLabel(tab.value),
  set: (label) => {
    tab.value = getTabSlug(label);
  },
});

// Alias for display limit (used in template)
const displayLimitValue = computed({
  get: () => displayLimit.value,
  set: (val) => {
    displayLimit.value = val;
  },
});

// Filter state object for presets and URL sync
const currentFilterState = computed(() => {
  const currentTab = tab.value || URL_STATE_DEFAULTS.tab;
  const state = { tab: currentTab };

  if (category.value && category.value !== URL_STATE_DEFAULTS.category) {
    state.category = category.value;
  } else if (currentTab === 'donut') {
    state.category = category.value;
  }

  if (aggregation.value && aggregation.value !== URL_STATE_DEFAULTS.aggregation) {
    state.aggregation = aggregation.value;
  } else if (currentTab === 'donut') {
    state.aggregation = aggregation.value;
  }

  if (countMode.value && countMode.value !== URL_STATE_DEFAULTS.countMode) {
    state.countMode = countMode.value;
  } else if (currentTab === 'donut') {
    state.countMode = countMode.value;
  }

  if (displayLimit.value && displayLimit.value !== URL_STATE_DEFAULTS.displayLimit) {
    state.displayLimit = displayLimit.value;
  } else if (currentTab === 'stacked-bar') {
    state.displayLimit = displayLimit.value;
  }

  if (timelineMode.value && timelineMode.value !== URL_STATE_DEFAULTS.timelineMode) {
    state.timelineMode = timelineMode.value;
  } else if (currentTab === 'publications') {
    state.timelineMode = timelineMode.value;
  }

  if (comparison.value && comparison.value !== URL_STATE_DEFAULTS.comparison) {
    state.comparison = comparison.value;
  } else if (currentTab === 'variant-comparison') {
    state.comparison = comparison.value;
  }

  if (organSystem.value && organSystem.value !== URL_STATE_DEFAULTS.organSystem) {
    state.organSystem = organSystem.value;
  } else if (currentTab === 'variant-comparison') {
    state.organSystem = organSystem.value;
  }

  if (sortBy.value && sortBy.value !== URL_STATE_DEFAULTS.sortBy) {
    state.sortBy = sortBy.value;
  } else if (currentTab === 'variant-comparison') {
    state.sortBy = sortBy.value;
  }

  if (
    survivalComparison.value &&
    survivalComparison.value !== URL_STATE_DEFAULTS.survivalComparison
  ) {
    state.survivalComparison = survivalComparison.value;
  } else if (currentTab === 'survival') {
    state.survivalComparison = survivalComparison.value;
  }

  if (survivalEndpoint.value && survivalEndpoint.value !== URL_STATE_DEFAULTS.survivalEndpoint) {
    state.survivalEndpoint = survivalEndpoint.value;
  } else if (currentTab === 'survival') {
    state.survivalEndpoint = survivalEndpoint.value;
  }

  return state;
});

function onApplyPreset(presetFilters) {
  if (!presetFilters || typeof presetFilters !== 'object') return;
  if (presetFilters.tab !== undefined) tab.value = presetFilters.tab;
  if (presetFilters.category !== undefined) category.value = presetFilters.category;
  if (presetFilters.aggregation !== undefined) aggregation.value = presetFilters.aggregation;
  if (presetFilters.countMode !== undefined) countMode.value = presetFilters.countMode;
  if (presetFilters.displayLimit !== undefined) {
    displayLimit.value = Number(presetFilters.displayLimit);
  }
  if (presetFilters.timelineMode !== undefined) {
    timelineMode.value = presetFilters.timelineMode;
  }
  if (presetFilters.comparison !== undefined) comparison.value = presetFilters.comparison;
  if (presetFilters.organSystem !== undefined) organSystem.value = presetFilters.organSystem;
  if (presetFilters.sortBy !== undefined) sortBy.value = presetFilters.sortBy;
  if (presetFilters.survivalComparison !== undefined) {
    survivalComparison.value = presetFilters.survivalComparison;
  }
  if (presetFilters.survivalEndpoint !== undefined) {
    survivalEndpoint.value = presetFilters.survivalEndpoint;
  }
}

// Static configuration
const donutCategories = DONUT_CATEGORIES;
const countModeOptions = COUNT_MODE_OPTIONS;
const comparisonTypes = COMPARISON_TYPES;
const sortByOptions = SORT_BY_OPTIONS;
const organSystemOptions = ORGAN_SYSTEM_OPTIONS;
const survivalComparisonTypes = SURVIVAL_COMPARISON_TYPES;
const survivalEndpointOptions = SURVIVAL_ENDPOINT_OPTIONS;

// Requests. Each one follows its own parameters while its tab is open; see
// useKeyedRequest for how stale responses and hidden tabs are handled.
const isTab = (slug) => computed(() => getTabSlug(activeTabLabel.value) === slug);

const donutSelection = computed(() => resolveDonutSelection(category.value, aggregation.value));

const donut = useKeyedRequest({
  key: computed(() => {
    const agg = donutSelection.value.aggregation;
    return `${agg.value}|${agg.supportsCountMode ? countMode.value : ''}`;
  }),
  active: isTab('donut'),
  load: loadDonut,
});

// Data is null until loaded: the chart reserves its box instead of saying "No data".
const stackedBar = useKeyedRequest({
  key: ref('all'),
  active: isTab('stacked-bar'),
  load: loadStackedBar,
});

const comparisonRequest = useKeyedRequest({
  key: computed(() => `${comparison.value}|${sortBy.value}`),
  active: isTab('variant-comparison'),
  load: loadComparison,
});
const comparisonData = comparisonRequest.data;
const comparisonErrorText = computed(() =>
  errorText(comparisonRequest.error.value, 'Failed to load comparison data. Please try again.')
);

const survivalRequest = useKeyedRequest({
  key: computed(() => `${survivalComparison.value}|${survivalEndpoint.value}`),
  active: isTab('survival'),
  load: loadSurvival,
});
const survivalData = survivalRequest.data;
const survivalErrorText = computed(() =>
  errorText(survivalRequest.error.value, 'Failed to load survival data. Please try again.')
);

// Banner for the open tab only: a failed background preload is retried when its
// tab is opened, and the banner goes away once a request succeeds.
const pageError = computed(() => {
  const sources = {
    donut: ['Aggregation chart data', donut],
    'stacked-bar': ['Phenotypic features data', stackedBar],
    'variant-comparison': ['Variant comparison data', comparisonRequest],
    survival: ['Survival data', survivalRequest],
  };
  const [label, request] = sources[getTabSlug(activeTabLabel.value)] ?? [];
  return request?.error.value ? `${label} unavailable: ${request.error.value.message}` : null;
});

// Responsive chart sizing. Each chart sits in a measured container so its D3
// SVG fills the available width on mobile and is capped on desktop. The width
// prop is read via `<size>.width.value` in the template (refs, not unwrapped).
const donutContainer = ref(null);
const stackedBarContainer = ref(null);
const comparisonContainer = ref(null);
const survivalContainer = ref(null);

// Per-chart caps mirror the previous fixed desktop sizes so desktop is unchanged.
const donutSize = useResponsiveChartWidth(donutContainer, { maxWidth: 600, aspect: 0.83 });
// minWidth/minHeight floors keep the coordinate system larger than each chart's
// fixed inner margins (else d3 produces negative bar/axis dimensions on phones);
// the SVG still scales down to the container via viewBox + width:100%.
const stackedBarSize = useResponsiveChartWidth(stackedBarContainer, {
  maxWidth: 1200,
  minWidth: 760, // horiz margins = left300 + right150 = 450
  aspect: 0.67,
  maxHeight: 800,
});
const comparisonSize = useResponsiveChartWidth(comparisonContainer, {
  maxWidth: 1200,
  minWidth: 760,
  aspect: 0.5,
  minHeight: 560, // vert margins = top120 + bottom220 = 340
  maxHeight: 600,
});
const survivalSize = useResponsiveChartWidth(survivalContainer, {
  maxWidth: 1200,
  minWidth: 760,
  aspect: 0.58,
  maxHeight: 700,
});

// Computed properties
const selectedAggregations = computed(() => donutSelection.value.category.aggregations);

const isVariantAggregation = computed(
  () => donutSelection.value.aggregation.supportsCountMode ?? false
);

// Same rows as the chart, so "Most Common" can name the combined CKD bar.
const stackedBarFeatures = computed(() =>
  combineCkdFeatures(
    stackedBar.data.value?.features ?? [],
    stackedBar.data.value?.ckdSummary ?? null
  )
);

const displayLimitOptions = computed(() => {
  const totalFeatures = stackedBarFeatures.value.length;
  return DISPLAY_LIMIT_OPTIONS.filter((option) => {
    if (option.threshold === 0) return true;
    return totalFeatures > option.threshold;
  });
});

const stackedBarStats = computed(() => calculateStackedBarStats(stackedBarFeatures.value));

// Loaders
function errorText(error, fallback) {
  return formatErrorDetail(error?.response?.data?.detail) || fallback;
}

async function loadDonut() {
  const { aggregation: agg } = donutSelection.value;
  const params = agg.supportsCountMode ? { count_mode: countMode.value } : {};
  try {
    const { data } = await DONUT_LOADERS[agg.value](params);
    const items = data ?? [];
    const colors = AGGREGATION_COLOR_MAPS[agg.value];
    return {
      title: agg.label,
      // Keyed like the slices, which show formatted labels.
      color_map: colors
        ? Object.fromEntries(Object.entries(colors).map(([k, color]) => [formatLabel(k), color]))
        : null,
      total_count: items.reduce((sum, item) => sum + (item.count ?? 0), 0),
      grouped_counts: items.map((item) => ({
        _id: formatLabel(item.label),
        count: item.count ?? 0,
      })),
    };
  } catch (error) {
    window.logService.error('Error fetching donut chart data', { error: error.message });
    throw error;
  }
}

async function loadStackedBar() {
  const [features, ckdSummary] = await Promise.all([loadFeatures(), loadCkdSummary()]);
  return { features, ckdSummary };
}

async function loadFeatures() {
  try {
    return (await API.getPhenotypicFeaturesAggregation()).data ?? [];
  } catch (error) {
    window.logService.error('Error fetching stacked bar chart data', { error: error.message });
    throw error;
  }
}

/** Null on failure: the chart then shows the CKD terms separately and says so. */
async function loadCkdSummary() {
  try {
    const { data } = await API.getCkdSummary();
    const complete = ['present', 'absent', 'not_reported'].every((k) =>
      Number.isInteger(data?.[k])
    );
    return complete ? data : null;
  } catch (error) {
    window.logService.warn('CKD summary unavailable', { error: error.message });
    return null;
  }
}

async function loadComparison() {
  const requestedType = comparison.value;
  try {
    const { data } = await API.compareVariantTypes({
      comparison: requestedType,
      limit: 100,
      min_prevalence: 0,
      // Only people with the phenotype recorded count; the chart says so.
      reporting_mode: 'reported_only',
      sort_by: sortBy.value,
    });
    // Bar labels depend on the comparison, so keep it with its data.
    return { ...data, requested_type: requestedType };
  } catch (error) {
    window.logService.error('Error fetching variant comparison data', { error: error.message });
    throw error;
  }
}

async function loadSurvival() {
  try {
    const { data } = await API.getSurvivalData({
      comparison: survivalComparison.value,
      endpoint: survivalEndpoint.value,
    });
    return data;
  } catch (error) {
    window.logService.error('Error fetching survival data', { error: error.message });
    throw error;
  }
}

// Watchers

// Keep the selectors and the URL on a combination that exists.
watch(
  donutSelection,
  ({ category: cat, aggregation: agg }) => {
    category.value = cat.label;
    aggregation.value = agg.value;
  },
  { immediate: true }
);

watch(tab, (newTab, oldTab) => {
  // Reset parameters from other tabs to their defaults
  if (oldTab && oldTab !== newTab) {
    // Get all parameters that belong to the OLD tab
    const oldTabParams = TAB_SPECIFIC_PARAMS[oldTab] || [];

    // Create a map of all refs for easy access
    const urlRefs = {
      category,
      aggregation,
      countMode,
      displayLimit,
      timelineMode,
      comparison,
      organSystem,
      sortBy,
      survivalComparison,
      survivalEndpoint,
    };

    // Reset old tab's parameters to defaults
    oldTabParams.forEach((param) => {
      if (urlRefs[param]) {
        urlRefs[param].value = URL_STATE_DEFAULTS[param];
      }
    });
  }

  // A chart inside an inactive v-tabs-window-item measures 0 (display:none).
  // When its tab becomes visible, re-measure so the SVG gets the real width.
  remeasureActiveChart(newTab);
});

/**
 * Re-measure the chart container for the now-active tab. The window item only
 * gains layout width once it becomes visible, so we measure on the next tick
 * (and again after Vuetify's window transition) to capture the real width.
 */
function remeasureActiveChart(slug) {
  const sizeBySlug = {
    donut: donutSize,
    'stacked-bar': stackedBarSize,
    'variant-comparison': comparisonSize,
    survival: survivalSize,
  };
  const size = sizeBySlug[slug];
  if (!size) return;
  nextTick(() => {
    size.measure();
    // Vuetify's window transition (~300ms) finishes after nextTick; measure
    // again so a container that was still 0-width during the swap is updated.
    setTimeout(() => size.measure(), 350);
  });
}

// Lifecycle
let unmounted = false;
onBeforeUnmount(() => {
  unmounted = true;
});

onMounted(() => {
  // Load the other API-backed tabs once idle, so switching to them is instant.
  const whenIdle = window.requestIdleCallback || ((cb) => setTimeout(cb, 1000));
  whenIdle(() => {
    [donut, stackedBar, comparisonRequest, survivalRequest].forEach((request) => {
      if (!unmounted) request.ensure();
    });
  });

  // Measure the chart for whichever tab we land on (deep-link / refresh) so it
  // is sized correctly from the first paint, not just after a tab switch.
  remeasureActiveChart(tab.value);
});
</script>

<style scoped>
/* Hold roughly the chart's height while a tab loads, so the card does not
   grow from a spinner row to a full chart in view. */
.tab-loading {
  min-height: 560px;
  align-content: center;
}

/* Measured container for each responsive D3 chart. Full width so the
   ResizeObserver reads the real available width; overflow hidden so a chart
   can never force horizontal scroll on the page at narrow (mobile) widths. */
.chart-measure {
  width: 100%;
  max-width: 100%;
  overflow-x: hidden;
}

/* Still showing the previous selection while the new one loads. */
.chart-stale {
  opacity: 0.5;
}

/* Dense charts keep a readable size on phones and scroll sideways instead of
   shrinking their text to a few pixels. */
.chart-scroll {
  overflow-x: auto;
}
.chart-scroll :deep(svg) {
  min-width: 720px;
}
</style>
