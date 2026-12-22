import { describe, it, expect } from 'vitest';
import { isVariantIndel, isVariantSpliceVariant } from '@/utils/geneVisualization';
import { isRangeVariant } from '@/utils/variants';

describe('isVariantSpliceVariant', () => {
  it('accepts donor and acceptor sites without a protein change', () => {
    expect(isVariantSpliceVariant({ transcript: 'NM_000458.4:c.544+1G>T' })).toBe(true);
    expect(isVariantSpliceVariant({ transcript: 'c.1046-2A>G', protein: '-' })).toBe(true);
  });

  it("rejects 5' UTR, deep intronic and protein-changing variants", () => {
    expect(isVariantSpliceVariant({ transcript: 'NM_000458.4:c.-150C>T' })).toBe(false);
    expect(isVariantSpliceVariant({ transcript: 'c.544+120A>G' })).toBe(false);
    expect(isVariantSpliceVariant({ transcript: 'c.544+1G>T', protein: 'p.?' })).toBe(false);
    expect(isVariantSpliceVariant({ transcript: '-' })).toBe(false);
    expect(isVariantSpliceVariant(null)).toBe(false);
  });
});

describe('range / indel threshold', () => {
  it('counts both ends of a range, so 50 bp is a range and 49 bp an indel', () => {
    const fifty = { hg38: '17:37700001-37700050:DEL' };
    const fortyNine = { hg38: '17:37700001-37700049:DEL' };
    expect([isRangeVariant(fifty), isVariantIndel(fifty)]).toEqual([true, false]);
    expect([isRangeVariant(fortyNine), isVariantIndel(fortyNine)]).toEqual([false, true]);
  });
});
