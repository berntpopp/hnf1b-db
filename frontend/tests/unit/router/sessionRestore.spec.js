import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createMemoryHistory, createRouter } from 'vue-router';
import { createPinia, setActivePinia } from 'pinia';

// Its module starts polling on import.
vi.mock('@/services/healthService', () => ({ healthService: {} }));

import App from '@/App.vue';
import { apiClient } from '@/api';
import { clearTokens } from '@/api/session';
import { resolveRouteAccess, routes } from '@/router';
import { useAuthStore } from '@/stores/authStore';

const from = { path: '/', fullPath: '/' };
const draft = { name: 'PagePhenopacket', path: '/phenopackets/D1', fullPath: '/phenopackets/D1' };
const publicRoute = { ...draft, meta: {} };

const setCookie = (value) =>
  Object.defineProperty(document, 'cookie', { configurable: true, get: () => value });

describe('session restore before the first page', () => {
  let requests;
  let respond;
  const originalAdapter = apiClient.defaults.adapter;

  beforeEach(() => {
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
    setActivePinia(createPinia());
    clearTokens();
    requests = [];
    apiClient.defaults.adapter = async (config) => {
      requests.push(config.url);
      return { data: respond(config), status: 200, headers: {}, config };
    };
  });
  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    delete document.cookie;
    vi.useRealTimers();
  });

  it('restores a returning curator before a public page loads', async () => {
    setCookie('csrf_token=c');
    respond = ({ url }) => (url === '/auth/me' ? { role: 'curator' } : { access_token: 'token' });
    const store = useAuthStore();
    await resolveRouteAccess(publicRoute, from, store);
    expect(store.isCurator).toBe(true);
  });

  it('lets an anonymous visitor through without a request', async () => {
    setCookie('');
    const store = useAuthStore();
    const initialize = vi.spyOn(store, 'initialize');
    await resolveRouteAccess(publicRoute, from, store);
    expect(initialize).not.toHaveBeenCalled();
    expect(requests).toEqual([]);
  });

  it('opens a public page although the backend does not answer', async () => {
    vi.useFakeTimers();
    setCookie('csrf_token=c');
    apiClient.defaults.adapter = () => new Promise(() => {});
    const done = vi.fn();
    resolveRouteAccess(publicRoute, from, useAuthStore()).then(done);
    await vi.advanceTimersByTimeAsync(3001);
    expect(done).toHaveBeenCalledWith(undefined);
  });

  it('never waits on the way to the login page', async () => {
    setCookie('csrf_token=c');
    apiClient.defaults.adapter = () => new Promise(() => {});
    const login = { name: 'Login', path: '/login', fullPath: '/login', meta: {} };
    await expect(resolveRouteAccess(login, from, useAuthStore())).resolves.toBeUndefined();
  });

  it('tries again on a protected page after an earlier attempt timed out', async () => {
    setCookie('csrf_token=c');
    const store = useAuthStore();
    apiClient.defaults.adapter = async () => {
      throw new Error('timeout');
    };
    await store.initialize();
    expect(store.hasInitialized).toBe(true);

    apiClient.defaults.adapter = async (config) => ({
      data: config.url === '/auth/me' ? { role: 'curator' } : { access_token: 'token' },
      status: 200,
      headers: {},
      config,
    });
    const review = { ...publicRoute, meta: { requiresAuth: true, requiresCurator: true } };
    await expect(resolveRouteAccess(review, from, store)).resolves.toBeUndefined();
  });
});

describe('view reuse', () => {
  const mounted = vi.fn();
  const testRoutes = routes
    .filter((route) => route.component)
    .map((route) => ({
      ...route,
      component: ['CreatePhenopacket', 'EditPhenopacket'].includes(route.name)
        ? { mounted: () => mounted('form'), template: '<div />' }
        : { mounted: () => mounted(route.name), template: '<div />' },
    }));

  it('starts a fresh form per record but keeps list views', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: testRoutes });
    await router.push('/phenopackets/OLD/edit');
    mount(App, {
      global: {
        plugins: [router, createPinia()],
        stubs: { AppBar: true, MobileDrawer: true, FooterBar: true, LogViewer: true },
      },
    });
    await flushPromises();
    for (const path of [
      '/phenopackets/create',
      '/phenopackets/create?cloneFrom=P1',
      '/phenopackets/P2/edit',
    ]) {
      mounted.mockClear();
      await router.push(path);
      await flushPromises();
      expect(mounted, path).toHaveBeenCalledTimes(1);
    }

    mounted.mockClear();
    await router.push('/phenopackets');
    await router.push('/phenopackets?page=2');
    await router.push('/phenopackets/P1');
    await router.push('/phenopackets/P2');
    await flushPromises();
    expect(mounted.mock.calls).toEqual([['Phenopackets'], ['PagePhenopacket']]);
  });
});
