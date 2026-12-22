// src/api/domain/variant_annotation.js — VEP variant annotation endpoints
import { apiClient } from '../transport';

/**
 * Annotate a variant using Ensembl Variant Effect Predictor (VEP).
 * Returns comprehensive variant annotations including consequence predictions,
 * impact severity, CADD scores, and gnomAD frequencies.
 *
 * @param {string} variant - Variant notation in one of these formats:
 *   - HGVS: "NM_000458.4:c.544+1G>A" or "NC_000017.11:g.37739439C>T"
 *   - VCF: "17-37739439-C-T" or "chr17-37739439-C-T"
 *   - rsID: "rs1568670479"
 * @returns {Promise} Axios promise with VEP annotation data
 *   - input: Original input notation
 *   - assembly, chromosome, position, allele_string: Place on GRCh38 and alleles
 *   - most_severe_consequence: Most severe predicted consequence (e.g., "missense_variant")
 *   - impact, gene_symbol, gene_id, transcript_id, hgvsc, hgvsp: Values of the primary transcript
 *   - cadd_score: CADD PHRED score or null
 *   - gnomad_af: gnomAD allele frequency or null
 *   - full_annotation: Complete VEP result
 */
export const annotateVariant = (variant) =>
  apiClient.post('/variants/annotate', null, {
    params: { variant },
  });
