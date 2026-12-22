import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';

vi.mock('@/api', () => ({ default: { getPhenotypeTimeline: vi.fn() } }));

import API from '@/api';
import PhenotypeTimeline from '@/components/timeline/PhenotypeTimeline.vue';

describe('PhenotypeTimeline', () => {
  beforeEach(() => {
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
  });

  it('orders the onset groups by time of life, whatever stage the label names', async () => {
    const inOrder = [
      'Embryonal onset',
      'Congenital onset',
      'Neonatal onset',
      'Infantile onset',
      'Childhood onset',
      'Adolescent onset',
      'Middle age onset',
      'Late onset',
    ];
    API.getPhenotypeTimeline.mockResolvedValue({
      data: {
        features: [
          { hpo_id: 'HP:0000003', label: 'Unspecified', excluded: false },
          ...[...inOrder].reverse().map((onset_label) => ({
            hpo_id: 'HP:0000107',
            label: 'Renal cyst',
            onset_label,
            excluded: false,
          })),
        ],
      },
    });
    const wrapper = mount(PhenotypeTimeline, {
      props: { phenopacketId: 'P1' },
      global: { plugins: [createVuetify({ components })] },
    });
    await flushPromises();
    const headers = wrapper.findAll('.text-subtitle-2').map((el) => el.text());
    expect(headers.map((text) => text.replace(/ *1 feature$/, ''))).toEqual([
      ...inOrder,
      'Unknown onset',
    ]);
  });
});
