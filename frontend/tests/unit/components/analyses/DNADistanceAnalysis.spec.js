import { describe, it, expect, beforeEach, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import * as components from 'vuetify/components';

vi.mock('@/api', () => ({ getVariants: vi.fn(), getReferenceGeneDnaDistances: vi.fn() }));

import { getReferenceGeneDnaDistances, getVariants } from '@/api';
import DNADistanceAnalysis from '@/components/analyses/DNADistanceAnalysis.vue';
import StatisticalDetailsPanel from '@/components/analyses/StatisticalDetailsPanel.vue';
import { calculateDescriptiveStats, mannWhitneyU } from '@/utils/statistics';

const missense = (position, pathogenicity, transcript = 'c.300C>T') => ({
  variant_id: `v${position}`,
  protein: `p.Arg${position}Gln`,
  transcript,
  pathogenicity,
});

describe('DNADistanceAnalysis', () => {
  beforeEach(() => {
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
    getReferenceGeneDnaDistances.mockResolvedValue({
      data: { residues: Array.from({ length: 20 }, (_, i) => ({ residue: 100 + i, distance: i })) },
    });
  });

  const load = async () => {
    const wrapper = mount(DNADistanceAnalysis, { shallow: true });
    await flushPromises();
    return wrapper.vm;
  };

  it('analyses variants from every page', async () => {
    getVariants.mockImplementation(async ({ page = 1 }) => ({
      data:
        page === 1
          ? [100, 101, 102].map((p) => missense(p, 'PATHOGENIC'))
          : [110, 111, 112].map((p) => missense(p, 'UNCERTAIN_SIGNIFICANCE')),
      meta: { totalPages: 2 },
    }));
    const vm = await load();
    expect(vm.pathogenicDistances).toHaveLength(3);
    expect(vm.vusDistances).toHaveLength(3);
    expect(vm.mannWhitneyResult.rankBiserial).toBe(-1);
  });

  it('drops an earlier test result when a group becomes too small', async () => {
    getVariants.mockResolvedValue({ data: [missense(100, 'PATHOGENIC')] });
    const vm = await load();
    vm.mannWhitneyResult = { pValue: 0.01 };
    vm.performStatisticalAnalysis();
    expect(vm.mannWhitneyResult).toBeNull();
  });
});

describe('StatisticalDetailsPanel', () => {
  const mountPanel = async (x, y) => {
    const wrapper = mount(StatisticalDetailsPanel, {
      props: {
        pathogenicStats: calculateDescriptiveStats(x),
        vusStats: calculateDescriptiveStats(y),
        mannWhitneyResult: mannWhitneyU(x, y),
      },
      global: { components },
    });
    await wrapper.find('button').trigger('click');
    return wrapper.text();
  };

  it('says what the sign of the effect size means', async () => {
    const text = await mountPanel([1, 2, 3], [4, 5, 6]);
    expect(text).toContain('-1.000');
    expect(text).toContain('P/LP values tend to be lower than VUS');
    expect(text).toContain('P/LP closer to DNA');
  });

  it('copes with a single value and equal medians', async () => {
    const text = await mountPanel([4], [4]);
    expect(text).toContain('n/a');
    expect(text).not.toContain('closer to DNA');
  });
});
