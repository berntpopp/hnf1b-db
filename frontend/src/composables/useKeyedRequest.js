import { ref, watch } from 'vue';

/**
 * Load data that belongs to a set of parameters, and never show data for others.
 *
 * - Only the latest request may write its result, so a slow response cannot
 *   replace the data of a selection made after it.
 * - If the parameters change while `active` is false (another tab is open), the
 *   data is dropped and loaded again on the next activation.
 * - A request for parameters that are already loaded or loading is skipped.
 *
 * @template T
 * @param {Object} options
 * @param {import('vue').Ref<string>} options.key - Identifies the parameters
 * @param {import('vue').Ref<boolean>} options.active - Whether to load on change
 * @param {() => Promise<T>} options.load - Request for the current parameters
 * @returns {{
 *   data: import('vue').Ref<T|null>,
 *   loading: import('vue').Ref<boolean>,
 *   error: import('vue').Ref<Error|null>,
 *   ensure: () => Promise<void>,
 * }} `ensure` loads unless the current parameters are loaded or loading
 */
export function useKeyedRequest({ key, active, load }) {
  const data = ref(null);
  const loading = ref(false);
  const error = ref(null);
  let requestedKey = null;
  let latest = 0;

  function reset() {
    latest += 1; // disowns a request still in flight
    requestedKey = null;
    data.value = null;
    loading.value = false;
    error.value = null;
  }

  async function ensure() {
    if (requestedKey === key.value && !error.value) return;
    const request = ++latest;
    requestedKey = key.value;
    loading.value = true;
    error.value = null;
    try {
      const result = await load();
      if (request === latest) data.value = result;
    } catch (cause) {
      if (request === latest) {
        data.value = null;
        error.value = cause;
      }
    } finally {
      if (request === latest) loading.value = false;
    }
  }

  watch(
    [key, active],
    () => {
      if (active.value) ensure();
      else if (requestedKey !== null && requestedKey !== key.value) reset();
    },
    { immediate: true }
  );

  return { data, loading, error, ensure };
}
