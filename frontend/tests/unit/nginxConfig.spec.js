import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, it, expect } from 'vitest';

const config = readFileSync(path.resolve(process.cwd(), 'nginx/nginx.prod.conf'), 'utf8').replace(
  /^\s*#.*$/gm,
  ''
);

describe('nginx.prod.conf', () => {
  it('keeps credentials in links out of its logs', () => {
    expect(config).toMatch(/log_format main[^;]*\$logged_request/);
    expect(config).not.toMatch(/log_format main[^;]*"\$request"/);
    expect(config).toContain('Referrer-Policy "strict-origin"');
    expect(config).toMatch(/location ~ \^\/api\/v2\/auth\/[^{]*\{\s*error_log \/dev\/null/);
  });

  // One add_header in a location silently drops all security headers there.
  it('adds response headers in the server block only', () => {
    const locations = [...config.matchAll(/location\s+([^{]+?)\s*\{([^}]*)\}/g)];
    expect(locations.length).toBeGreaterThan(3);
    const withHeaders = locations.filter(([, , body]) => body.includes('add_header'));
    // The proxied API opts out on purpose: the backend sends its own headers.
    expect(withHeaders.map(([, name]) => name)).toEqual([
      '/api/',
      expect.stringContaining('/api/v2/auth/'),
    ]);
  });

  it('allows what the app needs under the CSP', () => {
    const csp = config.match(/Content-Security-Policy "([^"]+)"/)[1];
    const directive = (name) => csp.split(';').find((d) => d.trim().startsWith(`${name} `));
    expect(directive('img-src')).toContain('blob:'); // chart PNG export
    expect(directive('worker-src')).toContain('blob:'); // NGL
    expect(directive('connect-src')).toContain("'self'"); // same-origin API
  });
});
