/**
 * Unit tests for the authentication store (authStore).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

import { clearTokens, getAccessToken, persistTokens } from '@/api/session';

vi.mock('@/api', () => ({
  apiClient: {
    post: vi.fn(),
    get: vi.fn(),
  },
}));

import { apiClient } from '@/api';
import { useAuthStore } from '@/stores/authStore';

globalThis.window = globalThis.window || {};
globalThis.window.logService = {
  info: vi.fn(),
  error: vi.fn(),
  warn: vi.fn(),
  debug: vi.fn(),
};

describe('Auth Store', () => {
  const originalDev = import.meta.env.DEV;
  const originalFlag = import.meta.env.VITE_ENABLE_DEV_AUTH;
  // `document.cookie` lives on Document.prototype, NOT the instance, so
  // Object.getOwnPropertyDescriptor(document, 'cookie') returns undefined
  // before any stub is installed. We capture *whether* an own descriptor
  // existed so afterEach can either restore it or delete the stub we
  // installed (which falls back to the prototype getter again).
  // See PR #289 Copilot review.
  let _hadOwnCookieDescriptor;
  let _originalOwnCookieDescriptor;

  function setCookie(value) {
    Object.defineProperty(document, 'cookie', {
      configurable: true,
      get: () => value,
    });
  }

  beforeEach(() => {
    _originalOwnCookieDescriptor = Object.getOwnPropertyDescriptor(document, 'cookie');
    _hadOwnCookieDescriptor = _originalOwnCookieDescriptor !== undefined;
    setActivePinia(createPinia());
    clearTokens();
    vi.clearAllMocks();
    apiClient.post.mockReset();
    apiClient.get.mockReset();
    import.meta.env.DEV = true;
    import.meta.env.VITE_ENABLE_DEV_AUTH = 'true';
  });

  afterEach(() => {
    if (_hadOwnCookieDescriptor) {
      Object.defineProperty(document, 'cookie', _originalOwnCookieDescriptor);
    } else {
      // No own descriptor existed before — delete our stub so the
      // prototype getter (Document.prototype.cookie) takes over again.
      delete document.cookie;
    }
    clearTokens();
    vi.restoreAllMocks();
    import.meta.env.DEV = originalDev;
    import.meta.env.VITE_ENABLE_DEV_AUTH = originalFlag;
  });

  describe('Initial State', () => {
    it('initializes with null user and no access token', () => {
      const authStore = useAuthStore();

      expect(authStore.user).toBeNull();
      expect(authStore.accessToken).toBeNull();
      expect('refreshToken' in authStore).toBe(false);
      expect(authStore.isLoading).toBe(false);
      expect(authStore.error).toBeNull();
      expect(getAccessToken()).toBeNull();
    });

    it('initializes from the in-memory access token when one already exists', () => {
      persistTokens({ accessToken: 'mock_access_token' });

      const authStore = useAuthStore();

      expect(authStore.accessToken).toBe('mock_access_token');
    });
  });

  describe('Computed Properties', () => {
    it('computes isAuthenticated correctly', () => {
      const authStore = useAuthStore();

      expect(authStore.isAuthenticated).toBe(false);

      authStore.accessToken = 'test_token';
      expect(authStore.isAuthenticated).toBe(false);

      authStore.accessToken = null;
      authStore.user = { username: 'test' };
      expect(authStore.isAuthenticated).toBe(false);

      authStore.accessToken = 'test_token';
      authStore.user = { username: 'test' };
      expect(authStore.isAuthenticated).toBe(true);
    });
  });

  describe('Login Action', () => {
    it('stores only the access token in memory and loads the current user', async () => {
      const authStore = useAuthStore();

      apiClient.post.mockResolvedValueOnce({
        data: {
          access_token: 'mock_access_token',
          token_type: 'bearer',
          expires_in: 1800,
        },
      });

      apiClient.get.mockResolvedValueOnce({
        data: {
          id: 1,
          username: 'testuser',
          email: 'test@example.com',
          role: 'viewer',
          permissions: ['phenopackets:read'],
        },
      });

      const success = await authStore.login({
        username: 'testuser',
        password: 'password123',
      });

      expect(success).toBe(true);
      expect(apiClient.post).toHaveBeenCalledWith(
        '/auth/login',
        {
          username: 'testuser',
          password: 'password123',
        },
        { withCredentials: true }
      );
      expect(authStore.accessToken).toBe('mock_access_token');
      expect(getAccessToken()).toBe('mock_access_token');
      expect(authStore.user.username).toBe('testuser');
      expect(window.logService.info).toHaveBeenCalledWith('User logged in successfully', {
        username: 'testuser',
      });
    });

    it('surfaces login failures without mutating the session', async () => {
      const authStore = useAuthStore();

      apiClient.post.mockRejectedValueOnce({
        response: { data: { detail: 'Invalid credentials' } },
      });

      await expect(
        authStore.login({ username: 'testuser', password: 'wrongpassword' })
      ).rejects.toThrow();

      expect(authStore.error).toBe('Invalid credentials');
      expect(getAccessToken()).toBeNull();
    });
  });

  describe('Logout Action', () => {
    it('calls backend logout once and clears the session state', async () => {
      const authStore = useAuthStore();

      authStore.accessToken = 'test_token';
      authStore.user = { username: 'test', id: 1 };
      persistTokens({ accessToken: 'test_token' });

      apiClient.post.mockResolvedValueOnce({
        data: { message: 'Logged out successfully' },
      });

      await authStore.logout();

      expect(apiClient.post).toHaveBeenCalledWith('/auth/logout', null, {
        withCredentials: true,
      });
      expect(authStore.accessToken).toBeNull();
      expect(authStore.user).toBeNull();
      expect(getAccessToken()).toBeNull();
    });

    it('still attempts backend logout when no access token is present', async () => {
      const authStore = useAuthStore();

      apiClient.post.mockResolvedValueOnce({ data: { message: 'ok' } });

      await authStore.logout();

      expect(apiClient.post).toHaveBeenCalledWith('/auth/logout', null, {
        withCredentials: true,
      });
      expect(authStore.user).toBeNull();
      expect(getAccessToken()).toBeNull();
    });

    it('still clears the session if the backend logout call fails', async () => {
      const authStore = useAuthStore();

      authStore.accessToken = 'test_token';
      authStore.user = { username: 'test' };
      persistTokens({ accessToken: 'test_token' });

      apiClient.post.mockRejectedValueOnce(new Error('API Error'));

      await authStore.logout();

      expect(authStore.accessToken).toBeNull();
      expect(authStore.user).toBeNull();
      expect(getAccessToken()).toBeNull();
      expect(window.logService.warn).toHaveBeenCalled();
    });
  });

  describe('Fetch Current User Action', () => {
    it('fetches the current user successfully', async () => {
      const authStore = useAuthStore();
      authStore.accessToken = 'test_token';

      apiClient.get.mockResolvedValueOnce({
        data: {
          id: 1,
          username: 'testuser',
          email: 'test@example.com',
          role: 'admin',
          permissions: ['users:read', 'users:write'],
        },
      });

      await authStore.fetchCurrentUser();

      expect(authStore.user.username).toBe('testuser');
      expect(apiClient.get).toHaveBeenCalledWith('/auth/me');
    });
  });

  describe('Refresh Access Token Action', () => {
    it('uses the cookie-backed refresh endpoint and rotates only the access token', async () => {
      const authStore = useAuthStore();

      apiClient.post.mockResolvedValueOnce({
        data: {
          access_token: 'new_access_token',
          token_type: 'bearer',
          expires_in: 1800,
        },
      });

      const result = await authStore.refreshAccessToken();

      expect(result).toBe('new_access_token');
      expect(apiClient.post).toHaveBeenCalledWith('/auth/refresh', null, {
        withCredentials: true,
      });
      expect(authStore.accessToken).toBe('new_access_token');
      expect(getAccessToken()).toBe('new_access_token');
    });

    it('clears the in-memory session when the server rejects the refresh', async () => {
      const authStore = useAuthStore();
      authStore.accessToken = 'old_token';
      authStore.user = { username: 'test' };
      persistTokens({ accessToken: 'old_token' });

      apiClient.post.mockRejectedValueOnce(
        Object.assign(new Error('Invalid refresh token'), { response: { status: 401 } })
      );

      await expect(authStore.refreshAccessToken()).rejects.toThrow('Invalid refresh token');

      expect(authStore.accessToken).toBeNull();
      expect(authStore.user).toBeNull();
      expect(getAccessToken()).toBeNull();
    });
  });

  describe('Initialize Action', () => {
    it('fetches the current user when an access token already exists in memory', async () => {
      persistTokens({ accessToken: 'existing_token' });

      apiClient.get.mockResolvedValueOnce({
        data: {
          id: 1,
          username: 'testuser',
          email: 'test@example.com',
          role: 'viewer',
        },
      });

      const authStore = useAuthStore();
      await authStore.initialize();

      expect(apiClient.post).not.toHaveBeenCalled();
      expect(apiClient.get).toHaveBeenCalledWith('/auth/me');
      expect(authStore.user.username).toBe('testuser');
    });

    it('attempts one refresh bootstrap before loading the current user', async () => {
      // Simulate a returning user who has the csrf_token cookie set.
      setCookie('csrf_token=bootstrap-csrf');

      const authStore = useAuthStore();

      apiClient.post.mockResolvedValueOnce({
        data: {
          access_token: 'bootstrapped_token',
          token_type: 'bearer',
          expires_in: 1800,
        },
      });
      apiClient.get.mockResolvedValueOnce({
        data: { id: 1, username: 'testuser', role: 'viewer' },
      });

      await authStore.initialize();

      expect(apiClient.post).toHaveBeenCalledWith('/auth/refresh', null, {
        withCredentials: true,
      });
      expect(apiClient.get).toHaveBeenCalledWith('/auth/me');
      expect(authStore.accessToken).toBe('bootstrapped_token');
      expect(authStore.user.username).toBe('testuser');
    });

    it('stays anonymous when refresh bootstrap fails', async () => {
      // Simulate a user with a stale/expired session (csrf_token cookie present).
      setCookie('csrf_token=stale-csrf');

      const authStore = useAuthStore();

      apiClient.post.mockRejectedValueOnce(new Error('Refresh failed'));

      await authStore.initialize();

      expect(apiClient.get).not.toHaveBeenCalled();
      expect(authStore.user).toBeNull();
      expect(authStore.accessToken).toBeNull();
      // M12: anonymous bootstrap failure is expected; logged at debug, not warn.
      expect(window.logService.debug).toHaveBeenCalledWith(
        'Anonymous session bootstrap skipped',
        expect.any(Object)
      );
    });
  });

  describe('authStore — log hygiene (M12)', () => {
    let logSpy;

    beforeEach(() => {
      setActivePinia(createPinia());
      logSpy = {
        debug: vi.fn(),
        info: vi.fn(),
        warn: vi.fn(),
        error: vi.fn(),
      };
      window.logService = logSpy;
      vi.clearAllMocks();
    });

    it('logs anonymous refresh rejection at debug, not error', async () => {
      apiClient.post.mockRejectedValueOnce(new Error('401 Unauthorized'));
      const store = useAuthStore();
      // user is null → anonymous.
      await expect(store.refreshAccessToken()).rejects.toThrow();
      expect(logSpy.error).not.toHaveBeenCalledWith('Token refresh failed', expect.anything());
      expect(logSpy.debug).toHaveBeenCalledWith(
        'Anonymous session refresh rejected (expected)',
        expect.objectContaining({ error: expect.any(String) })
      );
    });

    it('logs authenticated refresh rejection at error', async () => {
      apiClient.post.mockRejectedValueOnce(new Error('500 Server'));
      const store = useAuthStore();
      // Simulate an authenticated session by setting user before the refresh.
      store.user = { username: 'x', role: 'curator' };
      await expect(store.refreshAccessToken()).rejects.toThrow();
      expect(logSpy.error).toHaveBeenCalledWith(
        'Token refresh failed',
        expect.objectContaining({ error: expect.any(String) })
      );
    });

    it('initialize() logs anonymous bootstrap skip at debug', async () => {
      // Need csrf_token cookie so the probe runs and we can observe the debug log.
      setCookie('csrf_token=stale-csrf');

      apiClient.post.mockRejectedValueOnce(new Error('401 Unauthorized'));
      const store = useAuthStore();
      await store.initialize();

      // The "Failed to initialize user session" warn must not fire for anons.
      expect(logSpy.warn).not.toHaveBeenCalledWith(
        'Failed to initialize user session',
        expect.anything()
      );
      expect(logSpy.debug).toHaveBeenCalled();
    });
  });

  describe('initialize() bootstrap probe gate (#288)', () => {
    it('skips /auth/refresh when no csrf_token cookie is present', async () => {
      setCookie('');
      const authStore = useAuthStore();

      await authStore.initialize();

      expect(apiClient.post).not.toHaveBeenCalledWith(
        '/auth/refresh',
        expect.anything(),
        expect.anything()
      );
      expect(authStore.hasInitialized).toBe(true);
    });

    it('calls /auth/refresh when csrf_token cookie is present', async () => {
      setCookie('csrf_token=abc123');
      apiClient.post.mockResolvedValueOnce({ data: { access_token: 'new-token' } });
      apiClient.get.mockResolvedValueOnce({ data: { username: 'alice', role: 'curator' } });

      const authStore = useAuthStore();
      await authStore.initialize();

      expect(apiClient.post).toHaveBeenCalledWith(
        '/auth/refresh',
        null,
        expect.objectContaining({ withCredentials: true })
      );
      expect(authStore.accessToken).toBe('new-token');
    });
  });

  describe('Dev Quick Login', () => {
    it('stores only the access token from dev quick-login', async () => {
      const authStore = useAuthStore();

      apiClient.post.mockResolvedValueOnce({
        data: {
          access_token: 'dev_access_token',
          refresh_token: 'ignored-refresh-token',
          token_type: 'bearer',
          expires_in: 1800,
        },
      });
      apiClient.get.mockResolvedValueOnce({
        data: { id: 1, username: 'dev-admin', role: 'admin' },
      });

      await authStore.devLoginAs('dev-admin');

      expect(authStore.accessToken).toBe('dev_access_token');
      expect(getAccessToken()).toBe('dev_access_token');
      expect('refreshToken' in authStore).toBe(false);
    });
  });
});
