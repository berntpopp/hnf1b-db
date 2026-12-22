<!-- src/views/PagePhenopacket.vue -->
<template>
  <div class="phenopacket-container">
    <!-- HERO SECTION - Compact Phenopacket Header -->
    <section class="hero-section py-2 px-4 mb-2">
      <v-container>
        <v-row justify="center" align="center">
          <v-col cols="12" xl="10">
            <!-- Compact Header with Breadcrumbs + Title + Stats inline -->
            <div class="d-flex align-center ga-2 mb-2">
              <v-btn
                icon="mdi-arrow-left"
                variant="text"
                size="small"
                aria-label="Go back to previous page"
                @click="$router.back()"
              />
              <v-breadcrumbs :items="breadcrumbs" class="pa-0 flex-grow-0" density="compact" />
            </div>

            <!-- Title Row with Inline Stats Chips -->
            <div class="d-flex flex-wrap align-center ga-3">
              <v-icon color="primary" size="large" aria-hidden="true"> mdi-account-details </v-icon>
              <div class="flex-grow-1">
                <div class="d-flex flex-wrap align-center ga-2">
                  <h1 class="text-h6 font-weight-bold text-primary ma-0">Individual Details</h1>
                  <!-- Mirrors the loaded chip set (id, sex, age, HPO, variant) so the
                       row wraps the same way and nothing shifts on load. -->
                  <template v-if="loading">
                    <v-skeleton-loader
                      v-for="(w, i) in [200, 80, 64, 64, 80]"
                      :key="i"
                      type="chip"
                      :width="w"
                      class="ma-0"
                    />
                  </template>
                  <!-- Loaded: Inline Stats Chips -->
                  <template v-else-if="phenopacket">
                    <v-chip
                      color="teal-lighten-4"
                      size="small"
                      variant="flat"
                      class="font-weight-medium"
                    >
                      {{ phenopacket.id }}
                    </v-chip>
                    <v-chip
                      v-if="subjectSex"
                      :color="getSexChipColor(subjectSex)"
                      size="small"
                      variant="flat"
                    >
                      <v-icon start size="x-small" aria-hidden="true">
                        {{ getSexIcon(subjectSex) }}
                      </v-icon>
                      {{ formatSex(subjectSex) }}
                    </v-chip>
                    <v-chip
                      v-if="ageDisplay !== 'N/A'"
                      color="amber-lighten-4"
                      size="small"
                      variant="flat"
                    >
                      <v-icon start size="x-small" aria-hidden="true">mdi-calendar-clock</v-icon>
                      {{ ageDisplay }}
                    </v-chip>
                    <v-chip color="green-lighten-4" size="small" variant="flat">
                      <v-icon start size="x-small" aria-hidden="true">
                        mdi-format-list-checks
                      </v-icon>
                      {{ phenotypicFeaturesCount }} HPO
                    </v-chip>
                    <v-chip
                      v-if="variantsCount > 0"
                      color="red-lighten-4"
                      size="small"
                      variant="flat"
                    >
                      <v-icon start size="x-small" aria-hidden="true">mdi-dna</v-icon>
                      {{ variantsCount }} Variant{{ variantsCount === 1 ? '' : 's' }}
                    </v-chip>
                  </template>
                </div>
              </div>
            </div>
          </v-col>
        </v-row>
      </v-container>
    </section>

    <!-- MAIN CONTENT -->
    <v-container class="pb-12">
      <v-row justify="center">
        <v-col cols="12" xl="10">
          <!-- Error State -->
          <v-alert v-if="error" type="error" variant="tonal" prominent class="mb-6">
            <v-alert-title>Error Loading Phenopacket</v-alert-title>
            {{ error }}
          </v-alert>

          <!-- Wave 7/D.1: State badge + editing banner + transition menu (curator/admin only) -->
          <template v-if="phenopacketMeta && authStore.isCurator">
            <div class="d-flex align-center ga-2 mb-3">
              <StateBadge :state="effectiveState" />
              <TransitionMenu
                v-if="transitionCapabilities.length"
                :capabilities="transitionCapabilities"
                @transition="onTransitionRequest"
                @open-review="openReviewWorkspace"
              />
              <v-btn
                v-if="hasReviewWorkspace"
                data-testid="open-review-workspace"
                variant="tonal"
                prepend-icon="mdi-clipboard-check-outline"
                @click="openReviewWorkspace"
              >
                Open review workspace
              </v-btn>
            </div>
            <EditingBanner
              :editing-revision-id="phenopacketMeta.editing_revision_id"
              :draft-owner-username="phenopacketMeta.draft_owner_username"
              :current-username="authStore.user.username"
              :started-at="phenopacketMeta.updated_at"
              class="mb-3"
              @continue="navigateToEdit"
            />
          </template>

          <!-- Main Content Card -->
          <v-card v-if="phenopacket" variant="outlined" class="border-opacity-12" rounded="lg">
            <!-- Action Bar -->
            <div class="d-flex align-center flex-wrap px-4 py-2 bg-grey-lighten-4 border-bottom">
              <v-icon color="primary" class="mr-2" aria-hidden="true"> mdi-file-document </v-icon>
              <span class="text-h6 font-weight-medium">Phenopacket Data</span>
              <v-spacer />
              <v-btn
                color="primary"
                prepend-icon="mdi-download"
                variant="tonal"
                size="small"
                class="mr-2"
                aria-label="Download phenopacket as JSON file"
                @click="downloadJSON"
              >
                Download
              </v-btn>
              <v-btn
                v-if="canEdit"
                color="success"
                prepend-icon="mdi-pencil"
                variant="tonal"
                size="small"
                class="mr-2"
                aria-label="Edit this phenopacket"
                @click="navigateToEdit"
              >
                Edit
              </v-btn>
              <v-btn
                v-if="canEdit"
                data-testid="clone-cohort-btn"
                color="primary"
                prepend-icon="mdi-content-copy"
                variant="tonal"
                size="small"
                class="mr-2"
                @click="navigateToClone"
              >
                Clone Cohort / Sibling Template
              </v-btn>
              <v-btn
                v-if="canDelete"
                color="error"
                prepend-icon="mdi-delete"
                variant="tonal"
                size="small"
                aria-label="Delete this phenopacket"
                @click="confirmDelete"
              >
                Delete
              </v-btn>
            </div>

            <!-- Tabs for different views -->
            <v-tabs
              v-model="activeTab"
              color="primary"
              align-tabs="start"
              class="px-4"
              aria-label="Phenopacket data sections"
            >
              <v-tab value="overview" aria-label="Overview tab">Overview</v-tab>
              <v-tab value="timeline" aria-label="Timeline tab">Timeline</v-tab>
              <v-tab v-if="canSeeHistory" value="history" aria-label="History tab">History</v-tab>
              <v-tab value="raw" aria-label="Raw JSON tab">Raw JSON</v-tab>
              <v-tab
                v-if="canSeeDiscussion && discussionRecordId"
                value="discussion"
                aria-label="Discussion tab"
              >
                Discussion
              </v-tab>
            </v-tabs>

            <v-card-text class="pa-4">
              <v-tabs-window v-model="activeTab">
                <!-- Overview Tab -->
                <v-tabs-window-item value="overview">
                  <!-- Primary 3-column grid for main cards (Subject, Features, Interpretations) -->
                  <div class="primary-cards-grid">
                    <!-- Subject Card -->
                    <div v-if="phenopacket.subject" class="card-wrapper">
                      <SubjectCard :subject="phenopacket.subject" />
                    </div>

                    <!-- Phenotypic Features Card -->
                    <div v-if="hasPhenotypicFeatures" class="card-wrapper">
                      <PhenotypicFeaturesCard :features="phenopacket.phenotypicFeatures" />
                    </div>

                    <!-- Interpretations Card -->
                    <div v-if="hasInterpretations" class="card-wrapper">
                      <InterpretationsCard :interpretations="phenopacket.interpretations" />
                    </div>
                  </div>

                  <!-- Secondary cards row -->
                  <v-row v-if="hasMeasurements || phenopacket.metaData" class="mt-4">
                    <!-- Measurements Card -->
                    <v-col v-if="hasMeasurements" cols="12" md="6">
                      <MeasurementsCard :measurements="phenopacket.measurements" />
                    </v-col>

                    <!-- Metadata Card -->
                    <v-col cols="12" :md="hasMeasurements ? 6 : 12">
                      <MetadataCard v-if="phenopacket.metaData" :meta-data="phenopacket.metaData" />
                    </v-col>
                  </v-row>
                </v-tabs-window-item>

                <!-- Timeline Tab -->
                <v-tabs-window-item value="timeline">
                  <PhenotypeTimeline :phenopacket-id="phenopacket.id" />
                </v-tabs-window-item>

                <v-tabs-window-item v-if="canSeeHistory" value="history">
                  <HistoryTab
                    :entries="historyEntries"
                    :loading="historyLoading"
                    :error="historyError"
                  />
                </v-tabs-window-item>

                <!-- Raw JSON Tab -->
                <v-tabs-window-item value="raw">
                  <v-card variant="outlined" rounded="lg">
                    <div class="d-flex align-center px-4 py-2 bg-grey-lighten-4 border-bottom">
                      <v-icon class="mr-2" aria-hidden="true">mdi-code-json</v-icon>
                      <span class="font-weight-medium">GA4GH Phenopacket v2 JSON</span>
                      <v-spacer />
                      <v-btn
                        size="small"
                        color="primary"
                        variant="tonal"
                        prepend-icon="mdi-content-copy"
                        aria-label="Copy JSON to clipboard"
                        @click="copyToClipboard"
                      >
                        Copy
                      </v-btn>
                    </div>
                    <v-card-text class="pa-0">
                      <pre class="json-display">{{ JSON.stringify(phenopacket, null, 2) }}</pre>
                    </v-card-text>
                  </v-card>
                </v-tabs-window-item>

                <!-- Discussion Tab (curator/admin only, hidden until meta loaded) -->
                <v-tabs-window-item
                  v-if="canSeeDiscussion && discussionRecordId"
                  value="discussion"
                >
                  <DiscussionTab :record-id="discussionRecordId" />
                </v-tabs-window-item>
              </v-tabs-window>
            </v-card-text>
          </v-card>

          <!-- Loading State -->
          <v-card v-else-if="!error" variant="outlined" class="border-opacity-12" rounded="lg">
            <v-card-text class="text-center py-12">
              <v-progress-circular
                indeterminate
                color="primary"
                size="64"
                aria-label="Loading phenopacket data"
              />
              <div class="mt-4 text-medium-emphasis">Loading phenopacket...</div>
            </v-card-text>
          </v-card>
        </v-col>
      </v-row>
    </v-container>

    <!-- Delete Confirmation Dialog -->
    <DeleteConfirmationDialog
      v-if="phenopacket"
      v-model="showDeleteDialog"
      :phenopacket-id="phenopacket.id"
      :subject-id="phenopacket.subject?.id"
      :loading="deleteLoading"
      @confirm="handleDeleteConfirm"
      @cancel="showDeleteDialog = false"
    />

    <!-- Wave 7/D.1: Transition confirmation modal -->
    <TransitionModal
      v-if="pendingTargetState"
      v-model="transitionModalOpen"
      :to-state="pendingTargetState"
      @confirm="onTransitionConfirm"
    />

    <!-- Wave 7/D.1: error snackbar (transitions, deletion, export) -->
    <v-snackbar v-model="transitionErrorSnackbar" color="error" :timeout="6000" location="bottom">
      {{ transitionErrorMessage }}
      <template #actions>
        <v-btn variant="text" @click="transitionErrorSnackbar = false">Dismiss</v-btn>
      </template>
    </v-snackbar>

    <!-- Wave 7/D.1: Save-success toast — message passed via router state from PhenopacketCreateEdit -->
    <v-snackbar v-model="saveToast.show" :timeout="4000" color="success" location="bottom end">
      {{ saveToast.message }}
      <template #actions>
        <v-btn variant="text" @click="saveToast.show = false">Dismiss</v-btn>
      </template>
    </v-snackbar>
  </div>
</template>

<script>
import { ref, computed, defineAsyncComponent } from 'vue';
import { useRoute } from 'vue-router';
import { getPhenopacket, deletePhenopacket, exportPhenopacket } from '@/api';
import { getReviewContext } from '@/api/domain/reviews';
import { useAuthStore } from '@/stores/authStore';
import { formatApiError } from '@/utils/apiError';
import { getSexIcon, getSexChipColor, formatSex } from '@/utils/sex';
import { readEncounterAge, readEncounterGestationalAge, formatGestationalAge } from '@/utils/age';
import SubjectCard from '@/components/phenopacket/SubjectCard.vue';
import PhenotypicFeaturesCard from '@/components/phenopacket/PhenotypicFeaturesCard.vue';
import InterpretationsCard from '@/components/phenopacket/InterpretationsCard.vue';
import MeasurementsCard from '@/components/phenopacket/MeasurementsCard.vue';
import MetadataCard from '@/components/phenopacket/MetadataCard.vue';
import DeleteConfirmationDialog from '@/components/DeleteConfirmationDialog.vue';
import PhenotypeTimeline from '@/components/timeline/PhenotypeTimeline.vue';
import { usePhenopacketSeo, useBreadcrumbStructuredData } from '@/composables/useSeoMeta';
import StateBadge from '@/components/state/StateBadge.vue';
import EditingBanner from '@/components/state/EditingBanner.vue';
import TransitionMenu from '@/components/state/TransitionMenu.vue';
import TransitionModal from '@/components/state/TransitionModal.vue';
import { usePhenopacketState, effectiveStateOf } from '@/composables/usePhenopacketState';
// Curator-only tabs pull in the comment editor and markdown renderer;
// load them on demand so public visitors never download that code.
const DiscussionTab = defineAsyncComponent(() => import('@/components/comments/DiscussionTab.vue'));
const HistoryTab = defineAsyncComponent(() => import('@/components/phenopacket/HistoryTab.vue'));

export default {
  name: 'PagePhenopacket',
  components: {
    SubjectCard,
    PhenotypicFeaturesCard,
    InterpretationsCard,
    MeasurementsCard,
    MetadataCard,
    DeleteConfirmationDialog,
    PhenotypeTimeline,
    StateBadge,
    EditingBanner,
    TransitionMenu,
    TransitionModal,
    DiscussionTab,
    HistoryTab,
  },
  setup() {
    const route = useRoute();

    // Reactive phenopacket data for SEO
    const phenopacketForSeo = ref(null);

    // Breadcrumbs for structured data
    const seoBreadcrumbs = computed(() => [
      { name: 'Home', url: '/' },
      { name: 'Individuals', url: '/phenopackets' },
      {
        name: phenopacketForSeo.value?.id || 'Case',
        url: `/phenopackets/${encodeURIComponent(route.params.phenopacket_id || '')}`,
      },
    ]);

    // Apply SEO meta tags
    usePhenopacketSeo(phenopacketForSeo);
    useBreadcrumbStructuredData(seoBreadcrumbs);

    // Expose setter for Options API
    const updateSeoPhenopacket = (pp) => {
      phenopacketForSeo.value = pp;
    };

    // Expose authStore so template can access user role/id for state components.
    const authStore = useAuthStore();

    // Vue Router can reuse this component while changing only the record param.
    const phenopacketId = computed(() => String(route.params.phenopacket_id || ''));
    const stateActions = usePhenopacketState(phenopacketId);

    return { updateSeoPhenopacket, authStore, stateActions };
  },
  data() {
    return {
      phenopacket: null,
      // Full API response wrapper — holds state + pointer fields (Wave 7/D.1).
      phenopacketMeta: null,
      reviewContext: null,
      reviewContextRequestId: 0,
      loading: false,
      error: null,
      showDeleteDialog: false,
      deleteLoading: false,
      activeTab: 'overview',
      historyLoaded: false,
      historyLoadPromise: null,
      // Transition modal state
      transitionModalOpen: false,
      pendingTargetState: null,
      // error snackbar (transitions, deletion, export)
      transitionErrorSnackbar: false,
      transitionErrorMessage: '',
      // Wave 7/D.1: save-success toast — message carried via router push state from edit view
      saveToast: { show: false, message: '' },
    };
  },
  computed: {
    /**
     * Breadcrumb navigation items.
     */
    breadcrumbs() {
      return [
        { title: 'Home', to: '/' },
        { title: 'Individuals', to: '/phenopackets' },
        {
          title: this.phenopacket?.id || 'Loading...',
          disabled: true,
        },
      ];
    },

    /**
     * Subject sex from phenopacket.
     */
    subjectSex() {
      return this.phenopacket?.subject?.sex || 'UNKNOWN_SEX';
    },

    /**
     * Age display string (age at last encounter or time at last encounter).
     */
    ageDisplay() {
      const subject = this.phenopacket?.subject;
      if (!subject) return 'N/A';

      const encounterAge = readEncounterAge(subject);
      if (encounterAge) return this.formatISO8601Duration(encounterAge);

      // Curation console Task 9: a fetus's timeAtLastEncounter carries
      // {gestationalAge: {weeks, days}} instead of a duration -- see
      // utils/age.js for why readEncounterAge alone can't read this shape.
      const gestationalAge = readEncounterGestationalAge(subject);
      if (gestationalAge) return formatGestationalAge(gestationalAge);

      // Deceased individuals may record only an age at death.
      if (subject.vitalStatus?.timeOfDeath?.age?.iso8601duration) {
        return this.formatISO8601Duration(subject.vitalStatus.timeOfDeath.age.iso8601duration);
      }

      return 'N/A';
    },

    /**
     * Count of phenotypic features (HPO terms).
     */
    phenotypicFeaturesCount() {
      return this.phenopacket?.phenotypicFeatures?.length || 0;
    },

    /**
     * Count of variants from interpretations.
     */
    variantsCount() {
      if (!this.phenopacket?.interpretations) return 0;

      let count = 0;
      for (const interp of this.phenopacket.interpretations) {
        if (interp.diagnosis?.genomicInterpretations) {
          count += interp.diagnosis.genomicInterpretations.length;
        }
      }
      return count;
    },

    hasPhenotypicFeatures() {
      return this.phenopacket?.phenotypicFeatures && this.phenopacket.phenotypicFeatures.length > 0;
    },
    hasInterpretations() {
      return this.phenopacket?.interpretations && this.phenopacket.interpretations.length > 0;
    },
    hasMeasurements() {
      return this.phenopacket?.measurements && this.phenopacket.measurements.length > 0;
    },
    canEdit() {
      const authStore = useAuthStore();
      const userRole = authStore.user?.role;
      return userRole === 'curator' || userRole === 'admin';
    },
    canDelete() {
      const authStore = useAuthStore();
      const userRole = authStore.user?.role;
      return userRole === 'curator' || userRole === 'admin';
    },
    /**
     * Effective state for UI binding — prefers effective_state (D.2) over
     * state, so the badge and transition menu reflect the in-flight revision
     * (e.g. 'in_review') rather than the record-level 'published' state.
     */
    effectiveState() {
      return effectiveStateOf(this.phenopacketMeta);
    },
    transitionCapabilities() {
      if (this.hasCoherentReviewContext) {
        return this.reviewContext.capabilities || [];
      }
      return this.phenopacketMeta?.transition_capabilities || [];
    },
    hasCoherentReviewContext() {
      if (!this.reviewContext || !this.phenopacketMeta) return false;
      const recordId = this.phenopacketMeta.id ?? this.phenopacketMeta.record_id;
      return (
        Boolean(recordId) &&
        this.reviewContext.phenopacket_id === this.phenopacketMeta.phenopacket_id &&
        String(this.reviewContext.record_id) === String(recordId) &&
        this.reviewContext.record_revision === this.phenopacketMeta.revision
      );
    },
    hasReviewWorkspace() {
      return (
        this.hasCoherentReviewContext &&
        ['in_review', 'changes_requested', 'approved'].includes(this.reviewContext.effective_state)
      );
    },
    /**
     * Whether the Discussion tab should be visible.
     * Restricted to curators and admins. Extracted as a named computed so
     * it can later be extended (e.g. badge counts) without touching the template.
     */
    canSeeDiscussion() {
      return this.authStore?.isCurator ?? false;
    },
    /**
     * Whether the revision history tab should be visible.
     * Restricted to curators and admins, matching the backend endpoints.
     */
    canSeeHistory() {
      return this.authStore?.isCurator ?? false;
    },
    /**
     * UUID primary key passed to DiscussionTab as record_id.
     * Prefers phenopacketMeta.id (UUID PK) over the public slug so that
     * backend record lookups match the comments.record_id column.
     */
    discussionRecordId() {
      return this.phenopacketMeta?.id ?? this.phenopacketMeta?.record_id ?? '';
    },
    historyEntries() {
      return this.stateActions?.historyEntries?.value ?? [];
    },
    historyLoading() {
      return this.stateActions?.historyLoading?.value ?? false;
    },
    historyError() {
      return this.stateActions?.historyError?.value ?? null;
    },
  },
  watch: {
    '$route.params.phenopacket_id': {
      flush: 'sync',
      handler(newId, oldId) {
        if (!newId || String(newId) === String(oldId)) return;
        const expectedId = String(newId);
        this.resetRecordScope();
        void this.fetchPhenopacket().then(() => {
          if (
            String(this.$route.params.phenopacket_id || '') === expectedId &&
            this.activeTab === 'history'
          ) {
            return this.ensureHistoryLoaded(true);
          }
          return undefined;
        });
      },
    },
    activeTab(newTab) {
      if (newTab === 'history') {
        void this.ensureHistoryLoaded();
      }
    },
    // A restored or ended session changes which revision may be shown.
    'authStore.isCurator'(isCurator) {
      if (!isCurator) {
        this.resetRecordScope();
        if (['history', 'discussion'].includes(this.activeTab)) this.activeTab = 'overview';
      }
      void this.fetchPhenopacket();
    },
    canSeeHistory(newValue, oldValue) {
      if (newValue && !oldValue && this.activeTab === 'history') {
        void this.ensureHistoryLoaded();
      }
    },
  },
  mounted() {
    this.fetchPhenopacket();
    // Wave 7/D.1: show save-success toast if the edit view passed a message
    // via router push state (the edit view unmounts on navigation so it cannot
    // display its own snackbar).
    const toastMsg = window.history.state?.toast;
    if (toastMsg) {
      this.saveToast = { show: true, message: toastMsg };
      window.logService.info('Save toast shown on detail view', { toastMsg });
    }
  },
  methods: {
    // Sex utility methods (re-export for template use)
    getSexIcon,
    getSexChipColor,
    formatSex,

    resetRecordScope() {
      this.reviewContextRequestId += 1;
      this.phenopacket = null;
      this.phenopacketMeta = null;
      this.reviewContext = null;
      this.loading = false;
      this.error = null;
      this.showDeleteDialog = false;
      this.deleteLoading = false;
      this.historyLoaded = false;
      this.historyLoadPromise = null;
      this.transitionModalOpen = false;
      this.pendingTargetState = null;
      this.transitionErrorSnackbar = false;
      this.transitionErrorMessage = '';
      this.updateSeoPhenopacket(null);
    },

    /**
     * Format ISO8601 duration string to human-readable format.
     * E.g., "P32Y" -> "32 years", "P5Y6M" -> "5y 6m"
     *
     * @param {string} duration - ISO8601 duration (e.g., "P32Y", "P5Y6M")
     * @returns {string} Formatted age string
     */
    formatISO8601Duration(duration) {
      if (!duration) return 'N/A';

      // Parse ISO8601 duration format: P[n]Y[n]M[n]D
      const match = duration.match(/P(\d+)Y(?:(\d+)M)?(?:(\d+)D)?/);
      if (match) {
        const years = parseInt(match[1]) || 0;
        const months = parseInt(match[2]) || 0;

        if (months > 0) {
          return `${years}y ${months}m`;
        }
        return `${years} years`;
      }

      // Handle months only: P[n]M
      const monthsMatch = duration.match(/P(\d+)M/);
      if (monthsMatch) {
        return `${monthsMatch[1]} months`;
      }

      // Handle weeks: P[n]W
      const weeksMatch = duration.match(/P(\d+)W/);
      if (weeksMatch) {
        return `${weeksMatch[1]} weeks`;
      }

      // Handle days: P[n]D
      const daysMatch = duration.match(/P(\d+)D/);
      if (daysMatch) {
        return `${daysMatch[1]} days`;
      }

      return duration; // Return as-is if no pattern matched
    },

    async ensureHistoryLoaded(force = false) {
      if (!this.canSeeHistory || (!force && this.historyLoaded)) {
        return;
      }
      if (this.historyLoadPromise) {
        await this.historyLoadPromise;
        if (!force) {
          return;
        }
      }

      const phenopacketId = String(this.$route.params.phenopacket_id || '');
      const historyLoadPromise = this.stateActions
        .loadHistory()
        .then(() => {
          if (String(this.$route.params.phenopacket_id || '') === phenopacketId) {
            this.historyLoaded = true;
          }
        })
        .catch((error) => {
          if (String(this.$route.params.phenopacket_id || '') === phenopacketId) {
            window.logService.error('Failed to load phenopacket history', {
              phenopacketId,
              error: error.message,
            });
          }
        })
        .finally(() => {
          if (this.historyLoadPromise === historyLoadPromise) {
            this.historyLoadPromise = null;
          }
        });
      this.historyLoadPromise = historyLoadPromise;

      await historyLoadPromise;
    },

    async fetchPhenopacket(coherenceRetry = 0) {
      const reviewContextRequestId = ++this.reviewContextRequestId;
      this.loading = true;
      this.error = null;
      this.reviewContext = null;

      const phenopacketId = String(this.$route.params.phenopacket_id || '');
      window.logService.debug('Loading phenopacket detail page', {
        phenopacketId: phenopacketId,
        route: this.$route.path,
      });

      try {
        const response = await getPhenopacket(phenopacketId);
        if (reviewContextRequestId !== this.reviewContextRequestId) return;

        // Backend returns the GA4GH phenopacket object nested under 'phenopacket' key.
        // Also store the full response wrapper for Wave 7/D.1 state fields.
        this.phenopacketMeta = response.data;
        this.phenopacket = response.data.phenopacket;

        if (this.authStore.isCurator) {
          const contextStatus = await this.loadReviewCapabilities(
            phenopacketId,
            reviewContextRequestId
          );
          if (reviewContextRequestId !== this.reviewContextRequestId) return;
          if (contextStatus === 'mismatch' && coherenceRetry < 1) {
            await this.fetchPhenopacket(coherenceRetry + 1);
            return;
          }
        }

        window.logService.debug('Phenopacket data received', {
          phenopacketId: phenopacketId,
          dataStructure: Object.keys(this.phenopacket),
          subjectId: this.phenopacket.subject?.id,
          featuresCount: this.phenopacket.phenotypicFeatures?.length || 0,
          interpretationsCount: this.phenopacket.interpretations?.length || 0,
          measurementsCount: this.phenopacket.measurements?.length || 0,
        });

        // Update SEO meta tags with phenopacket data
        this.updateSeoPhenopacket(this.phenopacket);

        window.logService.info('Phenopacket loaded successfully', {
          phenopacketId: phenopacketId,
          hasFeatures: this.hasPhenotypicFeatures,
          hasInterpretations: this.hasInterpretations,
          hasMeasurements: this.hasMeasurements,
        });
      } catch (error) {
        if (reviewContextRequestId !== this.reviewContextRequestId) return;

        window.logService.error('Failed to fetch phenopacket', {
          error: error.message,
          phenopacketId: this.$route.params.phenopacket_id,
          status: error.response?.status,
        });
        this.error =
          error.response?.status === 404
            ? `Phenopacket '${this.$route.params.phenopacket_id}' not found.`
            : 'Failed to load phenopacket. Please try again later.';
      } finally {
        if (reviewContextRequestId === this.reviewContextRequestId) {
          this.loading = false;
        }
      }
    },

    async loadReviewCapabilities(phenopacketId, requestId) {
      try {
        const response = await getReviewContext(phenopacketId);
        if (requestId !== this.reviewContextRequestId) return 'stale';
        const recordId = this.phenopacketMeta?.id ?? this.phenopacketMeta?.record_id;
        const coherent =
          response.data?.phenopacket_id === phenopacketId &&
          response.data?.phenopacket_id === this.phenopacketMeta?.phenopacket_id &&
          Boolean(recordId) &&
          String(response.data?.record_id) === String(recordId) &&
          response.data?.record_revision === this.phenopacketMeta?.revision;
        if (!coherent) {
          this.reviewContext = null;
          return 'mismatch';
        }
        this.reviewContext = response.data;
        return 'loaded';
      } catch (error) {
        if (requestId !== this.reviewContextRequestId) return 'stale';
        this.reviewContext = null;
        if (error.response?.status !== 404) {
          window.logService.error('Failed to load phenopacket review capabilities', {
            phenopacketId,
            error: error.message,
            status: error.response?.status,
          });
        }
        return 'unavailable';
      }
    },

    showError(message) {
      this.transitionErrorMessage = message;
      this.transitionErrorSnackbar = true;
    },

    exportErrorMessage(action, error) {
      // The export endpoint serves published content only.
      return error.response?.status === 404
        ? `${action} is only available for published records.`
        : `${action} failed: ${formatApiError(error, 'please try again')}`;
    },

    async downloadJSON() {
      if (!this.phenopacket) return;

      const phenopacketId = this.phenopacket.id;
      try {
        const response = await exportPhenopacket(phenopacketId);
        const blob = new Blob([JSON.stringify(response.data, null, 2)], {
          type: 'application/json',
        });
        const url = window.URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `${phenopacketId}.json`;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        window.URL.revokeObjectURL(url);
        window.logService.info('Phenopacket JSON downloaded', { phenopacketId });
      } catch (error) {
        window.logService.error('Failed to download phenopacket JSON', {
          phenopacketId,
          error: error.message,
        });
        this.showError(this.exportErrorMessage('Download', error));
      }
    },

    async copyToClipboard() {
      if (!this.phenopacket) return;

      try {
        const response = await exportPhenopacket(this.phenopacket.id);
        await navigator.clipboard.writeText(JSON.stringify(response.data, null, 2));
        window.logService.info('Phenopacket JSON copied to clipboard', {
          phenopacketId: this.phenopacket.id,
        });
        this.saveToast = { show: true, message: 'JSON copied to the clipboard' };
      } catch (err) {
        window.logService.error('Failed to copy server-redacted JSON to clipboard', {
          error: err.message,
        });
        this.showError(this.exportErrorMessage('Copy', err));
      }
    },

    navigateToEdit() {
      if (!this.phenopacket) return;
      window.logService.info('Navigating to edit phenopacket', {
        phenopacketId: this.phenopacket.id,
      });
      this.$router.push(`/phenopackets/${this.phenopacket.id}/edit`);
    },

    navigateToClone() {
      if (!this.phenopacket) return;
      window.logService.info('Navigating to clone phenopacket as cohort template', {
        phenopacketId: this.phenopacket.id,
      });
      this.$router.push(`/phenopackets/create?cloneFrom=${this.phenopacket.id}`);
    },

    confirmDelete() {
      if (!this.phenopacket) return;
      this.showDeleteDialog = true;
    },

    async handleDeleteConfirm(deleteReason) {
      if (!this.phenopacket || !this.phenopacketMeta) return;

      this.deleteLoading = true;

      window.logService.info('Deleting phenopacket', {
        phenopacketId: this.phenopacket.id,
        reasonLength: deleteReason.length,
      });

      try {
        await deletePhenopacket(this.phenopacket.id, this.phenopacketMeta.revision, deleteReason);

        window.logService.info('Phenopacket deleted successfully', {
          phenopacketId: this.phenopacket.id,
        });

        this.showDeleteDialog = false;

        // The list view shows the message carried in the history state.
        this.$router.push({
          path: '/phenopackets',
          state: { toast: `Individual ${this.phenopacket.id} was deleted.` },
        });
      } catch (error) {
        window.logService.error('Failed to delete phenopacket', {
          phenopacketId: this.phenopacket.id,
          error: error.message,
          status: error.response?.status,
        });

        this.showError(`Failed to delete phenopacket: ${formatApiError(error)}`);
      } finally {
        this.deleteLoading = false;
      }
    },

    // --- Wave 7/D.1 state machine handlers ---

    /**
     * Called when the user picks a transition from TransitionMenu.
     * Opens TransitionModal with the target state pre-filled.
     */
    onTransitionRequest(toState) {
      this.pendingTargetState = toState;
      this.transitionModalOpen = true;
    },

    openReviewWorkspace() {
      const phenopacketId =
        this.phenopacketMeta?.phenopacket_id ?? this.$route.params.phenopacket_id;
      if (!phenopacketId) return;
      this.$router.push({
        name: 'PhenopacketReview',
        params: { phenopacket_id: phenopacketId },
      });
    },

    /**
     * Called when the user confirms the transition in TransitionModal.
     * Calls the API then refreshes the page data on success.
     */
    async onTransitionConfirm({ reason }) {
      if (!this.pendingTargetState || !this.phenopacketMeta) return;
      const phenopacketId = this.phenopacketMeta.phenopacket_id;
      if (phenopacketId !== String(this.$route.params.phenopacket_id || '')) return;
      try {
        await this.stateActions.transitionTo(
          this.pendingTargetState,
          reason,
          this.phenopacketMeta.revision
        );
        if (
          phenopacketId !== String(this.$route.params.phenopacket_id || '') ||
          this.phenopacketMeta?.phenopacket_id !== phenopacketId
        ) {
          return;
        }
        window.logService.info('State transition succeeded', {
          phenopacketId,
          toState: this.pendingTargetState,
        });
        this.transitionModalOpen = false;
        this.pendingTargetState = null;
        this.historyLoaded = false;
        // Refresh to show new state
        await this.fetchPhenopacket();
        if (this.activeTab === 'history') {
          await this.ensureHistoryLoaded(true);
        }
      } catch (err) {
        window.logService.error('State transition failed', {
          phenopacketId,
          toState: this.pendingTargetState,
          error: err.message,
          status: err.response?.status,
        });
        this.showError(formatApiError(err, 'Transition failed'));
      }
    },
  },
};
</script>

<style scoped>
.phenopacket-container {
  min-height: 100vh;
  background-color: var(--page-bg);
}

.hero-section {
  background: linear-gradient(
    135deg,
    var(--hero-start) 0%,
    var(--hero-mid) 50%,
    var(--hero-end) 100%
  );
  border-bottom: 1px solid var(--hero-border);
}

/* Default (light) tokens — scoped to this component. */
.phenopacket-container {
  --page-bg: #fafafa;
}
.hero-section {
  --hero-start: #e0f2f1;
  --hero-mid: #b2dfdb;
  --hero-end: #f5f7fa;
  --hero-border: rgba(var(--v-theme-on-surface), 0.05);
}

.border-bottom {
  border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.12);
}

.border-opacity-12 {
  border-color: rgba(var(--v-theme-on-surface), 0.12) !important;
}

.json-display {
  background-color: #f5f5f5;
  border-radius: 0 0 8px 8px;
  padding: 16px;
  font-family: 'Courier New', Courier, monospace;
  font-size: 12px;
  overflow-x: auto;
  max-height: 600px;
  overflow-y: auto;
  margin: 0;
}

/* Primary 3-column grid layout for main cards */
.primary-cards-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 16px;
  align-items: stretch;
}

.card-wrapper {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

/* Ensure cards fill their wrapper height */
.card-wrapper :deep(.v-card) {
  height: 100%;
  display: flex;
  flex-direction: column;
}

.card-wrapper :deep(.v-card-text) {
  flex: 1;
  overflow-y: auto;
}

/* Responsive: 2 columns on medium screens */
@media (max-width: 1200px) {
  .primary-cards-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}

/* Responsive: 1 column on small screens */
@media (max-width: 768px) {
  .primary-cards-grid {
    grid-template-columns: 1fr;
  }
}
</style>

<!-- Dark-theme token overrides in a non-scoped block so the
     v-theme--dark descendant combinator is not stripped by Vue.
     Every selector is anchored to .phenopacket-container so these rules
     never bleed into Home.vue / PageVariant.vue / PagePublication.vue,
     which each own a separate .hero-section with its own theming. -->
<style>
/* Dark-theme overrides — match the v-theme--dark class on <html>/<body>. */
.v-theme--dark .phenopacket-container {
  --page-bg: #0d1617;
}
.v-theme--dark .phenopacket-container .hero-section {
  --hero-start: #102a2b;
  --hero-mid: #1e3a3a;
  --hero-end: #0d1b1c;
  --hero-border: rgba(255, 255, 255, 0.08);
}

/* Ensure foreground text on the phenopacket hero meets WCAG AA contrast in
   dark mode. teal-lighten-3 against #102a2b yields ~8.4:1 — well above 4.5:1. */
.v-theme--dark .phenopacket-container .hero-section h1,
.v-theme--dark .phenopacket-container .hero-section .v-tab,
.v-theme--dark .phenopacket-container .hero-section .text-primary {
  color: rgb(178, 223, 219) !important;
}
</style>
