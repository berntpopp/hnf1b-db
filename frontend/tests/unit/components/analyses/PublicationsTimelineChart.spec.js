import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import * as components from 'vuetify/components';
import vuetify from '@/plugins/vuetify';

const { FakeChart } = vi.hoisted(() => {
  class FakeChart {
    constructor(ctx, config) {
      this.config = config;
      FakeChart.instances.push(this);
    }
    destroy() {
      this.destroyed = true;
    }
  }
  FakeChart.instances = [];
  FakeChart.register = () => {};
  return { FakeChart };
});
vi.mock('chart.js', async (importOriginal) => ({ ...(await importOriginal()), Chart: FakeChart }));
vi.mock('@/api', () => ({
  getPublicationsByType: vi.fn().mockResolvedValue({
    data: [
      { year: 2010, publication_type: 'research', phenopacket_count: 20 },
      { year: 2012, publication_type: 'research', phenopacket_count: 5 },
      { year: 2015, publication_type: 'case_report', phenopacket_count: 25 },
    ],
  }),
}));

import PublicationsTimelineChart from '@/components/analyses/PublicationsTimelineChart.vue';

enableAutoUnmount(afterEach);

const mountChart = async (mode) => {
  const wrapper = mount(PublicationsTimelineChart, { props: { mode }, global: { components } });
  await flushPromises();
  await nextTick();
  return wrapper;
};

describe('PublicationsTimelineChart', () => {
  beforeEach(() => {
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
    HTMLCanvasElement.prototype.getContext = () => ({});
    FakeChart.instances.length = 0;
    vuetify.theme.change('light');
  });

  it.each(['cumulative', 'annual'])('announces the real total in %s mode', async (mode) => {
    const wrapper = await mountChart(mode);
    expect(wrapper.vm.summarySource).toContain('Total 50 phenopackets');
  });

  it('draws text in the theme colour and redraws when the theme changes', async () => {
    await mountChart('annual');
    const colors = () => {
      const { options } = FakeChart.instances.at(-1).config;
      const { x, y } = options.scales;
      return [options.color, x.ticks.color, y.ticks.color, x.title.color, y.title.color];
    };
    const expected = () => Array(5).fill(vuetify.theme.current.value.colors['on-surface']);
    expect(colors()).toEqual(expected());
    const gridColor = () => FakeChart.instances.at(-1).config.options.scales.y.grid.color;
    expect(gridColor()).toBe('rgba(0, 0, 0, 0.15)');
    const before = FakeChart.instances.length;

    vuetify.theme.change('dark');
    await nextTick();
    expect(FakeChart.instances.length).toBe(before + 1);
    expect(FakeChart.instances[before - 1].destroyed).toBe(true);
    expect(colors()).toEqual(expected());
    expect(gridColor()).toBe('rgba(255, 255, 255, 0.15)');
  });
});
