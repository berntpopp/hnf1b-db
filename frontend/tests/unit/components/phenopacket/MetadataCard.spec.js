import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';

vi.mock('@/api', () => ({ getPublicationMetadata: vi.fn() }));

import { getPublicationMetadata } from '@/api';
import MetadataCard from '@/components/phenopacket/MetadataCard.vue';

describe('MetadataCard publication years', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.stubGlobal('fetch', vi.fn());
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
  });
  afterEach(() => vi.unstubAllGlobals());

  it('come from our backend, once the panel is opened, never from a third party', async () => {
    getPublicationMetadata.mockImplementation(async (pmid) => {
      if (pmid === '2') throw new Error('unknown');
      return { data: { year: 2019 } };
    });
    const externalReferences = [{ id: 'PMID:1' }, { id: 'PMID:2' }, { id: 'DOI:3' }];
    const wrapper = mount(MetadataCard, {
      props: { metaData: { externalReferences } },
      global: { plugins: [createVuetify({ components })] },
    });
    await flushPromises();
    expect(getPublicationMetadata).not.toHaveBeenCalled();

    await wrapper.find('.v-expansion-panel-title').trigger('click');
    await flushPromises();
    expect(getPublicationMetadata.mock.calls).toEqual([['1'], ['2']]);
    expect(wrapper.text()).toContain('(2019)');
    expect(wrapper.text()).toContain('PMID:2');

    await wrapper.find('.v-expansion-panel-title').trigger('click');
    await wrapper.find('.v-expansion-panel-title').trigger('click');
    expect(getPublicationMetadata).toHaveBeenCalledTimes(2);
    expect(fetch).not.toHaveBeenCalled();
  });
});
