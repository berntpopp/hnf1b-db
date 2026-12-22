/** Curator input in the legacy form must never disappear or be mislabelled. */
import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createMemoryHistory, createRouter } from 'vue-router';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';

const { apiGet } = vi.hoisted(() => ({ apiGet: vi.fn() }));
vi.mock('@/api', () => ({
  getPhenopacket: vi.fn(),
  createPhenopacket: vi.fn(),
  updatePhenopacket: vi.fn(),
  apiClient: { get: apiGet },
}));
vi.mock('@/stores/authStore', () => ({
  useAuthStore: () => ({ user: { username: 'c', role: 'curator' } }),
}));
vi.mock('@/components/PhenotypicFeaturesSection.vue', () => ({
  default: { name: 'PhenotypicFeaturesSection', template: '<div />' },
}));
vi.mock('@/components/VariantAnnotationForm.vue', () => ({
  default: {
    name: 'VariantAnnotationForm',
    emits: ['update:pending-edit'],
    template: '<div />',
  },
}));
vi.mock('@/components/curation/reports/ReportObservationWorkspace.vue', () => ({
  default: { name: 'ReportObservationWorkspace', emits: ['unavailable'], template: '<div />' },
}));

import { createPhenopacket, getPhenopacket, updatePhenopacket } from '@/api';
import PhenopacketCreateEdit from '@/views/PhenopacketCreateEdit.vue';

const reference = {
  id: 'PMID:111',
  reference: 'case_series',
  description: 'Smith et al. 2020',
};
const record = (subjectId = 'S1') => ({
  data: {
    phenopacket: {
      id: 'P1',
      subject: { id: subjectId, sex: 'MALE' },
      phenotypicFeatures: [{ type: { id: 'HP:1', label: 'x' } }],
      interpretations: [],
      metaData: { externalReferences: [{ id: 'DOI:1' }, reference] },
    },
    revision: 7,
    state: 'draft',
  },
});
const conflict = (detail) =>
  Object.assign(new Error('Conflict'), { response: { status: 409, data: { detail } } });

let wrapper;

async function open(path) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/phenopackets', component: { template: '<div />' } },
      { path: '/phenopackets/create', component: PhenopacketCreateEdit },
      { path: '/phenopackets/:phenopacket_id', component: { template: '<div />' } },
      { path: '/phenopackets/:phenopacket_id/edit', component: PhenopacketCreateEdit },
    ],
  });
  await router.push(path);
  wrapper = mount(
    { template: '<router-view />' },
    {
      attachTo: document.body,
      global: {
        plugins: [router, createVuetify({ components })],
        stubs: {
          BulkImportWorkbenchDialog: true,
          PhenotypeSuggestionDrawer: true,
          ClassificationSection: true,
          AgeSection: true,
          ProvenanceSection: true,
          CompletenessRail: true,
        },
      },
    }
  );
  const view = wrapper.findComponent(PhenopacketCreateEdit);
  return { router, view };
}

async function openEditForm() {
  const opened = await open('/phenopackets/P1/edit');
  await flushPromises();
  await opened.view.findComponent({ name: 'ReportObservationWorkspace' }).vm.$emit('unavailable');
  await flushPromises();
  return opened;
}

async function submit(view) {
  view.vm.changeReason = 'Corrected data';
  await view.vm.$nextTick();
  await view.vm.handleSubmit();
  await flushPromises();
}

const closesWithoutAsking = () =>
  window.dispatchEvent(new Event('beforeunload', { cancelable: true }));

describe('PhenopacketCreateEdit curator input', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    apiGet.mockResolvedValue({ data: { data: [] } });
    getPhenopacket.mockImplementation(async () => record());
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
  });
  afterEach(() => wrapper?.unmount());

  it('keeps an ID typed before the vocabularies arrive', async () => {
    let deliver;
    apiGet.mockImplementation(() => new Promise((resolve) => (deliver = resolve)));
    const { view } = await open('/phenopackets/create');
    await flushPromises();
    await view.find('input').setValue('CASE-1');
    apiGet.mockResolvedValue({ data: { data: [] } });
    deliver({ data: { data: [] } });
    await flushPromises();
    expect(view.vm.phenopacket.id).toBe('CASE-1');
    expect(view.vm.hasUnsavedChanges()).toBe(true);
  });

  it('keeps publication type and citation text of an untouched reference', async () => {
    updatePhenopacket.mockResolvedValue({ data: { phenopacket_id: 'P1' } });
    const { view } = await openEditForm();
    view.vm.publications.push({ pmid: '222' }, { pmid: ' 222 ' });
    await submit(view);
    const { phenopacket } = updatePhenopacket.mock.calls[0][1];
    expect(phenopacket.metaData.externalReferences).toEqual([
      { id: 'DOI:1' },
      reference,
      { id: 'PMID:222' },
    ]);
  });

  it('asks before closing the tab only while there is something to lose', async () => {
    const { view } = await openEditForm();
    expect(closesWithoutAsking()).toBe(true);
    view.vm.phenopacket.subject.sex = 'FEMALE';
    expect(closesWithoutAsking()).toBe(false);
    wrapper.unmount();
    wrapper = null;
    expect(closesWithoutAsking()).toBe(true);
  });

  it.each([
    ['a half-typed variant', (view) => (view.vm.pendingVariantEdit = true)],
    ['a change reason', (view) => (view.vm.changeReason = 'Because')],
  ])('asks before leaving with %s', async (_name, change) => {
    const { router, view } = await openEditForm();
    change(view);
    void router.push('/phenopackets');
    await vi.waitFor(() => expect(view.text()).toContain('Leave this page?'));
    expect(router.currentRoute.value.path).toBe('/phenopackets/P1/edit');
    await view.find('[data-action="confirm-leave"]').trigger('click');
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/phenopackets'));
  });

  it('asks before replacing the form with another record', async () => {
    const { router, view } = await openEditForm();
    view.vm.phenopacket.subject.sex = 'FEMALE';
    void router.push('/phenopackets/P2/edit');
    await vi.waitFor(() => expect(view.vm.showUnsavedDialog).toBe(true));
    expect(router.currentRoute.value.path).toBe('/phenopackets/P1/edit');
  });

  it('is read-only while saving', async () => {
    let fail;
    updatePhenopacket.mockImplementation(() => new Promise((_, reject) => (fail = reject)));
    const { view } = await openEditForm();
    expect(view.find('form').attributes()).not.toHaveProperty('inert');
    const saving = submit(view);
    await flushPromises();
    expect(view.find('form').attributes()).toHaveProperty('inert');
    fail(new Error('offline'));
    await saving;
    expect(view.find('form').attributes()).not.toHaveProperty('inert');
  });

  it('offers a reload after a concurrent edit and asks before discarding the form', async () => {
    updatePhenopacket.mockRejectedValue(
      conflict({ code: 'revision_mismatch', message: 'Expected revision 7, found 8' })
    );
    const { view } = await openEditForm();
    view.vm.phenopacket.subject.id = 'MINE';
    await submit(view);
    expect(view.text()).toContain('found 8');

    getPhenopacket.mockResolvedValue(record('THEIRS'));
    await view.find('[data-action="reload-latest"]').trigger('click');
    expect(view.vm.phenopacket.subject.id).toBe('MINE');
    expect(view.text()).toContain('Loading the latest version replaces them');
    await view.find('[data-action="confirm-leave"]').trigger('click');
    await flushPromises();
    expect(view.vm.phenopacket.subject.id).toBe('THEIRS');
  });

  it('keeps the form when loading the latest version fails', async () => {
    updatePhenopacket.mockRejectedValue(conflict({ code: 'revision_mismatch', message: 'm' }));
    const { view } = await openEditForm();
    view.vm.phenopacket.subject.id = 'MINE';
    await submit(view);
    getPhenopacket.mockRejectedValue(new Error('offline'));
    view.vm.reloadLatest();
    view.vm.confirmLeave();
    await flushPromises();
    expect(view.find('form').exists()).toBe(true);
    expect(view.vm.phenopacket.subject.id).toBe('MINE');
    expect(view.text()).toContain('Failed to load phenopacket: offline');
  });

  it.each([
    [{ code: 'invalid_transition', message: 'Record is archived' }, 'Record is archived'],
    ["Phenopacket with ID 'P1' already exists", 'already exists'],
  ])('shows the reason of a 409 that is not a concurrent edit', async (detail, text) => {
    updatePhenopacket.mockRejectedValue(conflict(detail));
    const { view } = await openEditForm();
    await submit(view);
    expect(view.text()).toContain(text);
    expect(view.text()).not.toMatch(/another user|Concurrent edit/);
    expect(view.find('[data-action="reload-latest"]').exists()).toBe(false);
  });

  it('shows the clone template only once it is loaded', async () => {
    let deliver;
    getPhenopacket.mockImplementation(() => new Promise((resolve) => (deliver = resolve)));
    const { view } = await open('/phenopackets/create?cloneFrom=P1');
    await flushPromises();
    expect(view.find('form').exists()).toBe(false);
    deliver(record());
    await flushPromises();
    expect(view.find('form').exists()).toBe(true);
    expect(view.vm.hasUnsavedChanges()).toBe(false);
    expect(createPhenopacket).not.toHaveBeenCalled();
  });
});
