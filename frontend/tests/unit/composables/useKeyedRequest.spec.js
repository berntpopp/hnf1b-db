import { describe, it, expect, vi } from 'vitest';
import { effectScope, nextTick, ref } from 'vue';
import { flushPromises } from '@vue/test-utils';
import { useKeyedRequest } from '@/composables/useKeyedRequest';

function setup({ key = 'a', active = true } = {}) {
  const keyRef = ref(key);
  const activeRef = ref(active);
  const pending = [];
  const load = vi.fn(() => {
    const request = { key: keyRef.value };
    const promise = new Promise((resolve, reject) => Object.assign(request, { resolve, reject }));
    pending.push(request);
    return promise;
  });
  const request = effectScope().run(() =>
    useKeyedRequest({ key: keyRef, active: activeRef, load })
  );
  return { key: keyRef, active: activeRef, pending, load, request };
}

describe('useKeyedRequest', () => {
  it('ignores a slow response for a selection made earlier', async () => {
    const { key, pending, request } = setup();
    key.value = 'b';
    await nextTick();
    pending[1].resolve('data b');
    await flushPromises();
    pending[0].resolve('data a');
    await flushPromises();
    expect(request.data.value).toBe('data b');
    expect(request.loading.value).toBe(false);
  });

  it('ignores a late failure of an earlier request', async () => {
    const { key, pending, request } = setup();
    key.value = 'b';
    await nextTick();
    pending[0].reject(new Error('late'));
    await flushPromises();
    expect(request.error.value).toBeNull();
    expect(request.loading.value).toBe(true);
  });

  it('drops data when the key changes while inactive and reloads on activation', async () => {
    const { key, active, pending, load, request } = setup();
    pending[0].resolve('data a');
    await flushPromises();
    active.value = false;
    key.value = 'b';
    await nextTick();
    expect(request.data.value).toBeNull();
    expect(load).toHaveBeenCalledTimes(1);
    active.value = true;
    await nextTick();
    expect(load).toHaveBeenCalledTimes(2);
    expect(pending[1].key).toBe('b');
  });

  it('does not reload data that still matches', async () => {
    const { active, pending, load, request } = setup();
    pending[0].resolve('data a');
    await flushPromises();
    active.value = false;
    await nextTick();
    active.value = true;
    await nextTick();
    await request.ensure();
    expect(load).toHaveBeenCalledTimes(1);
    expect(request.data.value).toBe('data a');
  });

  it('clears the error once a later request succeeds', async () => {
    const { key, pending, request } = setup();
    pending[0].reject(new Error('down'));
    await flushPromises();
    expect(request.error.value?.message).toBe('down');
    key.value = 'b';
    await nextTick();
    pending[1].resolve('ok');
    await flushPromises();
    expect(request.error.value).toBeNull();
    expect(request.data.value).toBe('ok');
  });

  it('retries the same key after a failure', async () => {
    const { pending, load, request } = setup();
    pending[0].reject(new Error('down'));
    await flushPromises();
    request.ensure();
    expect(load).toHaveBeenCalledTimes(2);
  });
});
