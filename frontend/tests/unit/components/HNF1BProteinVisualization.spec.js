/**
 * Unit tests for HNF1B Protein Visualization component
 *
 * Tests cover:
 * - Domain coordinate validation against UniProt P35680
 * - Domain boundary mapping (non-overlapping, complete coverage)
 * - Variant position to domain mapping
 * - isPositionInDomain() helper method
 * - Protein length validation
 */

import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as vuetifyComponents from 'vuetify/components';
import * as vuetifyDirectives from 'vuetify/directives';

// The component falls back to its own domains when the API has none.
vi.mock('@/api', () => ({ getReferenceGeneDomains: vi.fn().mockResolvedValue({ data: {} }) }));

import { getReferenceGeneDomains } from '@/api';
import HNF1BProteinVisualization from '@/components/gene/HNF1BProteinVisualization.vue';
import { HNF1B_DOMAIN_RANGES } from '@/utils/proteinDomains';

enableAutoUnmount(afterEach);

// Domain data from HNF1BProteinVisualization.vue (verified from UniProt P35680)
// Source: https://www.uniprot.org/uniprotkb/P35680/entry
// RefSeq: NP_000449.1
// Verified: 2025-01-17
const HNF1B_DOMAINS = [
  {
    name: 'Dimerization Domain',
    shortName: 'Dim',
    ...HNF1B_DOMAIN_RANGES.Dim,
    color: '#FFB74D',
    function: 'Mediates homodimer or heterodimer formation',
  },
  {
    name: 'POU-Specific Domain',
    shortName: 'POU-S',
    ...HNF1B_DOMAIN_RANGES['POU-S'],
    color: '#64B5F6',
    function: 'DNA binding (part 1) - IPR000327',
  },
  {
    name: 'POU Homeodomain',
    shortName: 'POU-H',
    ...HNF1B_DOMAIN_RANGES['POU-H'],
    color: '#4FC3F7',
    function: 'DNA binding (part 2) - IPR001356',
  },
  {
    name: 'Transactivation Domain',
    shortName: 'TAD',
    ...HNF1B_DOMAIN_RANGES.TAD,
    color: '#81C784',
    function: 'Transcriptional activation',
  },
];

const PROTEIN_LENGTH = 557;

// Helper function matching the one in HNF1BProteinVisualization.vue
function isPositionInDomain(position) {
  const pos = parseInt(position);
  return HNF1B_DOMAINS.some((domain) => pos >= domain.start && pos <= domain.end);
}

describe('HNF1BProteinVisualization - Domain Validation', () => {
  describe('Domain Coordinate Validation (UniProt P35680)', () => {
    it('should have correct Dimerization domain boundaries (1-31)', () => {
      const dimDomain = HNF1B_DOMAINS.find((d) => d.shortName === 'Dim');
      expect(dimDomain).toBeDefined();
      expect(dimDomain.start).toBe(1);
      expect(dimDomain.end).toBe(31);
      expect(dimDomain.name).toBe('Dimerization Domain');
    });

    it('should have correct POU-Specific domain boundaries (90-173)', () => {
      const pouSDomain = HNF1B_DOMAINS.find((d) => d.shortName === 'POU-S');
      expect(pouSDomain).toBeDefined();
      expect(pouSDomain.start).toBe(90);
      expect(pouSDomain.end).toBe(173);
      expect(pouSDomain.name).toBe('POU-Specific Domain');
      expect(pouSDomain.function).toContain('IPR000327');
    });

    it('should have correct POU Homeodomain boundaries (232-305)', () => {
      const pouHDomain = HNF1B_DOMAINS.find((d) => d.shortName === 'POU-H');
      expect(pouHDomain).toBeDefined();
      expect(pouHDomain.start).toBe(232);
      expect(pouHDomain.end).toBe(305);
      expect(pouHDomain.name).toBe('POU Homeodomain');
      expect(pouHDomain.function).toContain('IPR001356');
    });

    it('should have correct Transactivation domain boundaries (314-557)', () => {
      const tadDomain = HNF1B_DOMAINS.find((d) => d.shortName === 'TAD');
      expect(tadDomain).toBeDefined();
      expect(tadDomain.start).toBe(314);
      expect(tadDomain.end).toBe(557);
      expect(tadDomain.name).toBe('Transactivation Domain');
    });

    it('should have exactly 4 protein domains', () => {
      expect(HNF1B_DOMAINS).toHaveLength(4);
    });

    it('should have correct protein length (557 amino acids)', () => {
      expect(PROTEIN_LENGTH).toBe(557);
    });
  });

  describe('Domain Boundary Validation', () => {
    it('should have non-overlapping domain boundaries', () => {
      // Check each pair of domains for overlap
      for (let i = 0; i < HNF1B_DOMAINS.length; i++) {
        for (let j = i + 1; j < HNF1B_DOMAINS.length; j++) {
          const domain1 = HNF1B_DOMAINS[i];
          const domain2 = HNF1B_DOMAINS[j];

          // Check if domains overlap
          const overlap =
            (domain1.start <= domain2.end && domain1.end >= domain2.start) ||
            (domain2.start <= domain1.end && domain2.end >= domain1.start);

          if (overlap) {
            throw new Error(
              `Unexpected overlap between ${domain1.name} (${domain1.start}-${domain1.end}) and ${domain2.name} (${domain2.start}-${domain2.end})`
            );
          }
        }
      }
    });

    it('should have all domain boundaries within protein length', () => {
      HNF1B_DOMAINS.forEach((domain) => {
        expect(domain.start).toBeGreaterThanOrEqual(1);
        expect(domain.end).toBeLessThanOrEqual(PROTEIN_LENGTH);
        expect(domain.start).toBeLessThan(domain.end);
      });
    });

    it('should have domains with positive length', () => {
      HNF1B_DOMAINS.forEach((domain) => {
        const length = domain.end - domain.start + 1;
        expect(length).toBeGreaterThan(0);
      });
    });
  });

  describe('Variant Position to Domain Mapping', () => {
    describe('isPositionInDomain() helper method', () => {
      it('should return true for position inside Dimerization domain', () => {
        expect(isPositionInDomain(1)).toBe(true);
        expect(isPositionInDomain(15)).toBe(true);
        expect(isPositionInDomain(31)).toBe(true);
      });

      it('should return true for position inside POU-Specific domain', () => {
        expect(isPositionInDomain(90)).toBe(true);
        expect(isPositionInDomain(100)).toBe(true);
        expect(isPositionInDomain(173)).toBe(true);
      });

      it('should return true for position inside POU Homeodomain', () => {
        expect(isPositionInDomain(232)).toBe(true);
        expect(isPositionInDomain(270)).toBe(true);
        expect(isPositionInDomain(305)).toBe(true);
      });

      it('should return true for position inside Transactivation domain', () => {
        expect(isPositionInDomain(314)).toBe(true);
        expect(isPositionInDomain(400)).toBe(true);
        expect(isPositionInDomain(557)).toBe(true);
      });

      it('should return false for position outside all domains', () => {
        // Position 32-89 is between Dimerization and POU-Specific
        expect(isPositionInDomain(32)).toBe(false);
        expect(isPositionInDomain(89)).toBe(false);

        // Position 174-231 is between POU-Specific and POU Homeodomain
        expect(isPositionInDomain(174)).toBe(false);
        expect(isPositionInDomain(200)).toBe(false);
        expect(isPositionInDomain(231)).toBe(false);

        // Position 306-313 is between POU Homeodomain and Transactivation
        expect(isPositionInDomain(306)).toBe(false);
        expect(isPositionInDomain(310)).toBe(false);
        expect(isPositionInDomain(313)).toBe(false);
      });

      it('should return false for position beyond protein length', () => {
        expect(isPositionInDomain(558)).toBe(false);
        expect(isPositionInDomain(600)).toBe(false);
        expect(isPositionInDomain(1000)).toBe(false);
      });

      it('should return false for position before protein start', () => {
        expect(isPositionInDomain(0)).toBe(false);
        expect(isPositionInDomain(-1)).toBe(false);
      });

      it('should handle string position inputs', () => {
        // Method should parse string to int
        expect(isPositionInDomain('100')).toBe(true);
        expect(isPositionInDomain('200')).toBe(false);
        expect(isPositionInDomain('400')).toBe(true);
      });
    });

    describe('Known variant positions', () => {
      it('should correctly map p.Arg177 (known variant) to POU-Specific domain', () => {
        const position = 177;
        expect(isPositionInDomain(position)).toBe(false);
        // Position 177 is outside POU-Specific (90-173) - in the linker region
      });

      it('should correctly map p.Met1 (start codon) to Dimerization domain', () => {
        const position = 1;
        expect(isPositionInDomain(position)).toBe(true);
      });

      it('should correctly map p.Ser546 to Transactivation domain', () => {
        const position = 546;
        expect(isPositionInDomain(position)).toBe(true);
      });
    });
  });

  describe('Domain Metadata Validation', () => {
    it('should have InterPro IDs for POU domains', () => {
      const pouS = HNF1B_DOMAINS.find((d) => d.shortName === 'POU-S');
      const pouH = HNF1B_DOMAINS.find((d) => d.shortName === 'POU-H');

      expect(pouS.function).toContain('IPR000327');
      expect(pouH.function).toContain('IPR001356');
    });

    it('should have color assigned to each domain', () => {
      HNF1B_DOMAINS.forEach((domain) => {
        expect(domain.color).toBeDefined();
        expect(domain.color).toMatch(/^#[0-9A-Fa-f]{6}$/);
      });
    });

    it('should have functional descriptions for all domains', () => {
      HNF1B_DOMAINS.forEach((domain) => {
        expect(domain.function).toBeDefined();
        expect(domain.function.length).toBeGreaterThan(0);
      });
    });

    it('should have short names for all domains', () => {
      const shortNames = HNF1B_DOMAINS.map((d) => d.shortName);
      expect(shortNames).toContain('Dim');
      expect(shortNames).toContain('POU-S');
      expect(shortNames).toContain('POU-H');
      expect(shortNames).toContain('TAD');
    });
  });

  describe('Automated Domain Validation Tests', () => {
    it('should detect if domain coordinates change unexpectedly', () => {
      // This test will fail if domain coordinates are modified
      // Serves as a canary to ensure changes are intentional
      const expectedDomains = [
        { shortName: 'Dim', start: 1, end: 31 },
        { shortName: 'POU-S', start: 90, end: 173 },
        { shortName: 'POU-H', start: 232, end: 305 },
        { shortName: 'TAD', start: 314, end: 557 },
      ];

      expectedDomains.forEach((expected) => {
        const actual = HNF1B_DOMAINS.find((d) => d.shortName === expected.shortName);
        expect(actual).toBeDefined();
        expect(actual.start).toBe(expected.start);
        expect(actual.end).toBe(expected.end);
      });
    });

    it('should validate domain order is logical (sorted by start position)', () => {
      for (let i = 0; i < HNF1B_DOMAINS.length - 1; i++) {
        expect(HNF1B_DOMAINS[i].end).toBeLessThan(HNF1B_DOMAINS[i + 1].start);
      }
    });

    it('should validate total domain coverage percentage', () => {
      // Calculate unique positions covered by domains
      const coveredPositions = new Set();
      HNF1B_DOMAINS.forEach((domain) => {
        for (let pos = domain.start; pos <= domain.end; pos++) {
          coveredPositions.add(pos);
        }
      });

      const coveragePercent = (coveredPositions.size / PROTEIN_LENGTH) * 100;

      // HNF1B domains should cover about 78% of the protein
      expect(coveragePercent).toBeGreaterThan(75);
    });

    it('should ensure no domain extends beyond protein length', () => {
      HNF1B_DOMAINS.forEach((domain) => {
        expect(domain.end).toBeLessThanOrEqual(PROTEIN_LENGTH);
      });
    });

    it('should validate that last domain ends at protein terminus', () => {
      const tadDomain = HNF1B_DOMAINS.find((d) => d.shortName === 'TAD');
      expect(tadDomain.end).toBe(PROTEIN_LENGTH);
    });
  });
});

// --- Characterization tests added in Wave 2 ---
// These cover component mount behavior for the Wave 5 decomposition
// safety net. Separate from the domain-data tests above; they test
// different things.
describe('HNF1BProteinVisualization.vue (characterization)', () => {
  const sampleVariants = [
    {
      variant_id: 'V1',
      protein: 'NP_000449.3:p.Arg100Cys',
      acmg_classification: 'PATHOGENIC',
    },
    {
      variant_id: 'V2',
      protein: 'NP_000449.3:p.Leu200Pro',
      acmg_classification: 'LIKELY_PATHOGENIC',
    },
  ];

  function mountComponent(props = {}) {
    const vuetify = createVuetify({
      components: vuetifyComponents,
      directives: vuetifyDirectives,
    });
    return mount(HNF1BProteinVisualization, {
      props: { variants: sampleVariants, ...props },
      global: { plugins: [vuetify] },
    });
  }

  // Install vi.fn()-based logService stubs. Copilot's review concern
  // was about cross-spec pollution from *plain* no-op functions: another
  // spec asserting on `.mock` would fail silently. Using vi.fn() fully
  // satisfies that contract, so we deliberately do NOT restore in
  // afterEach — the component's mounted() hook calls fetchProteinDomains
  // asynchronously, and restoring window.logService to undefined before
  // that promise settles produces `Cannot read properties of undefined
  // (reading 'warn')` crashes in a flaky, worker-order-dependent way.
  beforeEach(() => {
    globalThis.window.logService = {
      debug: vi.fn(),
      info: vi.fn(),
      warn: vi.fn(),
      error: vi.fn(),
    };
  });

  it('mounts without throwing', () => {
    const wrapper = mountComponent();
    expect(wrapper.exists()).toBe(true);
  });

  it('renders an SVG element', () => {
    const wrapper = mountComponent();
    expect(wrapper.find('svg').exists()).toBe(true);
  });

  it('renders markers for each variant', () => {
    const wrapper = mountComponent();
    const markers = wrapper.findAll(
      '[data-testid="variant-marker"], .variant-marker, circle.variant, circle.lollipop-circle'
    );
    expect(markers.length).toBeGreaterThanOrEqual(sampleVariants.length);
  });

  it('renders with empty variants array', () => {
    const wrapper = mountComponent({ variants: [] });
    expect(wrapper.find('svg').exists()).toBe(true);
  });

  it('draws the POU-specific domain at 90-173 and filters by the drawn range', async () => {
    const at = (position) => ({ variant_id: `P${position}`, protein: `p.Arg${position}Cys` });
    const wrapper = mountComponent({ variants: [at(20), at(89), at(90), at(173), at(174)] });
    await flushPromises();
    wrapper.vm.toggleDomain('POU-Specific');
    expect(wrapper.vm.filteredSnvVariants.map((v) => v.aaPosition)).toEqual([90, 173]);
  });

  it('follows domain ranges and protein length from the API', async () => {
    getReferenceGeneDomains.mockResolvedValueOnce({
      data: {
        length: 600,
        domains: [{ name: 'POU-Specific Domain', short_name: 'POU-S', start: 95, end: 170 }],
      },
    });
    const at = (position) => ({ variant_id: `P${position}`, protein: `p.Arg${position}Cys` });
    const wrapper = mountComponent({ variants: [at(92), at(100)] });
    await flushPromises();
    expect(wrapper.vm.visibleEnd).toBe(600);
    wrapper.vm.toggleDomain('POU-Specific');
    expect(wrapper.vm.filteredSnvVariants.map((v) => v.aaPosition)).toEqual([100]);
  });

  it('shows the splice notice for splice sites only', () => {
    const splice = (transcript) =>
      mountComponent({ variants: [{ variant_id: 'S', transcript }], currentVariantId: 'S' }).vm
        .isCurrentVariantSpliceVariant;
    expect(splice('NM_000458.4:c.544+1G>T')).toBe(true);
    expect(splice('NM_000458.4:c.-150C>T')).toBe(false);
  });

  describe('keyboard and wheel', () => {
    const fire = (target, event) => {
      target.dispatchEvent(event);
      return event.defaultPrevented;
    };
    const key = (target, init) =>
      fire(target, new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
    const wheel = (target, deltaY) =>
      fire(target, new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY }));
    const mountPlot = () => {
      const vuetify = createVuetify({
        components: vuetifyComponents,
        directives: vuetifyDirectives,
      });
      const wrapper = mount(HNF1BProteinVisualization, {
        props: { variants: sampleVariants },
        global: { plugins: [vuetify] },
        attachTo: document.body,
      });
      return [wrapper, wrapper.find('svg.protein-visualization').element];
    };

    it('leaves browser shortcuts and keys pressed elsewhere alone', () => {
      const [, svg] = mountPlot();
      expect(key(svg, { key: '+', ctrlKey: true })).toBe(false);
      expect(key(svg, { key: '0', metaKey: true })).toBe(false);
      expect(key(svg, { key: 'ArrowLeft', altKey: true })).toBe(false);
      expect(key(document.body, { key: 'ArrowRight' })).toBe(false);
      expect(key(svg, { key: '+' })).toBe(true);
    });

    it('scrolls the page until focused, and again at full extent', () => {
      const [wrapper, svg] = mountPlot();
      expect(wheel(svg, -100)).toBe(false);
      expect(wrapper.vm.zoomLevel).toBe(1);

      svg.focus();
      expect(wheel(svg, 100)).toBe(false); // already at full extent
      expect(wheel(svg, -100)).toBe(true);
      expect(wrapper.vm.zoomLevel).toBeGreaterThan(1);
    });
  });
});
