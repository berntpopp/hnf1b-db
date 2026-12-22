import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

vi.mock('@/api', () => ({ apiClient: { post: vi.fn(), get: vi.fn() } }));

import { apiClient } from '@/api';
import { clearTokens } from '@/api/session';
import { useAuthStore } from '@/stores/authStore';

const httpError = (status, data) =>
  Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });
const race = () => httpError(401, { detail: { code: 'refresh_race', message: 'retry' } });
const token = (access_token) => ({ data: { access_token } });

/** One lock at a time, like the browser's Web Locks shared by all tabs. */
function fakeLocks() {
  let tail = Promise.resolve();
  return {
    request: vi.fn((_name, { signal }, task) => {
      const run = tail.then(() => {
        if (signal.aborted) throw signal.reason;
        return task();
      });
      tail = run.catch(() => {});
      const aborted = new Promise((_resolve, reject) =>
        signal.addEventListener('abort', () => reject(signal.reason))
      );
      return Promise.race([run, aborted]);
    }),
  };
}

function signedInStore() {
  setActivePinia(createPinia());
  const store = useAuthStore();
  store.accessToken = 'old';
  store.user = { username: 'c', role: 'curator' };
  return store;
}

describe('authStore session refresh', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    apiClient.post.mockReset();
    clearTokens();
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
    vi.stubGlobal('navigator', { locks: fakeLocks() });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('never refreshes in two tabs at once', async () => {
    let running = 0;
    let most = 0;
    apiClient.post.mockImplementation(async () => {
      most = Math.max(most, ++running);
      await new Promise((resolve) => setTimeout(resolve, 100));
      running -= 1;
      return token('new');
    });
    // Two stores stand for two tabs: they share only the browser's lock manager.
    const tabs = [signedInStore(), signedInStore()].map((store) => store.refreshAccessToken());
    await vi.advanceTimersByTimeAsync(500);
    await expect(Promise.all(tabs)).resolves.toEqual(['new', 'new']);
    expect(most).toBe(1);
  });

  it('sends one request for concurrent callers in the same tab', async () => {
    apiClient.post.mockResolvedValue(token('new'));
    const store = signedInStore();
    await Promise.all([store.refreshAccessToken(), store.refreshAccessToken()]);
    expect(apiClient.post).toHaveBeenCalledTimes(1);
  });

  it('retries once after losing a refresh race', async () => {
    apiClient.post.mockRejectedValueOnce(race()).mockResolvedValueOnce(token('new'));
    const store = signedInStore();
    const refresh = store.refreshAccessToken();
    await vi.advanceTimersByTimeAsync(1000);
    await expect(refresh).resolves.toBe('new');
    expect(apiClient.post).toHaveBeenCalledTimes(2);
    expect(store.isAuthenticated).toBe(true);
  });

  it.each([
    ['keeps the user after a timeout', () => new Error('timeout of 10000ms exceeded'), true],
    ['keeps the user after a 503', () => httpError(503), true],
    ['keeps the user after losing the race twice', race, true],
    ['signs out after a 401', () => httpError(401, { detail: 'revoked' }), false],
    ['signs out after a 403', () => httpError(403, { detail: 'CSRF' }), false],
  ])('%s', async (_name, makeError, staysSignedIn) => {
    apiClient.post.mockImplementation(async () => {
      throw makeError();
    });
    const store = signedInStore();
    const refresh = expect(store.refreshAccessToken()).rejects.toThrow();
    await vi.advanceTimersByTimeAsync(1000);
    await refresh;
    expect(store.isAuthenticated).toBe(staysSignedIn);
  });

  it('refreshes without the lock when another tab holds it too long', async () => {
    navigator.locks.request(
      'other',
      { signal: new AbortController().signal },
      () => new Promise(() => {})
    );
    apiClient.post.mockResolvedValue(token('new'));
    const refresh = signedInStore().refreshAccessToken();
    await vi.advanceTimersByTimeAsync(11000);
    expect(apiClient.post).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2000);
    await expect(refresh).resolves.toBe('new');
  });

  it('works in a browser without Web Locks', async () => {
    vi.stubGlobal('navigator', {});
    apiClient.post.mockResolvedValue(token('new'));
    await expect(signedInStore().refreshAccessToken()).resolves.toBe('new');
  });
});
