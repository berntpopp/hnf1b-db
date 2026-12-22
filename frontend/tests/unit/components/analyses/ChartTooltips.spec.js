/**
 * Labels in chart tooltips come from the database (phenotype labels, subject
 * ids, variant names) and must never be parsed as HTML.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { mount } from '@vue/test-utils';
import StackedBarChart from '@/components/analyses/StackedBarChart.vue';
import DonutChart from '@/components/analyses/DonutChart.vue';
import VariantComparisonChart from '@/components/analyses/VariantComparisonChart.vue';
import BoxPlotChart from '@/components/analyses/BoxPlotChart.vue';
import PhenotypeHeatmap from '@/components/analyses/PhenotypeHeatmap.vue';

const HOSTILE = '<img src=x onerror=alert(1)>';

SVGElement.prototype.getComputedTextLength ??= () => 0;

const mountChart = (component, props) =>
  mount(component, {
    props,
    attachTo: document.body,
    global: {
      stubs: { ChartExportMenu: true, RouterLink: true },
      mocks: { $router: { push: vi.fn() } },
    },
  });

const hover = (node) =>
  node.dispatchEvent(new MouseEvent('mouseover', { bubbles: true, clientX: 5, clientY: 5 }));

afterEach(() => {
  document.body.innerHTML = '';
});

const comparison = {
  group1_name: HOSTILE,
  group2_name: 'B',
  group1_count: 4,
  group2_count: 4,
  phenotypes: [
    {
      hpo_id: 'HP:1',
      hpo_label: HOSTILE,
      group1_present: 3,
      group1_absent: 1,
      group1_total: 4,
      group1_percentage: 75,
      group2_present: 1,
      group2_absent: 3,
      group2_total: 4,
      group2_percentage: 25,
      p_value: 0.5,
      p_value_fdr: 0.5,
      effect_size: 0.1,
      significant: false,
    },
  ],
};

describe('chart tooltips show database text as text', () => {
  it('stacked bar chart', () => {
    const wrapper = mountChart(StackedBarChart, {
      chartData: [
        {
          label: HOSTILE,
          details: { hpo_id: 'HP:1', present_count: 2, absent_count: 1, not_reported_count: 1 },
        },
      ],
    });
    hover(wrapper.element.querySelector('g[fill="#4CAF50"] rect'));
    expect(wrapper.element.querySelector('.tooltip').textContent).toContain(HOSTILE);
    expect(document.querySelector('img')).toBeNull();
  });

  it('donut chart, tooltip and legend', () => {
    const wrapper = mountChart(DonutChart, {
      chartData: { total_count: 1, grouped_counts: [{ _id: HOSTILE, count: 1 }] },
    });
    hover(wrapper.element.querySelector('path.slice'));
    expect(wrapper.element.querySelector('.tooltip').textContent).toContain(HOSTILE);
    expect(wrapper.element.querySelector('.legend').textContent).toContain(HOSTILE);
    expect(document.querySelector('img')).toBeNull();
  });

  it.each([
    ['bar-group1-yes', 'PresentCount: 3 / 4Percentage: 75.0%'],
    ['bar-group1-no', 'AbsentCount: 1 / 4Percentage: 25.0%'],
    ['bar-group2-yes', 'PresentCount: 1 / 4Percentage: 25.0%'],
    ['bar-group2-no', 'AbsentCount: 3 / 4Percentage: 75.0%'],
  ])('variant comparison chart, %s', (bar, expected) => {
    const wrapper = mountChart(VariantComparisonChart, {
      comparisonData: comparison,
      comparisonType: 'cnv_vs_point_mutation',
    });
    hover(wrapper.element.querySelector(`.${bar}`));
    const tooltip = document.querySelector('.variant-comparison-tooltip');
    expect(tooltip.textContent).toContain(HOSTILE);
    expect(tooltip.textContent).toContain(expected);
    expect(document.querySelector('img')).toBeNull();
  });

  const RECORDED = 'with the phenotype recorded';
  it.each([
    ['reported_only', RECORDED, 'counts? only people for whom', 'with phenotype recorded'],
    ['all_cases', 'all people in the group', 'count everybody in the group', 'in group'],
  ])('variant comparison chart says whom the %s percentages count', (mode, axis, note, total) => {
    const wrapper = mountChart(VariantComparisonChart, {
      comparisonData: { ...comparison, metadata: { reporting_mode: mode } },
    });
    const texts = (selector) =>
      [...wrapper.element.querySelectorAll(selector)].map((node) => node.textContent).join(' ');
    expect(texts('.y-axis-label')).toContain(axis);
    expect(texts('.denominator-note')).toMatch(new RegExp(note));
    expect(texts('th')).toContain(`B ${total}`);
    hover(wrapper.element.querySelector('.bar-group1-yes'));
    expect(document.querySelector('.variant-comparison-tooltip').textContent).toContain(
      mode === 'all_cases' ? '3 / 4 in the group' : `3 / 4 ${RECORDED}`
    );
  });

  it('box plot', async () => {
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(800);
    const wrapper = mountChart(BoxPlotChart, {
      pathogenicDistances: [
        { protein: HOSTILE, distance: 3, aaPosition: 100, category: 'close' },
        { protein: 'p.B', distance: 5, aaPosition: 101, category: 'medium' },
      ],
      vusDistances: [{ protein: 'p.C', distance: 9, aaPosition: 102, category: 'medium' }],
    });
    await wrapper.vm.$nextTick();
    hover(wrapper.element.querySelector('circle'));
    expect(document.querySelector('.dna-distance-tooltip').textContent).toContain(HOSTILE);
    expect(document.querySelector('img')).toBeNull();
  });

  it('phenotype heatmap', async () => {
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(900);
    const wrapper = mountChart(PhenotypeHeatmap, {
      individuals: [
        {
          phenopacketId: 'p-1',
          subjectId: HOSTILE,
          features: [{ type: { id: 'HP:0000107', label: HOSTILE }, excluded: false }],
        },
      ],
      chartName: 'Heatmap',
    });
    await wrapper.vm.$nextTick();
    const cell = wrapper.element.querySelector('rect[rx="3"]');
    expect(cell).not.toBeNull();
    hover(cell);
    const tooltip = [...wrapper.element.querySelectorAll('div')].find((el) =>
      el.textContent.startsWith(HOSTILE)
    );
    expect(tooltip.textContent).toContain('Present');
    expect(document.querySelector('img')).toBeNull();
  });
});
