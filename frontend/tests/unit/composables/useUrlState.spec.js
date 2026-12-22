/** URL state on a real router: which URLs count as the same page, and odd queries. */
import { describe, expect, it } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createMemoryHistory, createRouter } from 'vue-router';
import { useUrlState } from '@/composables/useUrlState';

async function openPage(url) {
  let state;
  const Page = {
    setup() {
      state = useUrlState({ q: { default: '' }, page: { default: 1, type: 'number' } });
      return () => null;
    },
  };
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/variants', component: Page },
      { path: '/other', component: { render: () => null } },
    ],
  });
  await router.push(url);
  mount({ template: '<router-view />' }, { global: { plugins: [router] } });
  await flushPromises();
  return { router, state };
}

describe('useUrlState', () => {
  it('treats a trailing slash as the same page', async () => {
    const { router, state } = await openPage('/variants/?q=del&page=2');

    await router.push('/variants');
    await flushPromises();
    expect(state.q.value).toBe('');
    expect(state.page.value).toBe(1);

    state.page.value = 3;
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({ page: '3' });
  });

  it('ignores the query of another page', async () => {
    const { router, state } = await openPage('/variants?q=del');

    await router.push('/other?q=x');
    await flushPromises();
    expect(state.q.value).toBe('del');
  });

  it('uses the first value of a repeated parameter', async () => {
    const { state } = await openPage('/variants?q=x&q=y&page=2&page=5');

    expect(state.q.value).toBe('x');
    expect(state.page.value).toBe(2);
  });
});
