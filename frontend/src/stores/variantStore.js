// src/stores/variantStore.js - Pinia store for progressive variant loading
import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import { getAllVariants } from '@/utils/variantPages';
import { getCNVDetails, isRangeVariant } from '@/utils/variants';

/**
 * Pinia store for managing variant data with progressive loading.
 *
 * Implements progressive loading by clinical relevance:
 * 1. PATHOGENIC variants first (fast first paint)
 * 2. LIKELY_PATHOGENIC second
 * 3. VUS, LIKELY_BENIGN and BENIGN in parallel
 *
 * @see plan/01-active/home-page-loading-optimization.md
 */
export const useVariantStore = defineStore('variants', () => {
  // ==================== STATE ====================
  const variants = ref([]);
  const loadingState = ref('idle'); // idle | loading | partial | complete
  const loadedClassifications = ref(new Set());
  const lastFetchTime = ref(null);
  const error = ref(null);

  // Cache TTL (5 minutes - appropriate for open research database)
  const CACHE_TTL = 5 * 60 * 1000;

  // HNF1B gene boundaries (GRCh38) - centralized for DRY
  const HNF1B_START = 37686430;
  const HNF1B_END = 37745059;

  // When each classification was fetched, for the TTL. Not state: Date.now() is
  // not reactive, so expiry can only be checked when a fetch is requested.
  const fetchedAt = new Map();
  const isExpired = (time) => Date.now() - time > CACHE_TTL;

  // Loading in progress, shared by concurrent callers.
  let inFlight = null;

  // ==================== REGION VIEW (DRY) ====================

  /**
   * Check if a variant is a range that extends beyond the HNF1B gene boundaries.
   * Those are drawn in the 17q12 region view. This decides where a variant is
   * drawn, not its type: see CNV_MIN_LENGTH_BP for what is called a CNV.
   *
   * Centralized here to avoid duplication across components.
   *
   * @param {Object} variant - Variant object with hg38 field
   * @returns {boolean} True if the variant belongs in the region view
   */
  function isRegionVariant(variant) {
    if (!isRangeVariant(variant)) return false;
    const { start, end } = getCNVDetails(variant);
    return parseInt(start) < HNF1B_START || parseInt(end) > HNF1B_END;
  }

  // ==================== GETTERS ====================

  /**
   * Variants within the gene (point mutations, splice variants, indels and
   * intragenic deletions/duplications).
   */
  const snvVariants = computed(() => variants.value.filter((v) => !isRegionVariant(v)));

  /**
   * Structural variants extending beyond HNF1B.
   */
  const regionVariants = computed(() => variants.value.filter((v) => isRegionVariant(v)));

  /**
   * Whether PATHOGENIC variants have been loaded (enables first paint).
   */
  const hasPathogenic = computed(() => loadedClassifications.value.has('PATHOGENIC'));

  /**
   * Whether all classifications have been loaded.
   */
  const isComplete = computed(() => loadingState.value === 'complete');

  /**
   * Total variant count.
   */
  const totalCount = computed(() => variants.value.length);

  // ==================== ACTIONS ====================

  /**
   * Fetch variants for a specific classification.
   * Uses the API's classification filter to reduce payload size.
   *
   * Skipped if it was loaded within the TTL. A refresh replaces the variants of
   * the classification once the new ones have arrived, so the views keep their
   * content meanwhile.
   *
   * @param {string} classification - ACMG classification to fetch
   * @returns {Promise<void>}
   */
  async function fetchByClassification(classification) {
    if (
      loadedClassifications.value.has(classification) &&
      !isExpired(fetchedAt.get(classification) ?? Date.now())
    ) {
      window.logService.debug('Classification already loaded, skipping', { classification });
      return;
    }

    try {
      const fetched = await getAllVariants({ classification });

      const fetchedIds = new Set(fetched.map((v) => v.variant_id));
      const others = variants.value.filter(
        (v) => v.classificationVerdict !== classification && !fetchedIds.has(v.variant_id)
      );
      variants.value = [...others, ...fetched];

      loadedClassifications.value.add(classification);
      lastFetchTime.value = Date.now();
      fetchedAt.set(classification, lastFetchTime.value);

      window.logService.debug('Variants loaded by classification', {
        classification,
        count: fetched.length,
        totalCount: variants.value.length,
      });
    } catch (err) {
      error.value = err.message;
      window.logService.error('Failed to fetch variants', {
        classification,
        error: err.message,
      });
      throw err;
    }
  }

  /**
   * Progressive loading: Load variants by clinical relevance priority.
   * PATHOGENIC comes first and alone, so the views can paint early.
   *
   * After a failure, calling it again loads only what is missing.
   *
   * @returns {Promise<void>}
   */
  function fetchProgressively() {
    if (
      loadingState.value === 'complete' &&
      lastFetchTime.value &&
      !isExpired(lastFetchTime.value)
    ) {
      window.logService.debug('Using cached variants', {
        count: variants.value.length,
        age: Date.now() - lastFetchTime.value,
      });
      return Promise.resolve();
    }

    inFlight ??= loadByPriority().finally(() => {
      inFlight = null;
    });
    return inFlight;
  }

  async function loadByPriority() {
    loadingState.value = 'loading';
    error.value = null;

    try {
      // Phase 1: PATHOGENIC (highest priority - enables fast first paint)
      await fetchByClassification('PATHOGENIC');
      loadingState.value = 'partial'; // Signal: first paint now possible

      // Phase 2: LIKELY_PATHOGENIC
      await fetchByClassification('LIKELY_PATHOGENIC');

      // Phase 3: the rest (parallel - lower priority)
      await Promise.all([
        fetchByClassification('UNCERTAIN_SIGNIFICANCE'),
        fetchByClassification('LIKELY_BENIGN'),
        fetchByClassification('BENIGN'),
      ]);

      loadingState.value = 'complete';
      window.logService.info('Progressive variant loading complete', {
        totalVariants: variants.value.length,
        snvCount: snvVariants.value.length,
        regionCount: regionVariants.value.length,
      });
    } catch (err) {
      // Partial data is still usable for visualization
      loadingState.value = 'partial';
      window.logService.warn('Progressive loading partially failed', {
        error: err.message,
        loadedCount: variants.value.length,
      });
    }
  }

  /**
   * Invalidate the cache, forcing a fresh fetch on next request.
   */
  function invalidateCache() {
    lastFetchTime.value = null;
    fetchedAt.clear();
    loadedClassifications.value.clear();
    loadingState.value = 'idle';
    window.logService.debug('Variant cache invalidated');
  }

  /**
   * Clear all state (for testing or cleanup).
   */
  function $reset() {
    variants.value = [];
    loadingState.value = 'idle';
    loadedClassifications.value = new Set();
    fetchedAt.clear();
    lastFetchTime.value = null;
    error.value = null;
  }

  return {
    // State
    variants,
    loadingState,
    loadedClassifications,
    lastFetchTime,
    error,

    // Getters
    snvVariants,
    regionVariants,
    hasPathogenic,
    isComplete,
    totalCount,

    // Actions
    fetchByClassification,
    fetchProgressively,
    invalidateCache,
    $reset,

    // Utilities
    isRegionVariant,

    // Constants (exposed for testing)
    HNF1B_START,
    HNF1B_END,
    CACHE_TTL,
  };
});
