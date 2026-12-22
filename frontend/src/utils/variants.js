/**
 * Variant type detection and classification utilities.
 *
 * Provides functions to determine variant types from HGVS notation and genomic coordinates.
 * Handles SNVs, indels, CNVs, and other structural variants.
 *
 * @module utils/variants
 */

import { extractCNotation } from './hgvs';

// HNF1B gene boundaries on chromosome 17 (GRCh38)
// These constants are intentionally hardcoded for performance reasons to avoid
// API calls on every variant type check. Values are sourced from NCBI Gene ID 6928.
// Source: https://www.ncbi.nlm.nih.gov/gene/6928
// Coordinates: chr17:37,686,431-37,745,059 (GRCh38/hg38)
// Last verified: 2025-01
export const HNF1B_START = 37686431;
export const HNF1B_END = 37745059;

/**
 * Determine the variant type from HGVS notation and genomic coordinates.
 *
 * Detection priority:
 * 1. Large CNVs (from genomic coordinates)
 * 2. Complex indels (delins pattern)
 * 3. Simple deletions, duplications, insertions
 * 4. SNVs (single nucleotide variants)
 * 5. Fallback to stored variant_type
 *
 * @param {Object} variant - Variant object with transcript, hg38, and variant_type fields
 * @param {Object} options - Optional configuration
 * @param {boolean} options.specificCNVType - If true, returns specific type (deletion/duplication) for CNVs instead of generic "CNV"
 * @returns {string} Variant type classification
 *
 * @example
 * getVariantType({ hg38: '17:36459258-37832869:DEL' }) // Returns: 'CNV'
 * getVariantType({ hg38: '17:36459258-37832869:DEL' }, { specificCNVType: true }) // Returns: 'deletion'
 * getVariantType({ transcript: 'NM_000458.4:c.544delinsAG' }) // Returns: 'indel'
 * getVariantType({ transcript: 'NM_000458.4:c.544del' }) // Returns: 'deletion'
 * getVariantType({ transcript: 'NM_000458.4:c.544G>T' }) // Returns: 'SNV'
 */
export function getVariantType(variant, options = {}) {
  if (!variant) return 'Unknown';

  // Check if this is a large CNV (has genomic coordinates in format chr:start-end)
  // CNVs are typically whole gene or multi-gene deletions/duplications
  if (variant.hg38) {
    const cnvMatch = variant.hg38.match(/(\d+|X|Y|MT?):(\d+)-(\d+):([A-Z]+)?/);
    if (cnvMatch) {
      // If specificCNVType is requested and we have the SV type, return specific type
      if (options.specificCNVType && cnvMatch[4]) {
        const svType = cnvMatch[4]; // DEL, DUP, etc.
        if (svType === 'DEL') return 'deletion';
        if (svType === 'DUP') return 'duplication';
        return svType.toLowerCase();
      }
      // Otherwise return generic "CNV" for list views
      return 'CNV';
    }
  }

  // For small variants, detect type from c. notation
  const cNotation = extractCNotation(variant.transcript);

  if (cNotation && cNotation !== '-') {
    // Check for delins (complex indels) FIRST before checking for simple del/ins
    // Match patterns like "delins", "delGCTCTGins", "delAins" etc.
    if (/del[A-Z]*ins/.test(cNotation)) {
      return 'indel';
    }

    // Check for deletions (but not duplications)
    if (/del/.test(cNotation) && !/dup/.test(cNotation)) {
      return 'deletion';
    }

    // Check for duplications
    if (/dup/.test(cNotation)) {
      return 'duplication';
    }

    // Check for insertions
    if (/ins/.test(cNotation)) {
      return 'insertion';
    }

    // Check for substitutions (true SNVs: single position with >)
    if (/>\w$/.test(cNotation) && !/[+-]/.test(cNotation) && !/_/.test(cNotation)) {
      return 'SNV';
    }
  }

  // Fall back to stored variant_type
  return variant.variant_type || 'Unknown';
}

/**
 * Check if a variant is a Copy Number Variant (CNV).
 * CNVs are large structural variants (>= 50bp) or explicitly typed as CNV.
 *
 * @param {Object} variant - Variant object with hg38 and/or variant_type/type field
 * @returns {boolean} True if variant is a CNV
 *
 * @example
 * isCNV({ hg38: '17:36000000-36200000:DEL' }) // Returns: true (large CNV)
 * isCNV({ hg38: '17:37690000-37740000:DEL' }) // Returns: true (intragenic CNV >= 50bp)
 * isCNV({ hg38: '17:37686431:A:G' }) // Returns: false (SNV)
 * isCNV({ variant_type: 'CNV' }) // Returns: true (explicit type)
 */
export function isCNV(variant) {
  if (!variant) return false;
  if (variant.variant_type === 'CNV' || variant.type === 'CNV') return true;
  if (!variant.hg38) return false;

  // Parse genomic coordinates: chr:start-end:...
  const match = variant.hg38.match(/(\d+|X|Y|MT?):(\d+)-(\d+):/);
  if (!match) return false;

  const start = parseInt(match[2]);
  const end = parseInt(match[3]);
  // Coordinates are 1-based and inclusive.
  const size = Math.abs(end - start) + 1;

  return size >= 50;
}

/**
 * Check if a variant is an indel (insertion-deletion).
 * Complex variants with both deletion and insertion components.
 *
 * @param {Object} variant - Variant object with transcript field
 * @returns {boolean} True if variant is an indel
 *
 * @example
 * isIndel({ transcript: 'NM_000458.4:c.544delinsAG' }) // Returns: true
 * isIndel({ transcript: 'NM_000458.4:c.544del' }) // Returns: false
 */
export function isIndel(variant) {
  const cNotation = extractCNotation(variant?.transcript);
  if (!cNotation || cNotation === '-') return false;

  return /del[A-Z]*ins/.test(cNotation);
}

/**
 * Intronic offset of a c. notation: how far a variant lies from the exon.
 *
 * The digit required before the sign keeps UTR positions out (c.-150 is the
 * 5' UTR, not an acceptor site). Same rule as the backend's splice regexes,
 * `[0-9][+-]N(?![0-9])`.
 *
 * @param {string|null|undefined} transcript - HGVS transcript notation
 * @returns {{sign: '+'|'-', distance: number}|null} Offset, or null if exonic/UTR
 *
 * @example
 * getIntronicOffset('NM_000458.4:c.544+1G>T') // Returns: { sign: '+', distance: 1 }
 * getIntronicOffset('NM_000458.4:c.-150C>T') // Returns: null
 */
export function getIntronicOffset(transcript) {
  const match = extractCNotation(transcript).match(/[0-9]([+-])([0-9]+)/);
  return match ? { sign: match[1], distance: parseInt(match[2], 10) } : null;
}

/**
 * Splice consequence of a c. notation: donor +1 to +6, acceptor -1 to -3.
 *
 * @param {string|null|undefined} transcript - HGVS transcript notation
 * @returns {'Splice Donor'|'Splice Acceptor'|'Intronic Variant'|null} Null if not intronic
 */
export function getSpliceConsequence(transcript) {
  const offset = getIntronicOffset(transcript);
  if (!offset) return null;
  if (offset.sign === '+' && offset.distance <= 6) return 'Splice Donor';
  if (offset.sign === '-' && offset.distance <= 3) return 'Splice Acceptor';
  return 'Intronic Variant';
}

/**
 * Get variant size in base pairs from HGVS notation or genomic coordinates.
 *
 * @param {Object} variant - Variant object with transcript and/or hg38 fields
 * @param {Object} options - Optional configuration
 * @param {boolean} options.formatted - If true, returns human-readable format (e.g., "2.5 Mb", "15.3 kb", "544 bp")
 * @returns {number|string|null} Variant size in bp (or formatted string if options.formatted=true), or null if not determinable
 *
 * @example
 * getVariantSize({ hg38: '17:36459258-37832869:...' }) // Returns: 1373612
 * getVariantSize({ hg38: '17:36459258-37832869:...' }, { formatted: true }) // Returns: "1.37 Mb"
 * getVariantSize({ transcript: 'NM_000458.4:c.544_547del' }) // Returns: 4
 * getVariantSize({ transcript: 'NM_000458.4:c.544G>T' }) // Returns: 1
 */
export function getVariantSize(variant, options = {}) {
  if (!variant) return null;

  let sizeInBp = null;

  // Try genomic coordinates first (most accurate)
  if (variant.hg38) {
    const match = variant.hg38.match(/(\d+|X|Y|MT?):(\d+)-(\d+):/);
    if (match) {
      const start = parseInt(match[2]);
      const end = parseInt(match[3]);
      sizeInBp = end - start + 1; // 1-based inclusive coordinates
    }
  }

  // Try to determine from c. notation if genomic coordinates not available
  if (sizeInBp === null) {
    const cNotation = extractCNotation(variant.transcript);
    if (cNotation && cNotation !== '-') {
      // Range deletion/duplication: c.544_547del
      const rangeMatch = cNotation.match(/(\d+)_(\d+)/);
      if (rangeMatch) {
        const start = parseInt(rangeMatch[1]);
        const end = parseInt(rangeMatch[2]);
        sizeInBp = end - start + 1;
      }
      // Single position change: c.544G>T
      else if (/^\d+[A-Z]>[A-Z]$/.test(cNotation) || /^c\.\d+[A-Z]>[A-Z]$/.test(cNotation)) {
        sizeInBp = 1;
      }
    }
  }

  if (sizeInBp === null) return null;

  // Return formatted string if requested
  if (options.formatted) {
    if (sizeInBp >= 1000000) {
      return `${(sizeInBp / 1000000).toFixed(2)} Mb`;
    } else if (sizeInBp >= 1000) {
      return `${(sizeInBp / 1000).toFixed(2)} kb`;
    } else {
      return `${sizeInBp.toLocaleString()} bp`;
    }
  }

  return sizeInBp;
}

/**
 * Extract CNV details from HG38 genomic coordinates.
 *
 * @param {Object} variant - Variant object with hg38 field
 * @returns {Object|null} CNV details with chromosome, start, end, and type, or null if not a CNV
 *
 * @example
 * getCNVDetails({ hg38: '17:36459258-37832869:DEL' })
 * // Returns: { chromosome: '17', start: '36459258', end: '37832869', type: 'DEL' }
 */
export function getCNVDetails(variant) {
  if (!variant || !variant.hg38) return null;

  const match = variant.hg38.match(/(\d+|X|Y|MT?):(\d+)-(\d+):([A-Z]+)?/);
  if (match) {
    return {
      chromosome: match[1],
      start: match[2],
      end: match[3],
      type: match[4] || null,
    };
  }

  return null;
}
