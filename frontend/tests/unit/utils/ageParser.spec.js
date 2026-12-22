/** Unit tests for utils/ageParser. */
import { describe, it, expect } from 'vitest';
import { parseAge, formatAge, getOrganSystem } from '@/utils/ageParser';

describe('getOrganSystem', () => {
  /**
   * C2 (.planning/archive/plans/2026-07-30-ontology-data-quality.md): migration
   * ca9950e rewrote all 460 stored occurrences of HP:0033133 to HP:0033132
   * ("Renal cortical hypoechogeneity" -> "Renal cortical hyperechogenicity",
   * the correct, characteristic HNF1B ultrasound finding), but this
   * classifier still only keyed on the retired 33133 literal, so every
   * corrected feature fell through to 'other' instead of 'renal'.
   */
  it('classifies the current corpus id HP:0033132 (Renal cortical hyperechogenicity) as renal', () => {
    expect(getOrganSystem('HP:0033132')).toBe('renal');
  });

  it('still classifies the retired id HP:0033133 as renal, for historical documents', () => {
    expect(getOrganSystem('HP:0033133')).toBe('renal');
  });

  /**
   * Reviewer-flagged overlap: the renal numeric range (77-140) previously
   * ran before the genital check, and fully contained the genital range
   * (78-80), so the genital branch could never fire for those ids --
   * getOrganSystem('HP:0000078') returned 'renal' instead of 'genital'.
   * Confirmed by executing this module directly before fixing the branch
   * order (commit be491ca).
   *
   * Reordering the genital check ahead of renal, on its own, introduced a
   * second, independent regression on HP:0000079 ("Abnormality of the
   * urinary system", 329 stored occurrences, one of the six
   * laterality-policy terms): it sits numerically between the two genuinely
   * genital ids 78 and 80, so the naive `78..80` range swept it in as
   * 'genital' too, flipping it from its correct pre-existing 'renal'
   * classification. Caught in review after be491ca landed and fixed by
   * carving 79 out of the genital range explicitly. These four assertions
   * pin every id on that boundary so a future edit to either range cannot
   * silently repeat either mistake.
   */
  it('classifies HP:0000078 (Abnormality of the genital system) as genital', () => {
    expect(getOrganSystem('HP:0000078')).toBe('genital');
  });

  it('classifies HP:0000079 (Abnormality of the urinary system) as renal, not genital', () => {
    expect(getOrganSystem('HP:0000079')).toBe('renal');
  });

  it('classifies HP:0000080 (Abnormality of reproductive system physiology) as genital', () => {
    expect(getOrganSystem('HP:0000080')).toBe('genital');
  });

  it('still classifies HP:0000077 (Abnormality of the kidney) as renal', () => {
    expect(getOrganSystem('HP:0000077')).toBe('renal');
  });

  it('classifies a genital id in the second range (HP:0000811-815) as genital', () => {
    expect(getOrganSystem('HP:0000811')).toBe('genital');
  });

  it('returns other for a falsy or non-HPO id', () => {
    expect(getOrganSystem(null)).toBe('other');
    expect(getOrganSystem('ORPHA:2260')).toBe('other');
  });
});

describe('parseAge', () => {
  it('parses a full ISO8601 duration', () => {
    expect(parseAge('P5Y6M')).toBeCloseTo(5.5, 2);
  });

  it('parses ISO8601 week durations like P28W [DATA-07]', () => {
    expect(parseAge('P28W')).toBeCloseTo((28 * 7) / 365.25, 4);
  });

  it('parses compound durations including weeks', () => {
    expect(parseAge('P1Y2M3W4D')).toBeCloseTo(1 + 2 / 12 + (3 * 7 + 4) / 365.25, 4);
  });

  it('returns null for a falsy input', () => {
    expect(parseAge(null)).toBeNull();
    expect(parseAge('')).toBeNull();
  });
});

describe('formatAge', () => {
  it('formats birth as "Birth"', () => {
    expect(formatAge(0)).toBe('Birth');
  });

  it('formats a whole number of years without decimals', () => {
    expect(formatAge(5)).toBe('5 years');
  });

  it('returns "Unknown" for a missing age', () => {
    expect(formatAge(null)).toBe('Unknown');
    expect(formatAge(undefined)).toBe('Unknown');
  });
});
