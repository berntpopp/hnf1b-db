import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import AppTableToolbar from '@/components/common/AppTableToolbar.vue';

describe('AppTableToolbar search', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const mountToolbar = (searchQuery) =>
    mount(AppTableToolbar, {
      props: { searchQuery },
      global: { plugins: [createVuetify({ components })] },
    });
  const typeInto = (wrapper, text) =>
    wrapper.findComponent({ name: 'VTextField' }).vm.$emit('update:modelValue', text);

  it('does not search for text that was cleared before the debounce ended', async () => {
    const wrapper = mountToolbar('');
    typeInto(wrapper, 'renal');
    wrapper.findComponent({ name: 'VTextField' }).vm.$emit('click:clear');
    await vi.advanceTimersByTimeAsync(1000);
    expect(wrapper.emitted('search')).toBeUndefined();
    expect(wrapper.emitted('clear-search')).toHaveLength(1);
  });

  it('searches once when Enter is pressed during the debounce', async () => {
    const wrapper = mountToolbar('renal');
    typeInto(wrapper, 'renal');
    await wrapper.find('input').trigger('keyup.enter');
    await vi.advanceTimersByTimeAsync(1000);
    expect(wrapper.emitted('search')).toEqual([['renal']]);
  });
});
