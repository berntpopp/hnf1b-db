/**
 * Unit tests for src/utils/statistics.js.
 *
 * The Mann-Whitney U test feeds the DNA-distance analysis (P/LP vs VUS), so
 * both p-value paths are pinned to reference values from R's `wilcox.test`
 * and `pnorm`: the normal approximation must use the standard normal CDF,
 * and the exact branch must not sum cumulative counts twice.
 */
import { describe, it, expect } from 'vitest';
import {
  calculateDescriptiveStats,
  describeRankBiserial,
  mannWhitneyU,
  normalCDF,
  quantile,
} from '@/utils/statistics';

describe('normalCDF', () => {
  it('matches the standard normal CDF', () => {
    expect(normalCDF(0)).toBeCloseTo(0.5, 6);
    expect(normalCDF(1.96)).toBeCloseTo(0.975, 5);
    expect(normalCDF(-1.96)).toBeCloseTo(0.025, 5);
    expect(normalCDF(1)).toBeCloseTo(0.8413, 4);
  });
});

describe('mannWhitneyU', () => {
  it('uses the exact null distribution without cumulative double counting', () => {
    const p1 = mannWhitneyU([1, 2, 3], [4, 5, 6]);
    expect(p1).toMatchObject({ U: 0, method: 'exact' });
    expect(p1.pValue).toBeCloseTo(0.1, 10);

    const p2 = mannWhitneyU([1, 2, 4], [3, 5, 6]);
    expect(p2).toMatchObject({ U: 1, method: 'exact' });
    expect(p2.pValue).toBeCloseTo(0.2, 10);

    const p3 = mannWhitneyU([1, 3, 4], [2, 5, 6]);
    expect(p3).toMatchObject({ U: 2, method: 'exact' });
    expect(p3.pValue).toBeCloseTo(0.4, 10);
  });

  it('reports the normal-approximation p-value on the standard normal scale', () => {
    const x = Array.from({ length: 25 }, (_, i) => i);
    const y = Array.from({ length: 25 }, (_, i) => 8.5 + i);
    const result = mannWhitneyU(x, y);
    expect(result).toMatchObject({ U: 136, method: 'normal' });
    // R: wilcox.test(x, y, exact = FALSE)$p.value == 6.3815e-04
    expect(result.pValue).toBeCloseTo(6.3815e-4, 6);
  });

  it('never reports a p-value above 1', () => {
    expect(mannWhitneyU([1, 2, 3], [1, 2, 3]).pValue).toBe(1);
    expect(mannWhitneyU([5, 5], [5, 5]).pValue).toBeCloseTo(1, 6);
  });

  it('signs the rank-biserial correlation by which group ranks higher', () => {
    expect(mannWhitneyU([1, 2, 3], [4, 5, 6]).rankBiserial).toBe(-1);
    expect(mannWhitneyU([4, 5, 6], [1, 2, 3]).rankBiserial).toBe(1);
    expect(mannWhitneyU([1, 2, 3], [1, 2, 3]).rankBiserial).toBe(0);
    // Pairs with x > y: 1 of 9, so r = 2 * 1/9 - 1.
    expect(mannWhitneyU([1, 2, 4], [3, 5, 6]).rankBiserial).toBeCloseTo(-7 / 9, 10);
  });
});

describe('describeRankBiserial', () => {
  it('spells out what the sign means for the two named groups', () => {
    expect(describeRankBiserial(-0.4, 'P/LP', 'VUS')).toBe('P/LP values tend to be lower than VUS');
    expect(describeRankBiserial(0.4, 'P/LP', 'VUS')).toBe('P/LP values tend to be higher than VUS');
    expect(describeRankBiserial(0, 'P/LP', 'VUS')).toBe('Neither group tends to be higher');
  });
});

describe('quantile (type 7, as in R and NumPy defaults)', () => {
  it('interpolates between order statistics', () => {
    expect(quantile([2, 3, 4, 30], 0.25)).toBeCloseTo(2.75, 10);
    expect(quantile([2, 3, 4, 30], 0.5)).toBeCloseTo(3.5, 10);
    expect(quantile([2, 3, 4, 30], 0.75)).toBeCloseTo(10.5, 10);
    expect(quantile([7], 0.75)).toBe(7);
    expect(quantile([], 0.5)).toBeNull();
  });
});

describe('calculateDescriptiveStats', () => {
  it('uses type-7 quartiles and the sample standard deviation', () => {
    const stats = calculateDescriptiveStats([30, 2, 4, 3]);
    expect(stats).toMatchObject({ count: 4, median: 3.5, min: 2, max: 30 });
    expect(stats.q1).toBeCloseTo(2.75, 10);
    expect(stats.q3).toBeCloseTo(10.5, 10);
    // R: sd(c(1, 2, 3, 4, 5)) == 1.581139
    expect(calculateDescriptiveStats([1, 2, 3, 4, 5]).stdDev).toBeCloseTo(1.581139, 6);
  });

  it('has no standard deviation for a single value', () => {
    expect(calculateDescriptiveStats([4])).toMatchObject({ count: 1, stdDev: null, q1: 4, q3: 4 });
    expect(calculateDescriptiveStats([])).toBeNull();
  });
});
