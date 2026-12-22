import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createMemoryHistory, createRouter } from 'vue-router';

vi.mock('@/api', async (importOriginal) => ({
  ...(await importOriginal()),
  searchGlobal: vi.fn(),
}));

import { searchGlobal } from '@/api';
import { routes } from '@/router';
import { searchResultRoute } from '@/utils/searchResultRoute';
import SearchResults from '@/views/SearchResults.vue';

const answer = (label, extra = {}) => ({
  data: {
    results: [{ id: 'pp_1', label, type: 'Phenopacket' }],
    summary: { Phenopacket: 50, Variant: 10 },
    total: 60,
    ...extra,
  },
});

async function mountResults(url) {
  const router = createRouter({ history: createMemoryHistory(), routes });
  await router.push(url);
  const wrapper = mount(SearchResults, { global: { plugins: [router] } });
  await flushPromises();
  return { wrapper, router };
}

describe('SearchResults', () => {
  beforeEach(() => {
    searchGlobal.mockReset();
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
  });

  it('asks once, for page 1, when the query changes on a later page', async () => {
    searchGlobal.mockResolvedValue(answer('a'));
    const { wrapper, router } = await mountResults('/search?q=cyst');
    wrapper.vm.currentPage = 3;
    await flushPromises();
    searchGlobal.mockClear();

    await router.push('/search?q=renal');
    await flushPromises();
    expect(searchGlobal.mock.calls).toEqual([['renal', 1, 20, null]]);
  });

  it('pages a type tab by the count of that type', async () => {
    searchGlobal.mockResolvedValue(answer('a'));
    const { wrapper } = await mountResults('/search?q=cyst');
    expect(wrapper.vm.totalPages).toBe(3);
    wrapper.vm.activeTab = 'Variant';
    await flushPromises();
    expect(wrapper.vm.totalPages).toBe(1);
  });

  it('drops the answer to an older query', async () => {
    const answers = {};
    searchGlobal.mockImplementation((q) => new Promise((resolve) => (answers[q] = resolve)));
    const { wrapper, router } = await mountResults('/search?q=old');
    await router.push('/search?q=new');
    await flushPromises();
    answers.new(answer('new'));
    answers.old(answer('old'));
    await flushPromises();
    expect(wrapper.vm.results[0].label).toBe('new');
  });

  it('shows a failure with a retry instead of "no results"', async () => {
    searchGlobal.mockRejectedValueOnce(new Error('offline'));
    const { wrapper } = await mountResults('/search?q=cyst');
    expect(wrapper.text()).toContain('Could not load search results');
    expect(wrapper.text()).not.toContain('No results found');
    searchGlobal.mockResolvedValueOnce(answer('found'));
    await wrapper.findComponent({ name: 'LoadErrorAlert' }).vm.$emit('retry');
    await flushPromises();
    expect(wrapper.text()).toContain('found');
  });
});

describe('searchResultRoute', () => {
  const router = createRouter({ history: createMemoryHistory(), routes });
  it.each([
    [{ id: 'pp_phenopacket-1', type: 'Phenopacket' }, '/phenopackets/phenopacket-1'],
    [{ id: 'pub_PMID:123', type: 'Publication' }, '/publications/123'],
    [{ id: 'var_1', label: 'HNF1B:c.1A>G', type: 'Variant' }, '/variants?q=c.1A%3EG'],
    [{ id: 'var_2', label: 'NM_1.4:c.1A>G', type: 'Variant' }, '/variants?q=NM_1.4:c.1A%3EG'],
    [
      { id: 'domain_1', label: 'POU Homeodomain', type: 'Gene Feature', subtype: 'Domain' },
      '/variants?domain=POU+Homeodomain',
    ],
    [{ id: 'gene_1', label: 'HNF1B', type: 'Gene' }, '/'],
  ])('%o opens %s', (result, path) => {
    const resolved = router.resolve(searchResultRoute(result));
    expect(resolved.name).not.toBe('NotFound');
    expect(resolved.fullPath).toBe(path);
  });
});
