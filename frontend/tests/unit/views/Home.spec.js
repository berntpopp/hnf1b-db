import { describe, it, expect, beforeEach, vi } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import * as components from 'vuetify/components';

vi.mock('@/api', () => ({ getVariants: vi.fn() }));
vi.mock('@/api/index.js', () => ({ getVariants: vi.fn(), getSummaryStats: vi.fn() }));
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('@/composables/useSeoMeta', () => ({ usePageSeo: vi.fn() }));

// The view loads the plots lazily; stand-ins keep the test about loading states.
vi.mock('@/components/gene/HNF1BProteinVisualization.vue', () => ({
  __esModule: true,
  default: { template: '<div class="protein-plot" />' },
}));
vi.mock('@/components/gene/HNF1BGeneVisualization.vue', () => ({
  __esModule: true,
  default: { template: '<i />' },
}));
vi.mock('@/components/gene/ProteinStructure3D.vue', () => ({
  __esModule: true,
  default: { template: '<i />' },
}));

import * as api from '@/api/index.js';
import Home from '@/views/Home.vue';

const mountHome = async () => {
  const wrapper = mount(Home, {
    global: {
      components,
      plugins: [createPinia()],
      stubs: {
        SearchCard: true,
        RouterLink: true,
      },
    },
  });
  await flushPromises();
  return wrapper;
};

describe('Home variant plots', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
    api.getVariants.mockReset();
    api.getSummaryStats.mockReset().mockRejectedValue(new Error('down'));
  });

  it('says that loading failed, and recovers on retry', async () => {
    api.getVariants.mockRejectedValue(new Error('500'));
    const wrapper = await mountHome();
    const alert = () => wrapper.find('[data-testid="home-variants-error"]');
    expect(alert().text()).toContain('could not be loaded');
    expect(wrapper.find('[aria-label="Loading protein visualization"]').exists()).toBe(false);

    api.getVariants.mockResolvedValue({ data: [{ variant_id: 'v1', hg38: null }] });
    await alert().find('button').trigger('click');
    await flushPromises();
    expect(alert().exists()).toBe(false);
    expect(wrapper.find('.protein-plot').exists()).toBe(true);
  });

  it('warns that the plots are incomplete when only some variants arrived', async () => {
    api.getVariants
      .mockResolvedValueOnce({ data: [{ variant_id: 'v1' }] })
      .mockRejectedValue(new Error('500'));
    const wrapper = await mountHome();
    expect(wrapper.find('[data-testid="home-variants-error"]').text()).toContain('incomplete');
    expect(wrapper.find('.protein-plot').exists()).toBe(true);
  });

  it('says so when there are no CNVs instead of loading forever', async () => {
    api.getVariants.mockResolvedValue({ data: [{ variant_id: 'v1' }] });
    const wrapper = await mountHome();
    wrapper.vm.activeTab = 'region';
    await flushPromises();
    expect(wrapper.find('[data-testid="home-no-cnvs"]').exists()).toBe(true);
    expect(wrapper.find('[aria-label="Loading 17q12 region visualization"]').exists()).toBe(false);
  });

  it('shows no number rather than 0 when the statistics fail', async () => {
    api.getVariants.mockResolvedValue({ data: [] });
    const wrapper = await mountHome();
    expect(wrapper.vm.displayStats.individuals).toBe('–');
  });
});
