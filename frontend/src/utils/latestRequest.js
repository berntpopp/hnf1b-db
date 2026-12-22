/**
 * Guard against late responses: only the most recently started request may
 * write its result.
 *
 * @returns {{ begin: () => () => boolean, invalidate: () => void }}
 *   `begin()` starts a request and returns `isCurrent()`, which turns false as
 *   soon as a newer request begins or `invalidate()` is called.
 *
 * @example
 * const latest = createLatestRequest();
 * async function load() {
 *   const isCurrent = latest.begin();
 *   const response = await fetchSomething();
 *   if (!isCurrent()) return;
 *   items.value = response.data;
 * }
 */
export function createLatestRequest() {
  let current = 0;

  return {
    begin() {
      const token = ++current;
      return () => token === current;
    },
    invalidate() {
      current += 1;
    },
  };
}
