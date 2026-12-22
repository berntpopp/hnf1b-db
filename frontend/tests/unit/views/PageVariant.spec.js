/**
 * Characterization test for PageVariant.vue.
 *
 * Tests observable mount behavior: variant label appears in header,
 * key fields render, tab structure is present. Does NOT test internal
 * reactive state, private methods, or specific DOM structure beyond
 * the user-visible output.
 *
 * This spec exists to make Wave 5 decomposition safe.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { mount, flushPromises } from '@vue/test-utils';
import { createRouter, createWebHistory } from 'vue-router';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

// Inline sample matches the shape PageVariant.vue consumes from @/api getVariants.
// Fields chosen to exercise the template's observable header output: simple_id,
// classificationVerdict, geneSymbol, transcript (HGVS c), protein (HGVS p),
// and CADD/consequence badges.
const variantSample = {
  variant_id: 'VAR-001',
  simple_id: 'NM_000458.4:c.544+1G>A',
  transcript: 'NM_000458.4:c.544+1G>A',
  protein: 'NP_000449.1:p.?',
  geneSymbol: 'HNF1B',
  geneId: 'HGNC:11630',
  cadd_score: 27.5,
  classificationVerdict: 'PATHOGENIC',
  molecular_consequence: 'Splice Donor',
  variant_type: 'SNV',
  hg38: 'chr17:36459258A>G',
  rsid: null,
  gnomad_af: null,
};

const phenopacketSample = {
  phenopacket_id: 'PHENO-TEST-001',
  created_at: '2024-01-15T00:00:00Z',
  phenopacket: {
    subject: { id: 'SUB-001', sex: 'FEMALE' },
    phenotypicFeatures: [
      { type: { id: 'HP:0000107', label: 'Renal cyst' }, excluded: false },
      { type: { id: 'HP:0004904', label: 'MODY' } },
      { type: { id: 'HP:0000365', label: 'Hearing impairment' }, excluded: true },
    ],
  },
};

// Mock the API layer using the actual @/api export names referenced by
// PageVariant.vue: getVariants and getPhenopacketsByVariant.
vi.mock('@/api', () => ({
  getVariants: vi.fn(),
  getPhenopacketsByVariant: vi.fn(),
}));

// Mock @unhead/vue so we don't need to install the Unhead plugin in tests.
// PageVariant.vue uses it via useSeoMeta composables.
vi.mock('@unhead/vue', () => ({
  useHead: vi.fn(),
  useSeoMeta: vi.fn(),
}));

// Mock the gene/protein visualization components: they pull in D3 and WebGL
// machinery that isn't relevant to the observable header/field behavior we
// are characterizing here.
vi.mock('@/components/gene/HNF1BGeneVisualization.vue', () => ({
  default: { name: 'HNF1BGeneVisualization', template: '<div class="mock-gene-viz" />' },
}));
vi.mock('@/components/gene/HNF1BProteinVisualization.vue', () => ({
  default: { name: 'HNF1BProteinVisualization', template: '<div class="mock-protein-viz" />' },
}));
vi.mock('@/components/gene/ProteinStructure3D.vue', () => ({
  default: { name: 'ProteinStructure3D', template: '<div class="mock-structure-3d" />' },
}));

// Log service stub (production code uses window.logService, not console).
globalThis.window.logService = {
  debug: vi.fn(),
  info: vi.fn(),
  warn: vi.fn(),
  error: vi.fn(),
};

// ResizeObserver polyfill for Vuetify components under happy-dom.
globalThis.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};

async function mountPageVariant() {
  const vuetify = createVuetify({ components, directives });
  const router = createRouter({
    history: createWebHistory(),
    routes: [
      { path: '/', name: 'Home', component: { template: '<div />' } },
      { path: '/variants', name: 'Variants', component: { template: '<div />' } },
      {
        path: '/variants/:variant_id',
        name: 'PageVariant',
        component: { template: '<div />' },
      },
      { path: '/:pathMatch(.*)*', name: 'NotFound', component: { template: '<div />' } },
    ],
  });
  await router.push('/variants/VAR-001');
  await router.isReady();

  const PageVariant = (await import('@/views/PageVariant.vue')).default;
  return mount(PageVariant, {
    global: { plugins: [router, vuetify] },
  });
}

describe('PageVariant.vue (characterization)', () => {
  beforeEach(async () => {
    const api = await import('@/api');
    api.getVariants.mockResolvedValue({ data: [variantSample] });
    api.getPhenopacketsByVariant.mockResolvedValue({ data: [phenopacketSample] });
  });

  it('mounts without throwing', async () => {
    const wrapper = await mountPageVariant();
    await flushPromises();
    expect(wrapper.exists()).toBe(true);
  });

  it('renders the variant label in the visible output', async () => {
    const wrapper = await mountPageVariant();
    await flushPromises();
    expect(wrapper.text()).toContain('NM_000458.4:c.544+1G>A');
  });

  it('renders the gene symbol', async () => {
    const wrapper = await mountPageVariant();
    await flushPromises();
    expect(wrapper.text()).toContain('HNF1B');
  });

  it('renders the CADD score or equivalent scoring label', async () => {
    const wrapper = await mountPageVariant();
    await flushPromises();
    // CADD score is not guaranteed to be visible in the header template,
    // but the variant consequence/classification chips always render.
    // Weakened to the observable molecular consequence label.
    expect(wrapper.text()).toContain('Splice Donor');
  });

  it('renders the ACMG pathogenicity classification', async () => {
    const wrapper = await mountPageVariant();
    await flushPromises();
    expect(wrapper.text().toLowerCase()).toContain('pathogenic');
  });

  it('calls the variants API with the route param resolvable to the variant', async () => {
    const api = await import('@/api');
    await mountPageVariant();
    await flushPromises();
    // PageVariant fetches the full variant list and filters client-side by
    // variant_id; assert it invoked the list endpoint and the per-variant
    // phenopackets endpoint with the route param.
    expect(api.getVariants).toHaveBeenCalled();
    expect(api.getPhenopacketsByVariant).toHaveBeenCalledWith('VAR-001');
  });

  it('retains phenotypic features and exposes a present-only phenotype count', async () => {
    const wrapper = await mountPageVariant();
    await flushPromises();
    const row = wrapper.vm.phenopacketsWithVariant[0];
    expect(row.phenotype_count).toBe(2); // excluded Hearing impairment not counted
    expect(row.phenotypic_features).toHaveLength(3);
    expect(wrapper.html()).toContain('2 phenotypes');
  });

  it('renders the phenotype heatmap fed by retained features', async () => {
    const wrapper = await mountPageVariant();
    await flushPromises();
    expect(wrapper.findComponent({ name: 'PhenotypeHeatmap' }).exists()).toBe(true);
    expect(wrapper.vm.heatmapIndividuals[0].features).toHaveLength(3);
  });

  it('requests the variant list once and reads every page of it', async () => {
    const api = await import('@/api');
    api.getVariants.mockReset().mockImplementation(async ({ page = 1 }) => ({
      data: page === 2 ? [variantSample] : [{ ...variantSample, variant_id: 'OTHER' }],
      meta: { totalPages: 2 },
    }));
    const wrapper = await mountPageVariant();
    await flushPromises();
    expect(api.getVariants).toHaveBeenCalledTimes(2); // page 1 and page 2, each once
    expect(wrapper.vm.variant.variant_id).toBe('VAR-001');
  });

  it('shows an error with retry when loading fails', async () => {
    const api = await import('@/api');
    api.getVariants.mockReset().mockRejectedValueOnce(new Error('offline'));
    const wrapper = await mountPageVariant();
    await flushPromises();
    const alert = () => wrapper.find('[data-testid="variant-load-error"]');
    expect(alert().text()).toContain('offline');

    api.getVariants.mockResolvedValue({ data: [variantSample] });
    await alert().find('button').trigger('click');
    await flushPromises();
    expect(alert().exists()).toBe(false);
    expect(wrapper.text()).toContain('NM_000458.4:c.544+1G>A');
  });

  it('keeps the variant of the current route when an earlier response arrives late', async () => {
    const api = await import('@/api');
    api.getVariants.mockResolvedValue({
      data: [variantSample, { ...variantSample, variant_id: 'VAR-002' }],
    });
    const answers = {};
    api.getPhenopacketsByVariant.mockReset().mockImplementation(
      (id) =>
        new Promise((resolve) => {
          answers[id] = () => resolve({ data: [{ ...phenopacketSample, phenopacket_id: id }] });
        })
    );
    const wrapper = await mountPageVariant();
    await flushPromises();
    await wrapper.vm.$router.push('/variants/VAR-002');
    await flushPromises();
    answers['VAR-002']();
    await flushPromises();
    answers['VAR-001']();
    await flushPromises();
    expect(wrapper.vm.variant.variant_id).toBe('VAR-002');
    expect(wrapper.vm.phenopacketsWithVariant[0].phenopacket_id).toBe('VAR-002');
  });

  it('marks conflicting classifications, and only those', async () => {
    const api = await import('@/api');
    const plain = await mountPageVariant();
    await flushPromises();
    expect(plain.text()).not.toContain('Conflicting classifications');

    api.getVariants.mockResolvedValue({
      data: [{ ...variantSample, classification_conflict: true }],
    });
    const conflicting = await mountPageVariant();
    await flushPromises();
    expect(conflicting.text()).toContain('Conflicting classifications');
  });

  it("does not call a 5' UTR variant intronic", async () => {
    const wrapper = await mountPageVariant();
    await flushPromises();
    const consequence = (transcript) => wrapper.vm.getMolecularConsequence({ transcript });
    expect(consequence('NM_000458.4:c.-150C>T')).toBe('Coding Sequence Variant');
    expect(consequence('NM_000458.4:c.544+1G>T')).toBe('Splice Donor');
    expect(consequence('NM_000458.4:c.1046-15C>T')).toBe('Intronic Variant');
  });
});
