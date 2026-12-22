<!-- src/views/Home.vue -->
<template>
  <div class="home-container">
    <!-- HERO SECTION -->
    <section class="hero-section py-6 px-4 mb-4">
      <v-container>
        <v-row justify="center" align="center">
          <v-col cols="12" md="10" lg="8" class="text-center">
            <h1 class="text-h3 font-weight-bold text-primary mb-2">HNF1B Database</h1>
            <p
              class="text-subtitle-1 text-medium-emphasis mb-6"
              style="max-width: 800px; margin: 0 auto"
            >
              The definitive resource for HNF1B gene variants and clinical phenotypes. Search 800+
              phenopackets with MODY5 and RCAD syndrome data from peer-reviewed publications.
            </p>

            <!-- Search Bar Integrated in Hero -->
            <div class="d-flex justify-center mb-6">
              <SearchCard />
            </div>
          </v-col>
        </v-row>

        <!-- STATS GRID (Stable Layout) -->
        <v-row justify="center">
          <v-col cols="12" md="10">
            <h2 class="text-h6 text-center text-medium-emphasis mb-4">Explore Clinical Data</h2>
            <v-row>
              <!-- Individuals -->
              <v-col cols="6" md="3">
                <router-link to="/phenopackets" class="stat-card-link">
                  <v-card
                    class="py-4 px-2 text-center h-100 stat-card stat-card--clickable"
                    variant="elevated"
                    elevation="2"
                    rounded="lg"
                  >
                    <v-icon color="primary" size="large" class="mb-2">mdi-account-group</v-icon>
                    <div class="text-h4 font-weight-bold text-primary mb-0">
                      <span v-if="!loadingStats">{{ displayStats.individuals }}</span>
                      <v-skeleton-loader v-else type="text" width="60" class="mx-auto" />
                    </div>
                    <div class="text-caption text-uppercase font-weight-bold text-medium-emphasis">
                      Individuals
                    </div>
                  </v-card>
                </router-link>
              </v-col>

              <!-- Variants -->
              <v-col cols="6" md="3">
                <router-link to="/variants" class="stat-card-link">
                  <v-card
                    class="py-4 px-2 text-center h-100 stat-card stat-card--clickable"
                    variant="elevated"
                    elevation="2"
                    rounded="lg"
                  >
                    <v-icon color="pink" size="large" class="mb-2">mdi-dna</v-icon>
                    <div class="text-h4 font-weight-bold text-pink mb-0">
                      <span v-if="!loadingStats">{{ displayStats.variants }}</span>
                      <v-skeleton-loader v-else type="text" width="60" class="mx-auto" />
                    </div>
                    <div class="text-caption text-uppercase font-weight-bold text-medium-emphasis">
                      Unique Variants
                    </div>
                  </v-card>
                </router-link>
              </v-col>

              <!-- Publications -->
              <v-col cols="6" md="3">
                <router-link to="/publications" class="stat-card-link">
                  <v-card
                    class="py-4 px-2 text-center h-100 stat-card stat-card--clickable"
                    variant="elevated"
                    elevation="2"
                    rounded="lg"
                  >
                    <v-icon color="cyan-darken-3" size="large" class="mb-2">
                      mdi-file-document-multiple
                    </v-icon>
                    <div class="text-h4 font-weight-bold text-cyan-darken-3 mb-0">
                      <span v-if="!loadingStats">{{ displayStats.publications }}</span>
                      <v-skeleton-loader v-else type="text" width="60" class="mx-auto" />
                    </div>
                    <div class="text-caption text-uppercase font-weight-bold text-medium-emphasis">
                      Publications
                    </div>
                  </v-card>
                </router-link>
              </v-col>

              <!-- Phenotypes (no link for now) -->
              <v-col cols="6" md="3">
                <v-card
                  class="py-4 px-2 text-center h-100 stat-card"
                  variant="elevated"
                  elevation="2"
                  rounded="lg"
                >
                  <v-icon color="orange-darken-4" size="large" class="mb-2">mdi-medical-bag</v-icon>
                  <div class="text-h4 font-weight-bold text-orange-darken-4 mb-0">
                    <span v-if="!loadingStats">{{ displayStats.total_reports }}</span>
                    <v-skeleton-loader v-else type="text" width="60" class="mx-auto" />
                  </div>
                  <div class="text-caption text-uppercase font-weight-bold text-medium-emphasis">
                    Phenotypes
                  </div>
                </v-card>
              </v-col>
            </v-row>
          </v-col>
        </v-row>
      </v-container>
    </section>

    <!-- ABOUT SECTION - SEO Content with improved UI -->
    <section class="about-section py-8 bg-grey-lighten-5">
      <v-container>
        <v-row justify="center" class="mb-6">
          <v-col cols="12" md="10" lg="8" class="text-center">
            <h2 class="text-h5 font-weight-medium text-high-emphasis mb-2">
              About the HNF1B Database
            </h2>
            <p class="text-body-2 text-high-emphasis" style="max-width: 600px; margin: 0 auto">
              The definitive resource for MODY5 and RCAD syndrome research
            </p>
          </v-col>
        </v-row>

        <!-- Feature Cards -->
        <v-row justify="center">
          <v-col cols="12" sm="6" lg="4">
            <v-card variant="flat" class="pa-4 h-100 feature-card">
              <div class="d-flex align-start">
                <v-avatar color="teal-lighten-4" size="48" class="mr-4 flex-shrink-0">
                  <v-icon color="primary">mdi-database-search</v-icon>
                </v-avatar>
                <div>
                  <h3 class="text-subtitle-1 font-weight-medium mb-1">Comprehensive Data</h3>
                  <p class="text-body-2 text-high-emphasis mb-0">
                    Clinical phenotypes using HPO terms, curated genetic variants with pathogenicity
                    classifications, and peer-reviewed publication references.
                  </p>
                </div>
              </div>
            </v-card>
          </v-col>

          <v-col cols="12" sm="6" lg="4">
            <v-card variant="flat" class="pa-4 h-100 feature-card">
              <div class="d-flex align-start">
                <v-avatar color="blue-lighten-4" size="48" class="mr-4 flex-shrink-0">
                  <v-icon color="blue-darken-2">mdi-swap-horizontal</v-icon>
                </v-avatar>
                <div>
                  <h3 class="text-subtitle-1 font-weight-medium mb-1">GA4GH Standard</h3>
                  <p class="text-body-2 text-high-emphasis mb-0">
                    All data follows the GA4GH Phenopackets v2 standard for seamless
                    interoperability with other genetic resources and databases.
                  </p>
                </div>
              </div>
            </v-card>
          </v-col>

          <v-col cols="12" sm="6" lg="4">
            <v-card variant="flat" class="pa-4 h-100 feature-card">
              <div class="d-flex align-start">
                <v-avatar color="purple-lighten-4" size="48" class="mr-4 flex-shrink-0">
                  <v-icon color="purple-darken-2">mdi-medical-bag</v-icon>
                </v-avatar>
                <div>
                  <h3 class="text-subtitle-1 font-weight-medium mb-1">Clinical Insights</h3>
                  <p class="text-body-2 text-high-emphasis mb-0">
                    Understand genotype-phenotype correlations for renal cysts, diabetes mellitus,
                    hypomagnesemia, and other HNF1B-related presentations.
                  </p>
                </div>
              </div>
            </v-card>
          </v-col>
        </v-row>
      </v-container>
    </section>

    <!-- VISUALIZATIONS SECTION -->
    <v-container class="pb-12">
      <v-row justify="center">
        <v-col cols="12" xl="10">
          <h2 class="text-h5 font-weight-medium text-high-emphasis mb-4">
            Gene &amp; Protein Visualization
          </h2>
          <v-card variant="outlined" class="border-opacity-12" rounded="lg">
            <div class="d-flex align-center px-4 py-2 bg-grey-lighten-4 border-bottom">
              <v-icon color="primary" class="mr-2">mdi-chart-timeline-variant</v-icon>
              <h3 class="text-h6 font-weight-medium">Variant Visualizations</h3>
            </div>

            <v-tabs
              v-model="activeTab"
              bg-color="transparent"
              color="primary"
              align-tabs="start"
              show-arrows
              center-active
              class="px-2 pt-2"
              @update:model-value="handleTabChange"
            >
              <v-tab value="protein" class="text-capitalize rounded-t-lg">Protein View</v-tab>
              <v-tab value="gene" class="text-capitalize rounded-t-lg">Gene View</v-tab>
              <v-tab value="structure3d" class="text-capitalize rounded-t-lg">3D Structure</v-tab>
              <v-tab value="region" class="text-capitalize rounded-t-lg">17q12 Region</v-tab>
            </v-tabs>

            <v-divider />

            <v-alert
              v-if="variantsFailed"
              :type="snvVariantsLoaded ? 'warning' : 'error'"
              variant="tonal"
              class="ma-4 mb-0"
              data-testid="home-variants-error"
            >
              {{
                snvVariantsLoaded
                  ? 'Some variants could not be loaded, so the plots are incomplete.'
                  : 'The variants could not be loaded.'
              }}
              <template #append>
                <v-btn size="small" variant="outlined" @click="loadVariants">Retry</v-btn>
              </template>
            </v-alert>

            <v-window v-model="activeTab" class="pa-4 bg-white" style="min-height: 500px">
              <!-- Protein View Tab (Default) -->
              <v-window-item value="protein">
                <HNF1BProteinVisualization
                  v-if="snvVariantsLoaded"
                  :variants="snvVariants"
                  @variant-clicked="navigateToVariant"
                />
                <div
                  v-else-if="!variantsFailed"
                  class="d-flex flex-column align-center justify-center pa-12"
                >
                  <v-progress-circular
                    indeterminate
                    color="primary"
                    size="64"
                    aria-label="Loading protein visualization"
                  />
                  <span class="mt-4 text-grey">Loading Protein Visualization...</span>
                </div>
              </v-window-item>

              <!-- Gene View Tab -->
              <v-window-item value="gene">
                <HNF1BGeneVisualization
                  v-if="snvVariantsLoaded"
                  :variants="snvVariants"
                  force-view-mode="gene"
                  @variant-clicked="navigateToVariant"
                />
                <div
                  v-else-if="!variantsFailed"
                  class="d-flex flex-column align-center justify-center pa-12"
                >
                  <v-progress-circular
                    indeterminate
                    color="primary"
                    size="64"
                    aria-label="Loading gene visualization"
                  />
                </div>
              </v-window-item>

              <!-- 3D Structure View Tab -->
              <v-window-item value="structure3d">
                <ProteinStructure3D
                  v-if="snvVariantsLoaded"
                  :variants="snvVariants"
                  :show-all-variants="true"
                  @variant-clicked="navigateToVariant"
                />
                <div
                  v-else-if="!variantsFailed"
                  class="d-flex flex-column align-center justify-center pa-12"
                >
                  <v-progress-circular
                    indeterminate
                    color="primary"
                    size="64"
                    aria-label="Loading protein structure visualization"
                  />
                </div>
              </v-window-item>

              <!-- 17q12 Region View Tab -->
              <v-window-item value="region">
                <HNF1BGeneVisualization
                  v-if="regionVariantsLoaded"
                  :variants="regionVariants"
                  force-view-mode="cnv"
                  @variant-clicked="navigateToVariant"
                />
                <p
                  v-else-if="variantsComplete"
                  class="text-center text-medium-emphasis pa-12"
                  data-testid="home-no-cnvs"
                >
                  No structural variants extending beyond HNF1B are recorded.
                </p>
                <div
                  v-else-if="!variantsFailed"
                  class="d-flex flex-column align-center justify-center pa-12"
                >
                  <v-progress-circular
                    indeterminate
                    color="primary"
                    size="64"
                    aria-label="Loading 17q12 region visualization"
                  />
                  <span class="mt-4 text-grey">Loading region data...</span>
                </div>
              </v-window-item>
            </v-window>
          </v-card>
        </v-col>
      </v-row>
    </v-container>
  </div>
</template>

<script>
import { ref, computed, onMounted, nextTick, defineAsyncComponent, h } from 'vue';
import { useRouter } from 'vue-router';
import SearchCard from '@/components/SearchCard.vue';
import { useVariantStore } from '@/stores/variantStore';
import { getSummaryStats } from '@/api/index.js';
import { usePageSeo } from '@/composables/useSeoMeta';

/**
 * Loading placeholder component using render function (no runtime compiler needed).
 */
const LoadingPlaceholder = {
  render: () => h('div', { style: 'height: 400px' }),
};

/**
 * Lazy-loaded heavy visualization components.
 * Uses render functions instead of template strings to avoid runtime compilation.
 */
const HNF1BGeneVisualization = defineAsyncComponent({
  loader: () => import('@/components/gene/HNF1BGeneVisualization.vue'),
  loadingComponent: LoadingPlaceholder,
  delay: 200,
});

const HNF1BProteinVisualization = defineAsyncComponent({
  loader: () => import('@/components/gene/HNF1BProteinVisualization.vue'),
  loadingComponent: LoadingPlaceholder,
  delay: 200,
});

const ProteinStructure3D = defineAsyncComponent({
  loader: () => import('@/components/gene/ProteinStructure3D.vue'),
  loadingComponent: LoadingPlaceholder,
  delay: 200,
});

export default {
  name: 'Home',
  components: {
    SearchCard,
    HNF1BGeneVisualization,
    HNF1BProteinVisualization,
    ProteinStructure3D,
  },
  setup() {
    const router = useRouter();
    const variantStore = useVariantStore();

    // SEO meta tags for homepage
    usePageSeo({
      title: 'HNF1B Database - Clinical Variants & Phenotypes for MODY5/RCAD',
      description:
        'Search 800+ HNF1B clinical cases with phenotypes, genetic variants, and publications. The definitive resource for MODY5 and RCAD research.',
      path: '/',
    });

    // Stats
    // A dash, not 0, until numbers have arrived.
    const displayStats = ref({
      individuals: '–',
      variants: '–',
      total_reports: '–',
      publications: '–',
    });
    const loadingStats = ref(true);

    // Active tab
    const activeTab = ref('protein');

    // ==================== COMPUTED FROM STORE ====================

    const snvVariants = computed(() => variantStore.snvVariants);
    const regionVariants = computed(() => variantStore.regionVariants);
    const snvVariantsLoaded = computed(() => variantStore.hasPathogenic);
    const regionVariantsLoaded = computed(() => variantStore.regionVariants.length > 0);

    const variantsComplete = computed(() => variantStore.isComplete);
    // Not while loading: a retry shows its progress instead of the old error.
    const variantsFailed = computed(
      () => Boolean(variantStore.error) && variantStore.loadingState === 'partial'
    );
    const loadVariants = () => variantStore.fetchProgressively();

    const fetchStats = async () => {
      loadingStats.value = true;
      try {
        const response = await getSummaryStats();
        const data = response.data || {};

        window.logService.info('Summary statistics loaded', data);

        // Shown as-is: a count-up animation delayed real numbers by 1.5 s.
        displayStats.value = {
          individuals: data.total_phenopackets || 0,
          variants: data.distinct_variants || 0,
          total_reports: data.distinct_hpo_terms || 0,
          publications: data.distinct_publications || 0,
        };
        loadingStats.value = false;
      } catch (error) {
        window.logService.error('Failed to fetch summary statistics', {
          error: error.message,
        });
        loadingStats.value = false;
      }
    };

    // ==================== TAB HANDLING ====================

    const handleTabChange = (tab) => {
      // Trigger resize event after DOM updates to fix SVG width calculation
      nextTick(() => {
        window.dispatchEvent(new Event('resize'));
      });
      // Track event
      window.logService.debug('Visualization tab changed', { toTab: tab });
    };

    // ==================== NAVIGATION ====================

    const navigateToVariant = (variant) => {
      // URL-encode variant_id to handle special characters like colons
      router.push(`/variants/${encodeURIComponent(variant.variant_id)}`);
    };

    // ==================== LIFECYCLE ====================

    onMounted(() => {
      fetchStats();
      loadVariants();
    });

    return {
      displayStats,
      loadingStats,
      snvVariants,
      regionVariants,
      snvVariantsLoaded,
      regionVariantsLoaded,
      variantsComplete,
      variantsFailed,
      loadVariants,
      activeTab,
      handleTabChange,
      navigateToVariant,
    };
  },
};
</script>

<style scoped>
/* Hero gradient defaults to the light-theme palette. When the app is
   in dark mode, the .v-theme--dark ancestor class flips it to a dark
   teal gradient that keeps the brand hue but works at low luminance. */
.hero-section {
  background: linear-gradient(135deg, #f5f7fa 0%, #e0f2f1 100%);
  border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.05);
}

/* Hero on dark — softer gradient (#1A2124 → #16383A) lifted off the
 * #121212 canvas so the section reads as a card rather than a void.
 * Endpoint hue keeps the brand-teal tint but at lower luminance. */
.v-theme--dark .hero-section {
  background: linear-gradient(135deg, #1a2124 0%, #1f3a3a 100%);
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

/* Search field on dark — lifted surface + accent border so it stands
 * out against the hero gradient as the obvious primary action. */
.v-theme--dark .hero-section .v-field {
  background-color: #2a2a2a !important;
  box-shadow: 0 0 0 1px rgba(77, 182, 172, 0.4);
}
.v-theme--dark .hero-section .v-field--focused {
  box-shadow:
    0 0 0 2px rgba(77, 182, 172, 0.7),
    0 0 12px rgba(77, 182, 172, 0.2);
}

.border-bottom {
  border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.12);
}
.v-theme--dark .border-bottom {
  border-bottom: 1px solid rgba(255, 255, 255, 0.12);
}

.border-opacity-12 {
  border-color: rgba(var(--v-theme-on-surface), 0.12) !important;
}
.v-theme--dark .border-opacity-12 {
  border-color: rgba(255, 255, 255, 0.12) !important;
}

/* Stat card link wrapper - removes default link styling */
.stat-card-link {
  text-decoration: none !important;
  color: inherit;
  display: block;
  height: 100%;
}

.stat-card-link:hover,
.stat-card-link:focus,
.stat-card-link:active {
  text-decoration: none !important;
}

/* Base stat card transition */
.stat-card .text-h4 {
  /* Number line keeps its height while the skeleton stands in (CLS). */
  min-height: 2.5rem;
}

.stat-card {
  transition:
    transform 0.2s cubic-bezier(0.4, 0, 0.2, 1),
    box-shadow 0.2s cubic-bezier(0.4, 0, 0.2, 1);
}

/* Clickable stat card hover effects */
.stat-card--clickable {
  cursor: pointer;
}

.stat-card--clickable:hover {
  transform: translateY(-4px) scale(1.02);
  box-shadow:
    0 8px 16px rgba(0, 0, 0, 0.12),
    0 4px 8px rgba(0, 0, 0, 0.08) !important;
}

.stat-card--clickable:active {
  transform: translateY(-2px) scale(1.01);
  transition-duration: 0.1s;
}

/* Feature cards in About section. Light theme uses a plain white
   surface; dark theme lifts to the MD3 elevated-surface tone so the
   card reads as "raised" against the about-section background. */
.feature-card {
  background: white;
  border-radius: 12px;
  transition: box-shadow 0.2s ease;
}

.feature-card:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.08);
}

.v-theme--dark .feature-card {
  background: #1e1e1e;
  border: 1px solid rgba(255, 255, 255, 0.06);
}

.v-theme--dark .feature-card:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.6);
}

/* The .about-section uses Vuetify's bg-grey-lighten-5 utility inline.
   In dark mode the utility still resolves to the light grey tone, so
   override it at the component level to the dark-surface MD3 base. */
.v-theme--dark .about-section {
  background-color: #121212 !important;
}

/* Protein/gene visualization toolbar + window backgrounds. The inline
   classes (bg-grey-lighten-4, bg-white) don't flip automatically. */
.v-theme--dark .bg-grey-lighten-4 {
  background-color: #242424 !important;
}
.v-theme--dark .bg-white {
  background-color: #1e1e1e !important;
}
</style>
