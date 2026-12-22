import { ref } from 'vue';
import { apiClient } from '@/api';
import { formatApiError } from '@/utils/apiError';
import { createLatestRequest } from '@/utils/latestRequest';

/**
 * VEP annotation of one variant notation.
 *
 * `annotatedNotation` names the notation `annotation` belongs to. Call `reset()`
 * when the notation changes: a late response is then dropped, so one variant's
 * consequence can never be shown, or saved, for another.
 */
export function useVariantAnnotation() {
  const annotation = ref(null);
  const annotatedNotation = ref(null);
  const loading = ref(false);
  const error = ref(null);
  const latest = createLatestRequest();

  /** @param {string} variant - Variant notation (HGVS, VCF or rsID) */
  async function annotateVariant(variant) {
    reset();
    const isCurrent = latest.begin();
    loading.value = true;

    try {
      const { data } = await apiClient.post('/variants/annotate', null, { params: { variant } });
      if (!isCurrent()) return;

      annotation.value = data;
      annotatedNotation.value = variant;
      window.logService.info('Variant annotated with VEP', {
        variant,
        consequence: data.most_severe_consequence,
        impact: data.impact,
        geneSymbol: data.gene_symbol,
      });
    } catch (err) {
      if (!isCurrent()) return;
      error.value = formatApiError(err, 'Failed to annotate variant');
      window.logService.error('Variant annotation failed', { variant, error: err.message });
    } finally {
      if (isCurrent()) loading.value = false;
    }
  }

  function reset() {
    latest.invalidate();
    annotation.value = null;
    annotatedNotation.value = null;
    loading.value = false;
    error.value = null;
  }

  return { annotation, annotatedNotation, loading, error, annotateVariant, reset };
}
