import { describe, it, expect, vi, beforeEach } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as vuetifyComponents from 'vuetify/components';
import * as vuetifyDirectives from 'vuetify/directives';
import { apiClient } from '@/api';
import VariantAnnotationForm from '@/components/VariantAnnotationForm.vue';
import { soIdFor } from '@/utils/soTerms';

const vuetify = createVuetify();
// The detailed-entry suite below queries rendered VSelect/VTextarea/
// VCombobox component instances (findAllComponents({name: ...})), which
// requires Vuetify's components/directives to actually be registered on the
// plugin instance -- the bare `createVuetify()` above is enough for the
// pre-existing tests (they only call exposed methods directly, never touch
// the DOM), matching the same distinction PhenopacketCreateEdit.spec.js
// draws for its own Case-section-controls suite.
const fullVuetify = createVuetify({ components: vuetifyComponents, directives: vuetifyDirectives });

function mountForm() {
  return mount(VariantAnnotationForm, {
    props: { modelValue: [], subjectId: 'subject-1' },
    global: { plugins: [vuetify] },
  });
}

function descriptorOf(interpretation) {
  return interpretation.diagnosis.genomicInterpretations[0].variantInterpretation
    .variationDescriptor;
}

describe('VariantAnnotationForm payload shape', () => {
  it('sets moleculeContext to a GA4GH enum member, never a VEP consequence', () => {
    const wrapper = mountForm();
    const interp = wrapper.vm.createInterpretation('chr17-36459258-A-G', 'HNF1B', {
      consequence: 'missense_variant',
      consequenceSoId: 'SO:0001583',
    });

    expect(descriptorOf(interp).moleculeContext).toBe('genomic');
  });

  it('records the VEP consequence as an SO term in molecularConsequences', () => {
    const wrapper = mountForm();
    const interp = wrapper.vm.createInterpretation('chr17-36459258-A-G', 'HNF1B', {
      consequence: 'missense_variant',
      consequenceSoId: 'SO:0001583',
    });

    expect(descriptorOf(interp).molecularConsequences).toEqual([
      { id: 'SO:0001583', label: 'missense_variant' },
    ]);
  });

  it('omits molecularConsequences entirely when no consequence is known', () => {
    const wrapper = mountForm();
    const interp = wrapper.vm.createInterpretation('chr17-36459258-A-G', 'HNF1B');

    expect(descriptorOf(interp)).not.toHaveProperty('molecularConsequences');
  });

  it('never writes a non-VRS variation object', () => {
    const wrapper = mountForm();
    const interp = wrapper.vm.createInterpretation('chr17-36459258-A-G', 'HNF1B');

    expect(descriptorOf(interp)).not.toHaveProperty('variation');
  });

  it('records the notation as a VCF expression instead', () => {
    const wrapper = mountForm();
    const interp = wrapper.vm.createInterpretation('chr17-36459258-A-G', 'HNF1B');

    expect(descriptorOf(interp).expressions).toEqual([
      { syntax: 'vcf', value: 'chr17-36459258-A-G' },
    ]);
  });

  it('never writes impact or caddScore onto VariantInterpretation', () => {
    const wrapper = mountForm();
    const interp = wrapper.vm.createInterpretation('chr17-36459258-A-G', 'HNF1B', {
      impact: 'MODERATE',
      caddScore: 24.3,
    });
    const vi = interp.diagnosis.genomicInterpretations[0].variantInterpretation;

    expect(vi).not.toHaveProperty('impact');
    expect(vi).not.toHaveProperty('caddScore');
    expect(Object.keys(vi)).toEqual(['variationDescriptor']);
  });

  it('selects moleculeContext from the notation form', () => {
    const wrapper = mountForm();
    const t = (n) => descriptorOf(wrapper.vm.createInterpretation(n, 'HNF1B')).moleculeContext;

    expect(t('NM_000458.4:c.544+1G>A')).toBe('transcript');
    expect(t('NP_000449.1:p.Arg177Ter')).toBe('protein');
    expect(t('chr17-36459258-A-G')).toBe('genomic');
    expect(t('something-unrecognisable')).toBe('unspecified_molecule_context');
  });

  it('derives the SO id from the VEP term the annotate endpoint actually returns', () => {
    const wrapper = mountForm();
    // annotate_route.py:138 returns the term name only — no SO id.
    const interp = wrapper.vm.createInterpretation('chr17-36459258-A-G', 'HNF1B', {
      consequence: 'missense_variant',
      consequenceSoId: soIdFor('missense_variant'),
    });

    expect(descriptorOf(interp).molecularConsequences).toEqual([
      { id: 'SO:0001583', label: 'missense_variant' },
    ]);
  });

  it('omits molecularConsequences for an unmapped consequence rather than guessing', () => {
    const wrapper = mountForm();
    const interp = wrapper.vm.createInterpretation('chr17-36459258-A-G', 'HNF1B', {
      consequence: 'some_new_vep_term',
      consequenceSoId: soIdFor('some_new_vep_term'),
    });

    expect(descriptorOf(interp)).not.toHaveProperty('molecularConsequences');
  });

  it('infers the expression syntax from the notation form', () => {
    const wrapper = mountForm();
    const syntaxOf = (n) =>
      descriptorOf(wrapper.vm.createInterpretation(n, 'HNF1B')).expressions[0].syntax;

    expect(syntaxOf('NM_000458.4:c.544+1G>A')).toBe('hgvs.c');
    expect(syntaxOf('NP_000449.1:p.Arg177Ter')).toBe('hgvs.p');
    expect(syntaxOf('NC_000017.11:g.37738879A>G')).toBe('hgvs.g');
    expect(syntaxOf('rs587776470')).toBe('dbsnp');
    expect(syntaxOf('chr17-36459258-A-G')).toBe('vcf');
  });
});

// ── Task 5: detailed variant entry (design spec §3.2) ──────────────────────
// The quick VEP-annotate path above is untouched; these exercise the new,
// parallel structured entry area covering VariantReported, VariantType,
// hg38/hg19, dbVar xrefs, Varsome (hgvs.c), segregation and allelic state,
// plus editing an already-added variant in place.
describe('VariantAnnotationForm — detailed variant entry (Task 5)', () => {
  beforeEach(() => {
    window.logService = {
      debug: vi.fn(),
      info: vi.fn(),
      warn: vi.fn(),
      error: vi.fn(),
    };
  });

  const SEGREGATION_ITEMS = [
    { value: 'de_novo', label: 'De novo', description: null },
    {
      value: 'not_reported',
      label: 'Not reported',
      description: 'Source is silent on segregation',
    },
  ];
  const ALLELIC_STATE_ITEMS = [
    { id: 'GENO:0000135', label: 'heterozygous', description: 'Having one variant allele...' },
    {
      id: 'GENO:0000136',
      label: 'homozygous',
      description: 'Having two identical variant alleles',
    },
  ];
  const DETECTION_METHOD_ITEMS = [
    { value: 'ngs', label: 'Next-generation sequencing', description: null },
    {
      value: 'not_reported',
      label: 'Not reported',
      description: 'Source is silent on detection method',
    },
  ];

  function mountDetailedForm(props = {}) {
    return mount(VariantAnnotationForm, {
      props: {
        modelValue: [],
        subjectId: 'subject-1',
        detectionMethod: null,
        detectionMethodItems: DETECTION_METHOD_ITEMS,
        segregationItems: SEGREGATION_ITEMS,
        allelicStateItems: ALLELIC_STATE_ITEMS,
        ...props,
      },
      global: { plugins: [fullVuetify] },
    });
  }

  function findByLabel(wrapper, componentName, label) {
    return wrapper
      .findAllComponents({ name: componentName })
      .find((c) => c.props('label') === label);
  }

  function saveDetailedBtn(wrapper) {
    return wrapper.get('[data-testid="save-detailed-variant-btn"]');
  }

  async function setReported(wrapper, value) {
    const field = findByLabel(wrapper, 'VTextarea', 'Variant as reported');
    expect(field).toBeTruthy();
    await field.vm.$emit('update:modelValue', value);
  }

  function fixtureInterpretation(description) {
    return {
      id: `interpretation-${description}`,
      progressStatus: 'IN_PROGRESS',
      diagnosis: {
        genomicInterpretations: [
          {
            subjectOrBiosampleId: 'subject-1',
            interpretationStatus: 'UNKNOWN',
            variantInterpretation: {
              variationDescriptor: {
                id: `var:${description}`,
                label: description,
                description,
                geneContext: { valueId: 'HGNC:5024', symbol: 'HNF1B' },
                moleculeContext: 'unspecified_molecule_context',
              },
            },
          },
        ],
      },
    };
  }

  it('stores VariantReported byte-for-byte -- never trimmed, collapsed, or reformatted', async () => {
    const wrapper = mountDetailedForm();
    const raw = '  TCF2,  c.182T>G ,  V61G  ';

    await setReported(wrapper, raw);
    await saveDetailedBtn(wrapper).trigger('click');

    const emitted = wrapper.emitted('update:modelValue');
    expect(emitted).toBeTruthy();
    const interp = emitted[emitted.length - 1][0][0];

    expect(descriptorOf(interp).geneContext).toEqual({ valueId: 'HGNC:11630', symbol: 'HNF1B' });
    expect(descriptorOf(interp).description).toBe(raw);
    // Not a "trimmed equals trimmed" comparison: identical, character for character.
    expect(descriptorOf(interp).description).not.toBe(raw.trim());
    expect(descriptorOf(interp).description.length).toBe(raw.length);
  });

  it('stores hg38/hg19 as vcf expressions, hg38 first and untagged', async () => {
    const wrapper = mountDetailedForm();
    await setReported(wrapper, 'test variant');

    const hg19Field = findByLabel(wrapper, 'VTextField', 'hg19 (GRCh37)');
    const hg38Field = findByLabel(wrapper, 'VTextField', 'hg38 (GRCh38)');
    expect(hg19Field).toBeTruthy();
    expect(hg38Field).toBeTruthy();

    // Enter hg19 FIRST to prove ordering doesn't just track entry order.
    await hg19Field.vm.$emit('update:modelValue', 'chr17-36099532-G-A');
    await hg38Field.vm.$emit('update:modelValue', 'chr17-37739541-G-A');

    await saveDetailedBtn(wrapper).trigger('click');

    const emitted = wrapper.emitted('update:modelValue');
    const interp = emitted[emitted.length - 1][0][0];
    const expressions = descriptorOf(interp).expressions;

    // hg38 is byte-identical to the migrated shape: syntax + value, no version.
    expect(expressions[0]).toEqual({ syntax: 'vcf', value: 'chr17-37739541-G-A' });
    expect(expressions[1]).toEqual({
      syntax: 'vcf',
      value: 'chr17-36099532-G-A',
      version: 'GRCh37',
    });
    // The existing reader pattern resolves to hg38, not hg19.
    expect(expressions.find((e) => e.syntax === 'vcf').value).toBe('chr17-37739541-G-A');
  });

  it('reads hg38 back from a migrated descriptor that has no version key', async () => {
    // Regression: the reader used to require `version === 'GRCh38'`, which no
    // migrated record carries, so opening an existing variant showed hg38
    // blank and re-saving appended a duplicate expression.
    const existing = fixtureInterpretation('existing');
    descriptorOf(existing).expressions = [
      { syntax: 'vcf', value: 'chr17-37739541-G-A' },
      { syntax: 'hgvs.g', value: 'NC_000017.11:g.37739541G>A' },
    ];
    const wrapper = mountDetailedForm({ modelValue: [existing] });

    await wrapper.get('[data-testid="edit-variant-btn-0"]').trigger('click');
    expect(findByLabel(wrapper, 'VTextField', 'hg38 (GRCh38)').props('modelValue')).toBe(
      'chr17-37739541-G-A'
    );

    await saveDetailedBtn(wrapper).trigger('click');
    const emitted = wrapper.emitted('update:modelValue');
    const expressions = descriptorOf(emitted[emitted.length - 1][0][0]).expressions;
    // Exactly one vcf entry — no duplicate — and the derived hgvs.g survives.
    expect(expressions.filter((e) => e.syntax === 'vcf')).toHaveLength(1);
    expect(expressions.find((e) => e.syntax === 'hgvs.g').value).toBe('NC_000017.11:g.37739541G>A');
  });

  it('stores Varsome as the canonical hgvs.c expression entry', async () => {
    const wrapper = mountDetailedForm();
    await setReported(wrapper, 'test variant');

    const varsomeField = findByLabel(wrapper, 'VTextField', 'Varsome (hgvs.c)');
    await varsomeField.vm.$emit('update:modelValue', 'NM_000458.4:c.395A>G');

    await saveDetailedBtn(wrapper).trigger('click');
    const emitted = wrapper.emitted('update:modelValue');
    const interp = emitted[emitted.length - 1][0][0];

    expect(descriptorOf(interp).expressions.find((e) => e.syntax === 'hgvs.c').value).toBe(
      'NM_000458.4:c.395A>G'
    );
  });

  it('stores VariantType as an {id,label} SO term object via the structured select', async () => {
    const wrapper = mountDetailedForm();
    await setReported(wrapper, 'test variant');

    const typeSelect = findByLabel(wrapper, 'VSelect', 'Variant type');
    expect(typeSelect).toBeTruthy();
    await typeSelect.vm.$emit('update:modelValue', { id: 'SO:0000159', label: 'deletion' });

    await saveDetailedBtn(wrapper).trigger('click');
    const emitted = wrapper.emitted('update:modelValue');
    const interp = emitted[emitted.length - 1][0][0];

    expect(descriptorOf(interp).structuralType).toEqual({ id: 'SO:0000159', label: 'deletion' });
    expect(descriptorOf(interp).molecularConsequences).toBeUndefined();
  });

  it('routes SNV/indel to molecularConsequences, never structuralType', async () => {
    // The backend rejects any descriptor carrying `structuralType` without an
    // ISCN or GA4GH-CNV expression, so writing SNV there made every small
    // variant entered through the console unsaveable. The corpus partition is
    // exact: 440 structural on structuralType, 424 SNV/indel on
    // molecularConsequences.
    const wrapper = mountDetailedForm();
    await setReported(wrapper, 'test variant');

    const typeSelect = findByLabel(wrapper, 'VSelect', 'Variant type');
    await typeSelect.vm.$emit('update:modelValue', { id: 'SO:0001483', label: 'SNV' });

    await saveDetailedBtn(wrapper).trigger('click');
    const emitted = wrapper.emitted('update:modelValue');
    const descriptor = descriptorOf(emitted[emitted.length - 1][0][0]);

    expect(descriptor.structuralType).toBeUndefined();
    expect(descriptor.molecularConsequences).toEqual([{ id: 'SO:0001483', label: 'SNV' }]);
  });

  it('preserves a VEP consequence term when the variant type is set', async () => {
    const existing = fixtureInterpretation('existing');
    descriptorOf(existing).molecularConsequences = [
      { id: 'SO:0001583', label: 'missense_variant' },
    ];
    const wrapper = mountDetailedForm({ modelValue: [existing] });

    await wrapper.get('[data-testid="edit-variant-btn-0"]').trigger('click');
    const typeSelect = findByLabel(wrapper, 'VSelect', 'Variant type');
    await typeSelect.vm.$emit('update:modelValue', { id: 'SO:1000032', label: 'indel' });

    await saveDetailedBtn(wrapper).trigger('click');
    const emitted = wrapper.emitted('update:modelValue');
    const descriptor = descriptorOf(emitted[emitted.length - 1][0][0]);

    expect(descriptor.molecularConsequences).toEqual([
      { id: 'SO:1000032', label: 'indel' },
      { id: 'SO:0001583', label: 'missense_variant' },
    ]);
  });

  it('stores allelicState as a clean {id,label} object, stripping vocabulary description', async () => {
    const wrapper = mountDetailedForm();
    await setReported(wrapper, 'test variant');

    const allelicSelect = findByLabel(wrapper, 'VSelect', 'Allelic state');
    expect(allelicSelect).toBeTruthy();
    await allelicSelect.vm.$emit('update:modelValue', ALLELIC_STATE_ITEMS[0]);

    await saveDetailedBtn(wrapper).trigger('click');
    const emitted = wrapper.emitted('update:modelValue');
    const interp = emitted[emitted.length - 1][0][0];

    expect(descriptorOf(interp).allelicState).toEqual({
      id: 'GENO:0000135',
      label: 'heterozygous',
    });
  });

  it('stores dbVar IDs as xrefs via the chips input', async () => {
    const wrapper = mountDetailedForm();
    await setReported(wrapper, 'test variant');

    const combobox = wrapper.findAllComponents({ name: 'VCombobox' })[0];
    expect(combobox).toBeTruthy();
    await combobox.vm.$emit('update:modelValue', ['dbVar:nssv1184554']);

    await saveDetailedBtn(wrapper).trigger('click');
    const emitted = wrapper.emitted('update:modelValue');
    const interp = emitted[emitted.length - 1][0][0];

    expect(descriptorOf(interp).xrefs).toEqual(['dbVar:nssv1184554']);
  });

  it('stores segregation on extensions[segregation].value.origin', async () => {
    const wrapper = mountDetailedForm();
    await setReported(wrapper, 'test variant');

    const segSelect = findByLabel(wrapper, 'VSelect', 'Segregation');
    expect(segSelect).toBeTruthy();
    await segSelect.vm.$emit('update:modelValue', 'not_reported');

    await saveDetailedBtn(wrapper).trigger('click');
    const emitted = wrapper.emitted('update:modelValue');
    const interp = emitted[emitted.length - 1][0][0];

    expect(descriptorOf(interp).extensions).toEqual([
      { name: 'segregation', value: { origin: 'not_reported' } },
    ]);
  });

  it('never adds a variant with the annotation of another notation', async () => {
    const post = vi.spyOn(apiClient, 'post');
    post.mockResolvedValueOnce({
      data: { gene_symbol: 'HNF1B', most_severe_consequence: 'splice_donor_variant' },
    });
    const wrapper = mountDetailedForm();
    const input = findByLabel(wrapper, 'VTextField', 'Variant Notation');
    await input.vm.$emit('update:modelValue', 'NM_000458.4:c.544+1G>A');
    await wrapper.vm.annotate();
    await flushPromises();
    expect(wrapper.text()).toContain('NM_000458.4:c.544+1G>A');
    expect(wrapper.text()).toContain('Add Variant');

    await input.vm.$emit('update:modelValue', 'NM_000458.4:c.494G>A');
    expect(wrapper.text()).not.toContain('splice_donor_variant');
    expect(wrapper.text()).toContain('Add Without Annotation');

    // A response for the old text that arrives late is dropped as well.
    let deliver;
    post.mockImplementationOnce(() => new Promise((resolve) => (deliver = resolve)));
    wrapper.vm.annotate();
    await input.vm.$emit('update:modelValue', 'NM_000458.4:c.1A>G');
    deliver({ data: { gene_symbol: 'HNF1B', most_severe_consequence: 'missense_variant' } });
    await flushPromises();
    expect(wrapper.text()).not.toContain('missense_variant');
    post.mockRestore();
  });

  it('edits and removes the listed variant when an interpretation has none', async () => {
    const empty = { id: 'no-variant', diagnosis: { genomicInterpretations: [] } };
    const modelValue = [empty, fixtureInterpretation('one'), fixtureInterpretation('two')];
    const wrapper = mountDetailedForm({ modelValue });
    await wrapper.get('[data-testid="edit-variant-btn-0"]').trigger('click');
    expect(findByLabel(wrapper, 'VTextarea', 'Variant as reported').props('modelValue')).toBe(
      'one'
    );
    expect(wrapper.text()).toContain('Edit variant 1');
    await wrapper.get('[aria-label="Remove variant 2"]').trigger('click');
    expect(wrapper.emitted('update:modelValue').at(-1)[0]).toEqual([empty, modelValue[1]]);
  });

  it('reports typed quick-add text as pending until it is added', async () => {
    const wrapper = mountDetailedForm();
    const input = findByLabel(wrapper, 'VTextField', 'Variant Notation');
    await input.vm.$emit('update:modelValue', 'c.1A>G');
    expect(wrapper.emitted('update:pendingEdit').at(-1)).toEqual([true]);
    const add = wrapper.findAll('button').find((b) => b.text() === 'Add Without Annotation');
    await add.trigger('click');
    expect(wrapper.emitted('update:pendingEdit').at(-1)).toEqual([false]);
  });

  it('renders exactly one detection-method control for the whole case, not one per variant', async () => {
    const wrapper = mountDetailedForm({
      modelValue: [fixtureInterpretation('variant one'), fixtureInterpretation('variant two')],
    });

    const detectionSelects = wrapper
      .findAllComponents({ name: 'VSelect' })
      .filter((c) => c.props('label') === 'Detection method');
    expect(detectionSelects).toHaveLength(1);
  });

  it('emits update:detectionMethod (case-level, not per-variant) from that single control', async () => {
    const wrapper = mountDetailedForm();
    const detectionSelect = findByLabel(wrapper, 'VSelect', 'Detection method');
    expect(detectionSelect).toBeTruthy();

    await detectionSelect.vm.$emit('update:modelValue', 'ngs');

    expect(wrapper.emitted('update:detectionMethod')).toEqual([['ngs']]);
  });

  it('edits an already-added variant in place (not just appending), round-tripping a field', async () => {
    const wrapper = mountDetailedForm();

    await setReported(wrapper, 'original text');
    await saveDetailedBtn(wrapper).trigger('click');

    let emitted = wrapper.emitted('update:modelValue');
    const afterAdd = emitted[emitted.length - 1][0];
    await wrapper.setProps({ modelValue: afterAdd });

    const editBtn = wrapper.get('[data-testid="edit-variant-btn-0"]');
    await editBtn.trigger('click');

    const varsomeField = findByLabel(wrapper, 'VTextField', 'Varsome (hgvs.c)');
    await varsomeField.vm.$emit('update:modelValue', 'NM_000458.4:c.395A>G');

    await saveDetailedBtn(wrapper).trigger('click');

    emitted = wrapper.emitted('update:modelValue');
    const afterEdit = emitted[emitted.length - 1][0];

    // Edited in place: still exactly one variant, not appended as a second.
    expect(afterEdit).toHaveLength(1);
    expect(descriptorOf(afterEdit[0]).description).toBe('original text');
    expect(descriptorOf(afterEdit[0]).expressions.find((e) => e.syntax === 'hgvs.c').value).toBe(
      'NM_000458.4:c.395A>G'
    );
  });

  it('preserves an existing quick-add label/description when an edit leaves VariantReported untouched', async () => {
    const quickAddInterpretation = {
      id: 'interpretation-quick',
      progressStatus: 'IN_PROGRESS',
      diagnosis: {
        genomicInterpretations: [
          {
            subjectOrBiosampleId: 'subject-1',
            interpretationStatus: 'UNKNOWN',
            variantInterpretation: {
              variationDescriptor: {
                id: 'var:chr17-36459258-A-G',
                label: 'chr17-36459258-A-G',
                geneContext: { valueId: 'HGNC:5024', symbol: 'HNF1B' },
                moleculeContext: 'genomic',
                expressions: [{ syntax: 'vcf', value: 'chr17-36459258-A-G' }],
              },
            },
          },
        ],
      },
    };
    const wrapper = mountDetailedForm({ modelValue: [quickAddInterpretation] });

    const editBtn = wrapper.get('[data-testid="edit-variant-btn-0"]');
    await editBtn.trigger('click');

    // Only touch dbVar IDs -- never type into "Variant as reported".
    const combobox = wrapper.findAllComponents({ name: 'VCombobox' })[0];
    await combobox.vm.$emit('update:modelValue', ['dbVar:nssv1184554']);

    await saveDetailedBtn(wrapper).trigger('click');

    const emitted = wrapper.emitted('update:modelValue');
    const afterEdit = emitted[emitted.length - 1][0];

    expect(descriptorOf(afterEdit[0]).label).toBe('chr17-36459258-A-G');
    expect(descriptorOf(afterEdit[0]).xrefs).toEqual(['dbVar:nssv1184554']);
    // Earlier versions stored HNF4A's id here; an edit corrects it.
    expect(descriptorOf(afterEdit[0]).geneContext).toEqual({
      valueId: 'HGNC:11630',
      symbol: 'HNF1B',
    });
    // The quick-add's own vcf expression must survive the edit untouched.
    expect(descriptorOf(afterEdit[0]).expressions).toContainEqual({
      syntax: 'vcf',
      value: 'chr17-36459258-A-G',
    });
  });

  it.each([
    { valueId: 'HGNC:5024', symbol: 'HNF4A' },
    { valueId: 'ENSG00000275410', symbol: 'HNF1B' },
  ])('leaves the gene context $valueId / $symbol alone on an edit', async (geneContext) => {
    const interpretation = fixtureInterpretation('other');
    const variant = interpretation.diagnosis.genomicInterpretations[0].variantInterpretation;
    variant.variationDescriptor.geneContext = geneContext;
    const wrapper = mountDetailedForm({ modelValue: [interpretation] });

    await wrapper.get('[data-testid="edit-variant-btn-0"]').trigger('click');
    await saveDetailedBtn(wrapper).trigger('click');

    const emitted = wrapper.emitted('update:modelValue');
    expect(descriptorOf(emitted[emitted.length - 1][0][0]).geneContext).toEqual(geneContext);
  });
});
