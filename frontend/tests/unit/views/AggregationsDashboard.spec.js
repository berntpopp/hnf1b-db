/**
 * Request handling of the aggregations dashboard: what is shown must belong to
 * the current selection, whatever order responses arrive in.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { reactive } from 'vue';
import * as components from 'vuetify/components';

const mockRoute = reactive({ query: {}, path: '/aggregations' });
const mockRouter = {
  push: vi.fn().mockResolvedValue(undefined),
  replace: vi.fn().mockResolvedValue(undefined),
};
vi.mock('vue-router', () => ({ useRoute: () => mockRoute, useRouter: () => mockRouter }));

const api = vi.hoisted(() => ({
  getSexDistribution: vi.fn(),
  getAgeOfOnsetAggregation: vi.fn(),
  getKidneyStages: vi.fn(),
  getVariantPathogenicity: vi.fn(),
  getVariantTypes: vi.fn(),
  getPublicationTypes: vi.fn(),
  getPhenotypicFeaturesAggregation: vi.fn(),
  getCkdSummary: vi.fn(),
  compareVariantTypes: vi.fn(),
  getSurvivalData: vi.fn(),
  startVariantSync: vi.fn(),
}));
vi.mock('@/api', () => api);

import AggregationsDashboard from '@/views/AggregationsDashboard.vue';

const chart = (name, props) => ({ name, props, template: `<div class="stub-${name}" />` });
const stubs = {
  DonutChart: chart('DonutChart', ['chartData', 'colorMap', 'chartName', 'width', 'height']),
  StackedBarChart: chart('StackedBarChart', ['chartData', 'ckdSummary', 'displayLimit']),
  VariantComparisonChart: chart('VariantComparisonChart', [
    'comparisonData',
    'comparisonType',
    'organSystemFilter',
  ]),
  KaplanMeierChart: chart('KaplanMeierChart', ['survivalData']),
  SurvivalDataPanels: chart('SurvivalDataPanels', ['survivalData']),
  PublicationsTimelineChart: true,
  DNADistanceAnalysis: true,
  SavedFiltersMenu: chart('SavedFiltersMenu', ['currentFilters']),
};

let idle;
let mounted = [];

async function mountDashboard(query = {}) {
  mockRoute.query = query;
  const wrapper = mount(AggregationsDashboard, {
    global: { components, stubs },
  });
  mounted.push(wrapper);
  await flushPromises();
  return wrapper;
}

const applyFilters = async (wrapper, filters) => {
  wrapper.findComponent({ name: 'SavedFiltersMenu' }).vm.$emit('apply', filters);
  await flushPromises();
};

/** Make a mock resolve by hand; returns the pending calls in order. */
function deferred(mock) {
  const calls = [];
  mock.mockImplementation(
    (params) => new Promise((resolve, reject) => calls.push({ params, resolve, reject }))
  );
  return calls;
}

afterEach(() => {
  mounted.forEach((wrapper) => wrapper.unmount());
  mounted = [];
});

beforeEach(() => {
  window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
  idle = [];
  window.requestIdleCallback = (cb) => idle.push(cb);
  Object.values(api).forEach((mock) => mock.mockReset().mockResolvedValue({ data: [] }));
  api.compareVariantTypes.mockImplementation(async ({ comparison }) => ({
    data: { group1_name: comparison, phenotypes: [], metadata: { comparison_type: comparison } },
  }));
  api.getSurvivalData.mockImplementation(async (params) => ({ data: { ...params, groups: [] } }));
});

describe('AggregationsDashboard requests', () => {
  it('only calls listed aggregations, whatever the URL says', async () => {
    await mountDashboard({ aggregation: 'startVariantSync' });
    expect(api.startVariantSync).not.toHaveBeenCalled();
    expect(api.getSexDistribution).toHaveBeenCalledTimes(1);
  });

  it('fetches once when the category changes', async () => {
    const wrapper = await mountDashboard();
    await applyFilters(wrapper, { category: 'Variants' });
    expect(api.getVariantPathogenicity).toHaveBeenCalledTimes(1);
    expect(api.getSexDistribution).toHaveBeenCalledTimes(1);
  });

  it('keeps the newest donut when responses arrive out of order', async () => {
    const slow = deferred(api.getSexDistribution);
    const wrapper = await mountDashboard();
    api.getKidneyStages.mockResolvedValue({ data: [{ label: 'Stage 3', count: 4 }] });
    await applyFilters(wrapper, { aggregation: 'getKidneyStages' });
    slow[0].resolve({ data: [{ label: 'MALE', count: 9 }] });
    await flushPromises();
    const donut = wrapper.findComponent({ name: 'DonutChart' });
    expect(donut.props('chartData').grouped_counts).toEqual([{ _id: 'Stage 3', count: 4 }]);
    expect(donut.props('chartName')).toContain('Kidney Disease Stages');
    expect(donut.props('colorMap')).toBeNull();
  });

  it('matches semantic colours to the labels the donut shows', async () => {
    api.getVariantTypes.mockResolvedValue({ data: [{ label: 'SNV', count: 1 }] });
    const wrapper = await mountDashboard({ category: 'Variants', aggregation: 'getVariantTypes' });
    const donut = wrapper.findComponent({ name: 'DonutChart' });
    const [slice] = donut.props('chartData').grouped_counts;
    expect(slice._id).toBe('SNV');
    expect(donut.props('colorMap')[slice._id]).toBe('#388E3C');
  });

  it('shows the last survival selection when responses arrive out of order', async () => {
    const calls = deferred(api.getSurvivalData);
    const wrapper = await mountDashboard({ tab: 'survival' });
    await applyFilters(wrapper, { survivalEndpoint: 'stage_5_ckd' });
    calls[1].resolve({ data: { endpoint: 'stage_5_ckd', groups: [] } });
    await flushPromises();
    calls[0].resolve({ data: { endpoint: 'ckd_stage_3_plus', groups: [] } });
    await flushPromises();
    const km = wrapper.findComponent({ name: 'KaplanMeierChart' });
    expect(km.props('survivalData').endpoint).toBe('stage_5_ckd');
  });

  it('does not show the previous analysis after leaving a tab resets its selectors', async () => {
    const wrapper = await mountDashboard({
      tab: 'survival',
      survivalComparison: 'pathogenicity',
      survivalEndpoint: 'stage_5_ckd',
    });
    await applyFilters(wrapper, { tab: 'donut' });
    await applyFilters(wrapper, { tab: 'survival' });
    const km = wrapper.findComponent({ name: 'KaplanMeierChart' });
    expect(km.props('survivalData')).toMatchObject({
      comparison: 'variant_type',
      endpoint: 'ckd_stage_3_plus',
    });
  });

  it('labels comparison bars by the data shown, not by the selector', async () => {
    const wrapper = await mountDashboard({
      tab: 'variant-comparison',
      comparison: 'cnv_vs_point_mutation',
    });
    const type = () =>
      wrapper.findComponent({ name: 'VariantComparisonChart' }).props('comparisonType');
    expect(type()).toBe('cnv_vs_point_mutation');
    expect(api.compareVariantTypes.mock.calls[0][0].reporting_mode).toBe('reported_only');
    await applyFilters(wrapper, { tab: 'donut' });
    await applyFilters(wrapper, { tab: 'variant-comparison' });
    expect(api.compareVariantTypes).toHaveBeenCalledTimes(2);
    expect(type()).toBe('truncating_vs_non_truncating');
  });

  it('clears the error banner once a request succeeds', async () => {
    api.getSexDistribution.mockRejectedValueOnce(new Error('boom'));
    const wrapper = await mountDashboard();
    const banner = () => wrapper.find('[data-testid="aggregations-page-error"]');
    expect(banner().text()).toContain('boom');
    await applyFilters(wrapper, { aggregation: 'getKidneyStages' });
    expect(banner().exists()).toBe(false);
  });

  it('keeps a failed background preload off the banner', async () => {
    api.getSurvivalData.mockRejectedValue(new Error('offline'));
    const wrapper = await mountDashboard();
    idle.forEach((cb) => cb());
    await flushPromises();
    expect(api.getSurvivalData).toHaveBeenCalledTimes(1);
    expect(wrapper.find('[data-testid="aggregations-page-error"]').exists()).toBe(false);
  });

  it('passes the CKD summary on, or null when that call fails', async () => {
    const summary = { present: 5, absent: 3, not_reported: 2, total: 10 };
    api.getCkdSummary.mockResolvedValueOnce({ data: summary });
    const ok = await mountDashboard({ tab: 'stacked-bar' });
    expect(ok.findComponent({ name: 'StackedBarChart' }).props('ckdSummary')).toEqual(summary);

    api.getCkdSummary.mockRejectedValueOnce(new Error('404'));
    api.getPhenotypicFeaturesAggregation.mockResolvedValueOnce({ data: [{ label: 'x' }] });
    const failed = await mountDashboard({ tab: 'stacked-bar' });
    const chartStub = failed.findComponent({ name: 'StackedBarChart' });
    expect(chartStub.props('ckdSummary')).toBeNull();
    expect(chartStub.props('chartData')).toEqual([{ label: 'x' }]);
    expect(failed.find('[data-testid="aggregations-page-error"]').exists()).toBe(false);
  });
});
