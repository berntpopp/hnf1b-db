import { describe, it, expect } from 'vitest';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { em, renderLines, strong } from '@/utils/tooltip';

const HOSTILE = '<img src=x onerror="window.__xss = true">';

describe('renderLines', () => {
  it('shows markup in labels as text', () => {
    const element = document.createElement('div');
    element.innerHTML = '<b>old</b>';
    renderLines(element, [[strong(HOSTILE)], ['Count: ', strong(0), em(HOSTILE)], [HOSTILE]]);
    expect(element.querySelector('img')).toBeNull();
    expect(element.querySelector('b')).toBeNull();
    expect(element.textContent).toBe(`${HOSTILE}Count: 0${HOSTILE}${HOSTILE}`);
    expect(element.querySelectorAll('br')).toHaveLength(2);
    expect(element.querySelector('strong').textContent).toBe(HOSTILE);
  });
});

describe('d3 .html()', () => {
  it('is not used: it would parse database text as markup', () => {
    const src = join(process.cwd(), 'src');
    const offenders = readdirSync(src, { recursive: true })
      .filter((file) => /\.(vue|js)$/.test(file))
      .filter((file) =>
        /\.html\(/.test(readFileSync(join(src, file), 'utf8').replace(/`\.html\(\)`/g, ''))
      );
    expect(offenders).toEqual([]);
  });
});
