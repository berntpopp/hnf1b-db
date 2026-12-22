/**
 * HNF1B Protein Domain Utilities
 *
 * Shared utilities for working with protein domains and amino acid positions.
 * Extracted from HNF1BProteinVisualization.vue for reuse across components.
 *
 * Domain data source: UniProt P35680, fetched from backend API.
 */

import { extractPNotation } from './hgvs';

/**
 * Amino-acid ranges of the HNF1B domains (UniProt P35680), by short name.
 * Must match HNF1B_PROTEIN_DOMAINS in the backend. The 2D plot replaces them
 * with the API's values when it has them.
 */
export const HNF1B_DOMAIN_RANGES = Object.freeze({
  Dim: { start: 1, end: 31 },
  'POU-S': { start: 90, end: 173 },
  'POU-H': { start: 232, end: 305 },
  TAD: { start: 314, end: 557 },
});

/**
 * Extract amino acid position from HGVS protein notation.
 * This is extracted from HNF1BProteinVisualization.vue:extractAAPosition()
 *
 * @param {Object} variant - Variant object with 'protein' field
 * @returns {number|null} - Amino acid position or null if cannot be extracted
 *
 * @example
 * extractAAPosition({ protein: "NP_000449.1:p.Arg177Ter" }) // Returns: 177
 * extractAAPosition({ protein: "NP_000449.1:p.Ser546Phe" }) // Returns: 546
 * extractAAPosition({ protein: "NP_000449.1:p.Arg177_Ser178del" }) // Returns: 177 (start position)
 */
export function extractAAPosition(variant) {
  // Parse amino acid position from HGVS protein notation
  if (!variant || !variant.protein) return null;

  const pNotation = extractPNotation(variant.protein);
  if (!pNotation) return null;

  // Match various patterns:
  // - p.Arg177Ter (nonsense)
  // - p.Ser546Phe (missense)
  // - p.Met1? (unknown start)
  // - p.Arg177del (deletion)
  // - p.Arg177_Ser178del (deletion range - use start position)
  // - p.Arg177dup (duplication)
  // - p.Arg177_Ser178dup (duplication range - use start position)
  const match = pNotation.match(
    /p\.([A-Z][a-z]{2})?(\d+)(_[A-Z][a-z]{2}\d+)?(del|dup|ins|Ter|[A-Z][a-z]{2}|\?)?/
  );
  if (match && match[2]) {
    return parseInt(match[2]);
  }

  return null;
}
