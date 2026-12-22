import { describe, it, expect } from 'vitest';
import { mount } from '@vue/test-utils';
import StackedBarChart from '@/components/analyses/StackedBarChart.vue';

SVGElement.prototype.getComputedTextLength ??= () => 0;

const feature = (label, id, present, absent, notReported) => ({
  label,
  count: present,
  details: {
    hpo_id: id,
    present_count: present,
    absent_count: absent,
    not_reported_count: notReported,
  },
});

// 100 people. Stages are mutually exclusive here: 40 have CKD, 10 were assessed without.
const FEATURES = [
  feature('Renal cyst', 'HP:0000107', 50, 10, 40),
  feature('Stage 3 chronic kidney disease', 'HP:0012625', 20, 10, 70),
  feature('Hypomagnesemia', 'HP:0002917', 18, 5, 77),
  feature('Stage 5 chronic kidney disease', 'HP:0003774', 15, 10, 75),
  feature('Chronic kidney disease', 'HP:0012622', 5, 10, 85),
];
const CKD = { present: 40, absent: 10, not_reported: 50, total: 100 };

const mountChart = (props) =>
  mount(StackedBarChart, {
    props: { chartData: FEATURES, ...props },
    global: { stubs: { ChartExportMenu: true } },
  });

describe('StackedBarChart CKD bar', () => {
  it('uses the individual counts from the summary endpoint', () => {
    const wrapper = mountChart({ ckdSummary: CKD });
    expect(
      wrapper.vm.exportRows.map((r) => [r.feature, r.present, r.absent, r.not_reported])
    ).toEqual([
      ['Renal cyst', 50, 10, 40],
      ['Chronic kidney disease (any stage)', 40, 10, 50],
      ['Hypomagnesemia', 18, 5, 77],
    ]);
    expect(wrapper.find('.chart-note').exists()).toBe(false);
  });

  it('shows the same rows in the chart, the table and the summary text', () => {
    const wrapper = mountChart({ ckdSummary: CKD, displayLimit: 2 });
    const bars = wrapper.element.querySelectorAll('g[fill="#4CAF50"] rect');
    expect(bars).toHaveLength(2);
    expect(wrapper.findAll('tbody tr')).toHaveLength(2);
    expect(wrapper.text()).toContain('Chronic kidney disease (any stage): 40 present, 10 absent');
  });

  it('reports penetrance among assessed individuals', () => {
    const wrapper = mountChart({ ckdSummary: CKD });
    const bar = wrapper.element.querySelectorAll('g[fill="#4CAF50"] rect')[1];
    bar.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    expect(wrapper.element.querySelector('.tooltip').textContent).toContain(
      'Penetrance: 80.0% (40/50 reported)'
    );
  });

  it('keeps the separate terms and says so when the summary is missing', () => {
    const wrapper = mountChart({ ckdSummary: null });
    expect(wrapper.vm.exportRows.map((r) => r.feature)).toEqual(FEATURES.map((f) => f.label));
    expect(wrapper.find('.chart-note').text()).toContain('could not be loaded');
  });

  it('has no note when no CKD term is in the data', () => {
    const wrapper = mountChart({ chartData: [FEATURES[0]], ckdSummary: null });
    expect(wrapper.find('.chart-note').exists()).toBe(false);
  });
});
