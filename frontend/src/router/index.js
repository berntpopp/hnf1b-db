import { createRouter, createWebHistory } from 'vue-router';
import { navigating } from './navigating';
import Home from '../views/Home.vue';
import { updatePageTitle } from '@/composables/usePageTitle';
import { useAuthStore } from '@/stores/authStore';
import { getCsrfToken } from '@/api/session';

// How long a public page waits for a returning user's session at most.
const SESSION_RESTORE_WAIT_MS = 3000;

export function buildLoginLocation(fullPath) {
  if (!fullPath || fullPath === '/login') {
    return { name: 'Login' };
  }

  return {
    name: 'Login',
    query: { redirect: fullPath },
  };
}

// Create and edit share one component, which Vue would reuse with the previous
// record still in the form. App.vue remounts a view when its `meta.viewKey` changes.
const formViewKey = (route) => `${route.path}?${route.query.cloneFrom ?? ''}`;

export const routes = [
  {
    path: '/',
    name: 'Home',
    // Static: the landing page renders without waiting on a second request.
    component: Home,
    meta: { title: 'Home' },
  },
  {
    path: '/phenopackets',
    name: 'Phenopackets',
    component: () => import(/* webpackChunkName: "phenopackets" */ '../views/Phenopackets.vue'),
    meta: { title: 'Phenopackets' },
  },
  {
    path: '/phenopackets/create',
    name: 'CreatePhenopacket',
    component: () =>
      import(
        /* webpackChunkName: "phenopacket-create-edit" */ '../views/PhenopacketCreateEdit.vue'
      ),
    meta: {
      title: 'Create Phenopacket',
      requiresAuth: true,
      requiresCurator: true,
      viewKey: formViewKey,
    },
  },
  {
    path: '/phenopackets/:phenopacket_id/edit',
    name: 'EditPhenopacket',
    component: () =>
      import(
        /* webpackChunkName: "phenopacket-create-edit" */ '../views/PhenopacketCreateEdit.vue'
      ),
    meta: {
      title: 'Edit Phenopacket',
      requiresAuth: true,
      requiresCurator: true,
      viewKey: formViewKey,
    },
  },
  // /new is a common curator guess — alias to the real create route.
  { path: '/phenopackets/new', redirect: '/phenopackets/create' },
  {
    path: '/phenopackets/:phenopacket_id',
    name: 'PagePhenopacket',
    component: () =>
      import(/* webpackChunkName: "page-phenopacket" */ '../views/PagePhenopacket.vue'),
    meta: { title: 'Phenopacket Details' },
  },
  // Redirects for backward compatibility (permanent)
  {
    path: '/individuals',
    redirect: '/phenopackets',
  },
  {
    path: '/individuals/:individual_id',
    redirect: (to) => `/phenopackets/${to.params.individual_id}`,
  },
  {
    path: '/publications',
    name: 'Publications',
    component: () => import(/* webpackChunkName: "publications" */ '../views/Publications.vue'),
    meta: { title: 'Publications' },
  },
  {
    path: '/publications/:publication_id',
    name: 'PagePublication',
    component: () =>
      import(/* webpackChunkName: "page-publication" */ '../views/PagePublication.vue'),
    meta: { title: 'Publication Details', viewKey: (route) => route.path },
  },
  {
    path: '/variants',
    name: 'Variants',
    component: () => import(/* webpackChunkName: "variants" */ '../views/Variants.vue'),
    meta: { title: 'Variants' },
  },
  {
    path: '/variants/:variant_id',
    name: 'PageVariant',
    component: () => import(/* webpackChunkName: "page-variant" */ '../views/PageVariant.vue'),
    meta: { title: 'Variant Details' },
  },
  {
    path: '/aggregations',
    name: 'Aggregations',
    component: () =>
      import(/* webpackChunkName: "aggregations" */ '../views/AggregationsDashboard.vue'),
    meta: { title: 'Statistics & Aggregations' },
  },
  {
    path: '/search',
    name: 'SearchResults',
    component: () => import(/* webpackChunkName: "search-results" */ '../views/SearchResults.vue'),
    meta: { title: 'Search Results' },
  },
  {
    path: '/review',
    name: 'ReviewQueue',
    component: () => import(/* webpackChunkName: "review-queue" */ '../views/ReviewQueue.vue'),
    meta: { title: 'Review Queue', requiresAuth: true, requiresCurator: true },
  },
  {
    path: '/review/:phenopacket_id',
    name: 'PhenopacketReview',
    component: () =>
      import(/* webpackChunkName: "phenopacket-review" */ '../views/PhenopacketReview.vue'),
    meta: { title: 'Phenopacket Review', requiresAuth: true, requiresCurator: true },
  },
  {
    path: '/about',
    name: 'About',
    component: () => import(/* webpackChunkName: "about" */ '../views/About.vue'),
    meta: { title: 'About' },
  },
  {
    path: '/faq',
    name: 'FAQ',
    component: () => import(/* webpackChunkName: "faq" */ '../views/FAQ.vue'),
    meta: { title: 'FAQ' },
  },
  {
    path: '/mcp',
    name: 'McpAccess',
    component: () => import(/* webpackChunkName: "mcp-access" */ '../views/McpAccess.vue'),
    meta: { title: 'Connect an AI Agent' },
  },
  {
    path: '/login',
    name: 'Login',
    component: () => import(/* webpackChunkName: "login" */ '../views/Login.vue'),
    meta: { title: 'Login' },
  },
  {
    path: '/forgot-password',
    name: 'ForgotPassword',
    component: () => import('@/views/ForgotPassword.vue'),
    meta: { title: 'Forgot Password' },
  },
  {
    path: '/reset-password/:token',
    name: 'ResetPassword',
    component: () => import('@/views/ResetPassword.vue'),
    meta: { title: 'Reset Password' },
  },
  {
    path: '/accept-invite/:token',
    name: 'AcceptInvite',
    component: () => import('@/views/AcceptInvite.vue'),
    meta: { title: 'Accept Invite' },
  },
  {
    path: '/verify-email/:token',
    name: 'VerifyEmail',
    component: () => import('@/views/VerifyEmail.vue'),
    meta: { title: 'Verify Email' },
  },
  {
    path: '/user',
    name: 'User',
    component: () => import(/* webpackChunkName: "user" */ '../views/User.vue'),
    meta: { title: 'User Profile', requiresAuth: true },
  },
  {
    path: '/admin',
    name: 'AdminDashboard',
    component: () =>
      import(/* webpackChunkName: "admin-dashboard" */ '../views/AdminDashboard.vue'),
    meta: { title: 'Admin Dashboard', requiresAuth: true, requiresAdmin: true },
  },
  {
    path: '/admin/users',
    name: 'admin-users',
    component: () => import(/* webpackChunkName: "admin-users" */ '../views/AdminUsers.vue'),
    meta: { title: 'User Management', requiresAuth: true, requiresAdmin: true },
  },
  // Catch-all 404 route - must be last
  {
    path: '/:pathMatch(.*)*',
    name: 'NotFound',
    component: () => import(/* webpackChunkName: "not-found" */ '../views/NotFound.vue'),
    meta: { title: 'Page Not Found' },
  },
];

const router = createRouter({
  history: createWebHistory(),
  routes,
});

const canCurate = (authStore) => {
  const userRole = authStore.user?.role;
  return userRole === 'curator' || userRole === 'admin';
};

// The CSRF cookie is set and cleared together with the session cookie, so
// without it there is no session to restore and no reason to wait.
const canRestoreSession = (authStore) => !authStore.accessToken && !!getCsrfToken();

async function waitForSession(authStore) {
  let timer;
  await Promise.race([
    authStore.initialize().catch(() => {}),
    new Promise((resolve) => {
      timer = setTimeout(resolve, SESSION_RESTORE_WAIT_MS);
    }),
  ]);
  clearTimeout(timer);
}

export async function resolveRouteAccess(to, from, authStore) {
  if (to.meta.requiresAuth) {
    // Retried when an earlier attempt failed for a reason other than the
    // session itself: the cookie is then still there.
    if (!authStore.accessToken && (!authStore.hasInitialized || canRestoreSession(authStore))) {
      await authStore.initialize();
    }

    // Check if user has a valid access token
    if (!authStore.accessToken) {
      // No token, redirect to login with return URL
      window.logService.info('Route requires authentication, redirecting to login', {
        from: from.path,
        to: to.path,
      });
      return buildLoginLocation(to.fullPath);
    }

    // If we have a token but no user data, fetch it
    if (!authStore.user) {
      try {
        await authStore.fetchCurrentUser();
      } catch (err) {
        // Token is invalid, redirect to login
        window.logService.warn('Failed to fetch user data, redirecting to login', {
          error: err.message,
        });
        return buildLoginLocation(to.fullPath);
      }
    }

    // Check if route requires admin role
    if (to.meta.requiresAdmin && authStore.user?.role !== 'admin') {
      window.logService.warn('Route requires admin role, access denied', {
        from: from.path,
        to: to.path,
        userRole: authStore.user?.role,
      });
      return { name: 'Home' };
    }
    if (to.meta.requiresCurator && !canCurate(authStore)) {
      window.logService.warn('Route requires curator role, access denied', {
        from: from.path,
        to: to.path,
        userRole: authStore.user?.role,
      });
      return { name: 'NotFound' };
    }
    // Has token and proper role, allow navigation
  } else if (to.name === 'Login' && authStore.accessToken) {
    // User already has token, redirect to home
    window.logService.info('User already authenticated, redirecting to home');
    return { name: 'Home' };
  } else if (to.name !== 'Login' && !authStore.hasInitialized && canRestoreSession(authStore)) {
    // Public pages show drafts and controls to curators, so their first request
    // must carry the session. Login never waits: a rejected session pushes here
    // from inside `initialize()`, which would then wait for itself.
    await waitForSession(authStore);
  }

  // All good, proceed with navigation (returning undefined/true is equivalent)
}

// Global navigation guard: Check authentication before each route
// Uses the modern return-value signature (Vue Router 4.1+) instead of next()
// callbacks to eliminate the deprecation warning (Copilot review #254 comment #10).
router.beforeEach(async (to, from) => {
  navigating.value = true;
  return resolveRouteAccess(to, from, useAuthStore());
});
router.onError(() => {
  navigating.value = false;
});

// Global navigation guard to update page title dynamically
// Uses afterEach to avoid blocking navigation and ensure the route has changed
router.afterEach((to) => {
  navigating.value = false;
  // Get the title from route meta, or use empty string for default
  const pageTitle = to.meta?.title || '';
  updatePageTitle(pageTitle);
});

// Download the main pages' chunks once the first page is idle, so the first
// click on a nav link does not wait on the network. Skipped on Save-Data.
const PREFETCH_ROUTES = [
  'Phenopackets',
  'Variants',
  'Publications',
  'Aggregations',
  'PagePhenopacket',
  'PageVariant',
  'PagePublication',
];
router.isReady().then(() => {
  if (navigator.connection?.saveData) return;
  const whenIdle = window.requestIdleCallback || ((cb) => setTimeout(cb, 2000));
  whenIdle(() => {
    for (const r of router.getRoutes()) {
      const load = r.components?.default;
      // Already-visited routes hold the resolved component, not the loader.
      if (PREFETCH_ROUTES.includes(r.name) && typeof load === 'function') load().catch(() => {});
    }
  });
});

export default router;
