import { defineConfig } from 'vitest/config';
import vue from '@vitejs/plugin-vue';
import path from 'path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// Vitest configuration for Vue 3 + Composition API component testing
export default defineConfig({
  plugins: [vue()],

  // Test-specific configuration
  test: {
    // Jest-compatible global API (describe, it, expect, etc.)
    globals: true,

    // happy-dom for Vue component testing (faster than jsdom)
    environment: 'happy-dom',

    // Force Vite to transform Vuetify through its pipeline so CSS
    // imports from vuetify/lib/**/*.css don't hit the native Node
    // ESM loader (which errors with `Unknown file extension ".css"`
    // in the threads pool on CI). Without this, specs that mount
    // Vuetify components fail to load on CI even though they pass
    // locally in vmThreads mode.
    server: {
      deps: {
        inline: ['vuetify'],
      },
    },

    // Use vmThreads pool for WSL2 compatibility
    // Both 'threads' and 'forks' have known timeout issues in WSL2 environment
    // vmThreads uses isolated contexts but runs in main process (no worker communication issues)
    pool: process.env.CI ? 'threads' : 'vmThreads',

    // Pool configuration (top-level in Vitest 4, previously under poolOptions)
    vmThreads: {
      memoryLimit: '512MB',
    },
    threads: {
      singleThread: false,
    },

    // Global test setup — polyfills (ResizeObserver, visualViewport) and
    // Vuetify default plugin registration. Must run in every test environment.
    setupFiles: ['tests/setup.js'],

    // Timeout configuration
    testTimeout: 10000, // 10 seconds for individual tests
    hookTimeout: 10000, // 10 seconds for hooks (beforeEach, afterEach)

    // Coverage configuration
    coverage: {
      provider: 'v8', // Native V8 coverage (faster than Istanbul)
      reporter: ['text', 'json', 'html'],
      exclude: [
        'src/main.js',
        'src/router/index.js',
        '**/node_modules/**',
        '**/tests/**',
        '**/*.config.js',
        '**/*.spec.js',
      ],
      // Floors sit about 5 points below the measured coverage, so they catch a
      // real regression and tolerate small changes. Only files that a spec
      // imports are counted. The two shared components have their own floors
      // because the overall figure would hide a drop there.
      thresholds: {
        lines: 57,
        functions: 50,
        branches: 47,
        statements: 55,
        'src/components/SearchCard.vue': {
          lines: 45,
          functions: 17,
          branches: 17,
          statements: 40,
        },
        'src/components/common/AppDataTable.vue': {
          lines: 95,
          functions: 95,
          branches: 89,
          statements: 95,
        },
      },
    },

    // Test file patterns
    include: ['tests/unit/**/*.spec.js', 'tests/components/**/*.spec.js'],
  },

  // Path alias resolution
  resolve: {
    alias: {
      '@': path.resolve(__dirname, 'src'),
      'sprintf-js': path.resolve(__dirname, 'src/utils/sprintf.js'),
    },
  },
});
