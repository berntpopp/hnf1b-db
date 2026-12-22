import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createMemoryHistory, createRouter } from 'vue-router';
import { createPinia, setActivePinia } from 'pinia';

vi.mock('@/api', async (importOriginal) => ({
  ...(await importOriginal()),
  getPhenopackets: vi.fn(),
  searchPhenopackets: vi.fn(),
  getVariants: vi.fn(),
  getPublications: vi.fn(),
}));

import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import * as API from '@/api';
import { routes } from '@/router';
import { useAuthStore } from '@/stores/authStore';
import Phenopackets from '@/views/Phenopackets.vue';
import Publications from '@/views/Publications.vue';
import Variants from '@/views/Variants.vue';

const AppDataTable = {
  name: 'AppDataTable',
  props: ['items', 'itemsLength', 'itemsPerPage', 'sortBy', 'loading'],
  emits: ['update:sort-by'],
  template: '<div><slot name="toolbar" /><slot name="no-data" /><slot name="bottom" /></div>',
};
const AppPagination = {
  name: 'AppPagination',
  props: ['currentPage', 'totalPages', 'totalRecords', 'pageSize', 'currentCount'],
  emits: ['go-to-page', 'update:pageSize'],
  template: '<nav />',
};
const AppTableToolbar = {
  name: 'AppTableToolbar',
  props: ['searchQuery', 'resultCount', 'showResultCount'],
  emits: ['update:searchQuery', 'search', 'clear-search'],
  template: '<div />',
};

const pageMeta = (page, totalPages = 5) => ({
  page: { currentPage: page, pageSize: 10, totalPages, totalRecords: totalPages * 10 },
});
const listResponse = (page, id = `page-${page}`) => ({
  data: {
    data: [{ phenopacket_id: id, state: 'published', phenopacket: { subject: { id } } }],
    meta: pageMeta(page),
  },
});

async function mountView(view, url, stubTable = true) {
  const pinia = createPinia();
  setActivePinia(pinia);
  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push(url);
  const wrapper = mount(view, {
    global: {
      plugins: [router, pinia, createVuetify({ components, directives })],
      stubs: {
        ...(stubTable && { AppDataTable }),
        AppPagination,
        AppTableToolbar,
        SavedFiltersMenu: true,
      },
    },
  });
  await flushPromises();
  return {
    wrapper,
    router,
    table: wrapper.findComponent(AppDataTable),
    pager: wrapper.findComponent(AppPagination),
    toolbar: wrapper.findComponent(AppTableToolbar),
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
});

describe('Phenopackets table', () => {
  it('sends page, size, sort and filters with a search and shows the real total', async () => {
    API.searchPhenopackets.mockResolvedValue({
      data: {
        data: [{ id: 'P1', attributes: { subject: { id: 'S1', sex: 'MALE' } } }],
        meta: pageMeta(2, 3),
      },
    });
    const { table, pager } = await mountView(
      Phenopackets,
      '/phenopackets?q=renal&sex=MALE&has_variants=false&page=2&sort=-features_count'
    );

    expect(API.searchPhenopackets).toHaveBeenCalledTimes(1);
    expect(API.searchPhenopackets).toHaveBeenCalledWith({
      q: 'renal',
      'page[number]': 2,
      'page[size]': 10,
      sort: '-features_count',
      sex: 'MALE',
      has_variants: 'false',
    });
    expect(pager.props()).toMatchObject({ currentPage: 2, totalPages: 3, totalRecords: 30 });
    expect(table.props('items')[0]).toMatchObject({ phenopacket_id: 'P1', subject_id: 'S1' });
  });

  it('shows the sort from the URL in the header', async () => {
    API.getPhenopackets.mockResolvedValue(listResponse(1));
    const { table } = await mountView(Phenopackets, '/phenopackets?sort=-subject_sex');
    expect(table.props('sortBy')).toEqual([{ key: 'sex', order: 'desc' }]);
  });

  it('sorts through the real table header', async () => {
    API.getPhenopackets.mockResolvedValue(listResponse(1));
    const { wrapper, router } = await mountView(
      Phenopackets,
      '/phenopackets?sort=subject_id',
      false
    );
    const header = () => wrapper.findAll('th').find((th) => th.text().includes('Subject ID'));
    expect(header().attributes('aria-sort')).toBe('ascending');
    await header().trigger('click');
    await flushPromises();
    await vi.waitFor(() => expect(router.currentRoute.value.query.sort).toBe('-subject_id'));
    expect(header().attributes('aria-sort')).toBe('descending');
  });

  it('ignores a sort the API does not know', async () => {
    API.getPhenopackets.mockResolvedValue(listResponse(1));
    await mountView(Phenopackets, '/phenopackets?sort=search_rank');
    expect(API.getPhenopackets.mock.calls[0][0]).not.toHaveProperty('sort');
  });

  it('sends one request for page 1 when a filter changes on page 2', async () => {
    API.getPhenopackets.mockResolvedValue(listResponse(2));
    const { wrapper, router } = await mountView(Phenopackets, '/phenopackets?page=2');
    API.getPhenopackets.mockClear();

    wrapper.vm.sexFilter = 'FEMALE';
    await flushPromises();

    expect(API.getPhenopackets).toHaveBeenCalledTimes(1);
    expect(API.getPhenopackets.mock.calls[0][0]).toMatchObject({
      'page[number]': 1,
      'filter[sex]': 'FEMALE',
    });
    await vi.waitFor(() => expect(router.currentRoute.value.query).toEqual({ sex: 'FEMALE' }));
  });

  it('keeps the newest page when responses arrive out of order', async () => {
    API.getPhenopackets.mockResolvedValue(listResponse(1));
    const { table, pager } = await mountView(Phenopackets, '/phenopackets');
    const answers = {};
    API.getPhenopackets.mockImplementation(
      (params) => new Promise((resolve) => (answers[params['page[number]']] = resolve))
    );
    pager.vm.$emit('go-to-page', 2);
    await flushPromises();
    pager.vm.$emit('go-to-page', 3);
    await flushPromises();

    answers[3](listResponse(3));
    await flushPromises();
    answers[2](listResponse(2));
    await flushPromises();

    expect(table.props('items')[0].phenopacket_id).toBe('page-3');
    expect(pager.props('currentPage')).toBe(3);
    expect(table.props('loading')).toBe(false);
  });

  it('keeps rows after a failed page load and retries on request', async () => {
    API.getPhenopackets.mockResolvedValueOnce(listResponse(1));
    const { wrapper, table, pager } = await mountView(Phenopackets, '/phenopackets');
    API.getPhenopackets.mockRejectedValueOnce(new Error('offline'));
    pager.vm.$emit('go-to-page', 2);
    await flushPromises();

    expect(table.props('items')).toHaveLength(1);
    expect(wrapper.text()).toContain('Could not load phenopackets');
    expect(wrapper.text()).toContain('from the last successful load');

    API.getPhenopackets.mockResolvedValueOnce(listResponse(2));
    await wrapper.findComponent({ name: 'LoadErrorAlert' }).vm.$emit('retry');
    await flushPromises();
    expect(table.props('items')[0].phenopacket_id).toBe('page-2');
    expect(wrapper.text()).not.toContain('Could not load');
  });

  it('does not claim there are no records when the first load fails', async () => {
    API.getPhenopackets.mockRejectedValue(new Error('offline'));
    const { wrapper } = await mountView(Phenopackets, '/phenopackets');
    expect(wrapper.text()).not.toContain('No phenopackets found');
    expect(wrapper.text()).toContain('Phenopackets could not be loaded');
  });

  it('moves to the last page when the requested one lies past the end', async () => {
    API.getPhenopackets.mockImplementation(async (params) =>
      params['page[number]'] > 2
        ? { data: { data: [], meta: pageMeta(9, 2) } }
        : { data: { ...listResponse(2).data, meta: pageMeta(2, 2) } }
    );
    const { table, router } = await mountView(Phenopackets, '/phenopackets?page=9');
    await vi.waitFor(() => expect(router.currentRoute.value.query.page).toBe('2'));
    expect(table.props('items')).toHaveLength(1);
  });

  it('commits typed text only when the toolbar searches', async () => {
    API.getPhenopackets.mockResolvedValue(listResponse(1));
    API.searchPhenopackets.mockResolvedValue({ data: { data: [], meta: pageMeta(1, 0) } });
    const { toolbar, router } = await mountView(Phenopackets, '/phenopackets');
    API.getPhenopackets.mockClear();

    toolbar.vm.$emit('update:searchQuery', 'ren');
    toolbar.vm.$emit('update:searchQuery', 'renal');
    await flushPromises();
    expect(API.getPhenopackets).not.toHaveBeenCalled();
    expect(API.searchPhenopackets).not.toHaveBeenCalled();

    toolbar.vm.$emit('search', 'renal');
    await flushPromises();
    expect(API.searchPhenopackets).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(router.currentRoute.value.query.q).toBe('renal'));
  });

  it('reloads when a curator signs in, because drafts become visible', async () => {
    API.getPhenopackets.mockResolvedValue(listResponse(1));
    await mountView(Phenopackets, '/phenopackets');
    useAuthStore().user = { role: 'curator' };
    await flushPromises();
    expect(API.getPhenopackets).toHaveBeenCalledTimes(2);
  });

  it('sends no request while leaving the page', async () => {
    API.getPhenopackets.mockResolvedValue(listResponse(3));
    const { router } = await mountView(Phenopackets, '/phenopackets?page=3');
    await router.push('/about');
    await flushPromises();
    expect(API.getPhenopackets).toHaveBeenCalledTimes(1);
  });
});

describe('Variants table', () => {
  const variants = (label) => ({
    data: [{ simple_id: label, variant_id: label }],
    meta: { currentPage: 1, pageSize: 10, totalPages: 1, totalRecords: 1 },
  });

  it('loads once on mount and keeps the last filter chosen', async () => {
    API.getVariants.mockResolvedValue(variants('all'));
    const { wrapper, table } = await mountView(Variants, '/variants');
    expect(API.getVariants).toHaveBeenCalledTimes(1);

    const answers = {};
    API.getVariants.mockImplementation(
      (params) => new Promise((resolve) => (answers[params.classification] = resolve))
    );
    wrapper.vm.classificationFilter = 'PATHOGENIC';
    await flushPromises();
    wrapper.vm.classificationFilter = 'BENIGN';
    await flushPromises();
    answers.BENIGN(variants('benign'));
    answers.PATHOGENIC(variants('pathogenic'));
    await flushPromises();
    expect(table.props('items')[0].simple_id).toBe('benign');
  });

  it('writes a header click to the URL and goes back to page 1', async () => {
    API.getVariants.mockResolvedValue({
      ...variants('v'),
      meta: { currentPage: 2, pageSize: 10, totalPages: 4, totalRecords: 40 },
    });
    const { table, router } = await mountView(Variants, '/variants?page=2');
    API.getVariants.mockClear();
    table.vm.$emit('update:sort-by', [{ key: 'individualCount', order: 'desc' }]);
    await flushPromises();
    await vi.waitFor(() =>
      expect(router.currentRoute.value.query).toEqual({ sort: '-individualCount' })
    );
    expect(API.getVariants).toHaveBeenCalledTimes(1);
    expect(API.getVariants.mock.calls[0][0]).toMatchObject({ page: 1, sort: '-individualCount' });
  });
});

describe('Publications table', () => {
  it('searches on the server and reports failures', async () => {
    API.getPublications.mockResolvedValueOnce({
      data: { data: [{ pmid: 'PMID:1', title: 'T' }], meta: pageMeta(1) },
    });
    const { wrapper, toolbar, table } = await mountView(Publications, '/publications');
    expect(API.getPublications).toHaveBeenCalledTimes(1);
    API.getPublications.mockRejectedValueOnce(new Error('offline'));
    toolbar.vm.$emit('search', 'kidney');
    await flushPromises();
    expect(API.getPublications.mock.calls[1][0]).toMatchObject({ q: 'kidney', 'page[number]': 1 });
    expect(table.props('items')).toHaveLength(1);
    expect(wrapper.text()).toContain('Could not load publications');
  });
});
