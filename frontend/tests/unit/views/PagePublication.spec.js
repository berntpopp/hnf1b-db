import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';

vi.mock('@/api', () => ({
  getPublicationMetadata: vi.fn(),
  getPhenopacketsByPublication: vi.fn(),
}));
vi.mock('@/composables/useSeoMeta', () => ({
  usePublicationSeo: vi.fn(),
  usePublicationStructuredData: vi.fn(),
  useBreadcrumbStructuredData: vi.fn(),
}));
vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal()),
  useRoute: () => ({ params: { publication_id: '123' } }),
}));

import { getPhenopacketsByPublication, getPublicationMetadata } from '@/api';
import PagePublication from '@/views/PagePublication.vue';

const individual = (id) => ({ phenopacket_id: id, phenopacket: { id, subject: { id } } });
const answer = (skip, limit, total = 130) => ({
  data: { data: [individual(`P${skip}`)], total, skip, limit },
});

async function mountPage() {
  const wrapper = mount(PagePublication, {
    global: {
      plugins: [createVuetify({ components })],
      mocks: { $route: { params: { publication_id: '123' }, path: '/' }, $router: { push() {} } },
      stubs: { PublicationSpecialty: true, RouterLink: true },
    },
  });
  await flushPromises();
  return wrapper;
}

describe('PagePublication', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    getPublicationMetadata.mockResolvedValue({ data: { title: 'A report', year: 2020 } });
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
  });

  it('pages with skip and limit and shows the total of the endpoint', async () => {
    getPhenopacketsByPublication.mockImplementation(async (_pmid, { skip, limit }) =>
      answer(skip, limit)
    );
    const wrapper = await mountPage();
    expect(getPhenopacketsByPublication).toHaveBeenLastCalledWith('123', { skip: 0, limit: 20 });
    expect(wrapper.text()).toContain('130 Individuals');
    expect(wrapper.vm.pagination.totalPages).toBe(7);

    wrapper.vm.goToPage(3);
    await flushPromises();
    expect(getPhenopacketsByPublication).toHaveBeenLastCalledWith('123', { skip: 40, limit: 20 });

    wrapper.vm.onPageSizeChange(50);
    await flushPromises();
    expect(getPhenopacketsByPublication).toHaveBeenLastCalledWith('123', { skip: 0, limit: 50 });
    expect(wrapper.vm.pagination.totalPages).toBe(3);
  });

  it('offers no sorting, which the endpoint does not have', async () => {
    getPhenopacketsByPublication.mockResolvedValue(answer(0, 20));
    const wrapper = await mountPage();
    expect(wrapper.vm.headers.some((header) => header.sortable)).toBe(false);
  });

  it('reads the 404 of an uncited publication as an empty list', async () => {
    getPhenopacketsByPublication.mockRejectedValue({ response: { status: 404 } });
    const wrapper = await mountPage();
    expect(wrapper.text()).toContain('0 Individuals');
    expect(wrapper.text()).not.toContain('Could not load');
  });

  it('shows a failure instead of a wrong count and recovers on retry', async () => {
    getPhenopacketsByPublication.mockRejectedValueOnce(new Error('offline'));
    const wrapper = await mountPage();
    expect(wrapper.text()).toContain('Could not load individuals');
    expect(wrapper.text()).not.toContain('0 Individuals');

    getPhenopacketsByPublication.mockResolvedValueOnce(answer(0, 20));
    await wrapper.findComponent({ name: 'LoadErrorAlert' }).vm.$emit('retry');
    await flushPromises();
    expect(wrapper.text()).toContain('130 Individuals');
  });

  it('keeps the page requested last', async () => {
    getPhenopacketsByPublication.mockResolvedValueOnce(answer(0, 20));
    const wrapper = await mountPage();
    const answers = {};
    getPhenopacketsByPublication.mockImplementation(
      (_pmid, { skip }) => new Promise((resolve) => (answers[skip] = resolve))
    );
    wrapper.vm.goToPage(2);
    wrapper.vm.goToPage(3);
    answers[40](answer(40, 20));
    answers[20](answer(20, 20));
    await flushPromises();
    expect(wrapper.vm.phenopackets[0].id).toBe('P40');
  });
});
