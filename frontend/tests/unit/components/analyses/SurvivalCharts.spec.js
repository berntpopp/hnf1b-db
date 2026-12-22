import { describe, it, expect } from 'vitest';
import { mount } from '@vue/test-utils';
import KaplanMeierChart from '@/components/analyses/KaplanMeierChart.vue';
import SurvivalDataPanels from '@/components/analyses/SurvivalDataPanels.vue';

const point = (time, atRisk, survival, events = 0, censored = 0) => ({
  time,
  at_risk: atRisk,
  survival_probability: survival,
  events,
  censored,
});

// Four people: event at 10 and 30, censored at 20 and 40.
const CNV = {
  name: 'CNV',
  n: 4,
  events: 2,
  survival_data: [
    point(0, 4, 1),
    point(10, 4, 0.75, 1),
    point(20, 3, 0.75, 0, 1),
    point(30, 2, 0.375, 1),
    point(40, 1, 0.375, 0, 1),
  ],
};

const survivalData = (overrides = {}) => ({
  comparison_type: 'variant_type',
  endpoint: 'CKD Stage 3+',
  groups: [CNV],
  statistical_tests: [],
  ...overrides,
});

const mountKm = (data) =>
  mount(KaplanMeierChart, {
    props: { survivalData: data },
    global: { stubs: { ChartExportMenu: true } },
  });

describe('KaplanMeierChart', () => {
  it('says that ages are ages at onset or at report', () => {
    expect(mountKm(survivalData()).element.querySelector('svg').textContent).toContain(
      'Age at onset or at report (years)'
    );
  });

  it('names the last encounter as the time axis for the current-age endpoint', () => {
    const data = survivalData({
      metadata: { time_axis: 'Age at last clinical encounter (timeAtLastEncounter)' },
    });
    expect(mountKm(data).element.querySelector('svg').textContent).toContain(
      'Age at last clinical encounter (years)'
    );
  });

  it('shows how many people were left out, including groups without a curve', () => {
    const wrapper = mountKm(
      survivalData({
        metadata: {
          excluded_by_group: {
            CNV: { excluded_unknown_onset: 3, excluded_unknown_age: 0 },
            Truncating: { excluded_unknown_onset: 2, excluded_unknown_age: 1 },
          },
        },
      })
    );
    const notes = wrapper.findAll('.chart-note').map((n) => n.text());
    expect(notes).toHaveLength(2);
    expect(notes[0]).toContain('CNV: 3, Truncating: 2');
    expect(notes[1]).toContain('Truncating: 1');
  });

  it('reads per-group counts and tolerates their absence', () => {
    const counted = mountKm(survivalData({ groups: [{ ...CNV, excluded_unknown_onset: 5 }] }));
    expect(counted.find('.chart-note').text()).toContain('CNV: 5');
    expect(mountKm(survivalData()).find('.chart-note').exists()).toBe(false);
  });
});

describe('SurvivalDataPanels number at risk', () => {
  const panel = (data) =>
    mount(SurvivalDataPanels, { props: { survivalData: data }, shallow: true }).vm;

  it('counts people whose time has not come yet', () => {
    const vm = panel(survivalData());
    expect([0, 5, 10, 15, 20, 25, 30, 35, 40, 41].map((t) => vm.getAtRiskCount(CNV, t))).toEqual([
      4, 4, 4, 3, 3, 2, 2, 1, 1, 0,
    ]);
  });

  it('ends when every time is 0', () => {
    const atBirth = { ...CNV, survival_data: [point(0, 2, 1), point(0, 2, 0.5, 1, 1)] };
    expect(panel(survivalData({ groups: [atBirth] })).riskTableTimePoints).toEqual([0]);
  });
});
