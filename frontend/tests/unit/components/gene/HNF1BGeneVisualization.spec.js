/**
 * Characterization test for HNF1BGeneVisualization.vue.
 *
 * Tests observable mount behavior: SVG renders, variant markers
 * appear based on the variants prop, zoom controls are present.
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { enableAutoUnmount, mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

// No network in unit tests; the plot works without the region's gene list.
vi.mock('@/api', () => ({
  getReferenceGenomicRegion: vi.fn().mockResolvedValue({ data: { genes: [] } }),
}));

import HNF1BGeneVisualization from '@/components/gene/HNF1BGeneVisualization.vue';

enableAutoUnmount(afterEach);

globalThis.window.logService = {
  debug: vi.fn(),
  info: vi.fn(),
  warn: vi.fn(),
  error: vi.fn(),
};

// Sample variants using hg38 coordinates within the HNF1B gene region
// (chr17:37,686,430-37,745,059). extractVariantPosition() parses the
// hg38 field via the `chr\d+-\d+-` pattern to determine marker placement.
const sampleVariants = [
  {
    variant_id: 'VAR-001',
    hg38: 'chr17-37741000-G-A',
    hgvs_c: 'NM_000458.4:c.100G>A',
    classificationVerdict: 'PATHOGENIC',
    phenopacket_count: 5,
  },
  {
    variant_id: 'VAR-002',
    hg38: 'chr17-37733700-A-T',
    hgvs_c: 'NM_000458.4:c.600A>T',
    classificationVerdict: 'LIKELY_PATHOGENIC',
    phenopacket_count: 2,
  },
];

function makeWrapper(props = {}) {
  const vuetify = createVuetify({ components, directives });
  return mount(HNF1BGeneVisualization, {
    props: { variants: sampleVariants, ...props },
    global: { plugins: [vuetify] },
  });
}

describe('HNF1BGeneVisualization.vue (characterization)', () => {
  it('mounts without throwing', () => {
    const wrapper = makeWrapper();
    expect(wrapper.exists()).toBe(true);
  });

  it('renders an SVG element', () => {
    const wrapper = makeWrapper();
    expect(wrapper.find('svg').exists()).toBe(true);
  });

  it('renders one marker per variant in the variants prop', () => {
    const wrapper = makeWrapper();
    // SNV variants are rendered as <circle class="variant-circle"> per
    // the current template (gene/HNF1BGeneVisualization.vue ~line 399).
    const markers = wrapper.findAll(
      '[data-testid="variant-marker"], .variant-circle, circle.variant'
    );
    expect(markers.length).toBeGreaterThanOrEqual(sampleVariants.length);
  });

  it('renders nothing catastrophic when variants prop is empty', () => {
    const wrapper = makeWrapper({ variants: [] });
    expect(wrapper.find('svg').exists()).toBe(true);
  });

  // Zoom-in is now accessibly labelled (data-testid="zoom-in" / aria-label="Zoom in")
  // and applies a d3 zoom transform (via a short transition) to #zoom-group.
  it('zoom in button increases the visible scale', async () => {
    const wrapper = makeWrapper();
    const zoomIn = wrapper.find('[data-testid="zoom-in"]');
    expect(zoomIn.exists()).toBe(true);

    const transform = () => wrapper.find('#zoom-group').attributes('transform') || '';
    const before = transform();
    await zoomIn.trigger('click');

    // zoomIn() animates via a d3 transition, so the transform lands asynchronously.
    await vi.waitFor(() => expect(transform()).toMatch(/scale\(/), {
      timeout: 2000,
      interval: 25,
    });

    const after = transform();
    expect(after).not.toBe(before);
    expect(after).toMatch(/scale\(/);
  });
});

describe('CNV bars', () => {
  const cnvs = (count) =>
    Array.from({ length: count }, (_, i) => ({
      variant_id: `CNV-${i}`,
      hg38: `17:${36500000 + i * 1000}-${37800000 - i * 1000}:DEL`,
      variant_type: 'deletion',
      classificationVerdict: 'PATHOGENIC',
    }));

  // Bars start around y = 270; a taller SVG used to push them down as well,
  // so the smallest CNVs fell off the bottom while the header still counted them.
  it.each([
    ['cnv', 1],
    ['cnv', 5],
    ['cnv', 20],
    ['cnv', 60],
    ['cnv', 100],
    ['gene', 60],
  ])('draws every bar above the coordinate labels (%s view, %i CNVs)', (forceViewMode, count) => {
    const wrapper = makeWrapper({ variants: cnvs(count), forceViewMode });
    const bars = wrapper.findAll('.cnv-rect');
    expect(bars).toHaveLength(count);
    const labelTop = Number(wrapper.find('.coordinate-label').attributes('y')) - 11;
    for (const bar of bars) {
      expect(Number(bar.attributes('y')) + Number(bar.attributes('height'))).toBeLessThan(labelTop);
    }
    expect(Number(wrapper.find('svg.gene-visualization').attributes('height'))).toBeGreaterThan(
      labelTop
    );
  });
});

describe('keyboard and wheel', () => {
  const press = (target, init) => {
    const event = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init });
    target.dispatchEvent(event);
    return event.defaultPrevented;
  };
  const plot = (wrapper) => wrapper.find('svg.gene-visualization').element;

  function mountAttached() {
    const vuetify = createVuetify({ components, directives });
    return mount(HNF1BGeneVisualization, {
      props: { variants: sampleVariants },
      global: { plugins: [vuetify] },
      attachTo: document.body,
    });
  }

  it('leaves browser shortcuts and keys pressed elsewhere alone', () => {
    const wrapper = mountAttached();
    for (const modifier of ['ctrlKey', 'metaKey', 'altKey']) {
      for (const key of ['+', '-', '0']) {
        expect(press(plot(wrapper), { key, [modifier]: true })).toBe(false);
      }
    }
    expect(press(document.body, { key: '+' })).toBe(false);
  });

  it('zooms with plain keys when the plot has focus', () => {
    const wrapper = mountAttached();
    expect(plot(wrapper).getAttribute('tabindex')).toBe('0');
    expect(press(plot(wrapper), { key: '+', shiftKey: true })).toBe(true);
  });

  it('takes the wheel only after the plot was focused', () => {
    const wrapper = mountAttached();
    const { isPlotGesture } = wrapper.vm;
    expect(isPlotGesture({ type: 'wheel' })).toBe(false);
    plot(wrapper).focus();
    expect(isPlotGesture({ type: 'wheel' })).toBe(true);
    expect(isPlotGesture({ type: 'wheel', ctrlKey: true })).toBe(false);
  });

  it('keeps the pan limits in step with the plot size', async () => {
    const wrapper = mountAttached();
    wrapper.vm.svgWidth = 1500;
    await nextTick();
    expect(wrapper.vm.d3Zoom.translateExtent()).toEqual([
      [0, 0],
      [1500, wrapper.vm.dynamicSvgHeight],
    ]);
  });
});
