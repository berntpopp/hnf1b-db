import { onBeforeUnmount, onMounted } from 'vue';

/**
 * Let the browser ask before the tab closes or reloads while input would be
 * lost. Leaving within the app is the route guard's job.
 *
 * @param {() => boolean} hasUnsavedInput - Evaluated when the tab closes
 */
export function useBeforeUnload(hasUnsavedInput) {
  function onBeforeUnload(event) {
    if (!hasUnsavedInput()) return;
    event.preventDefault();
    // Older browsers show the prompt only when a value is set.
    event.returnValue = true;
  }

  onMounted(() => window.addEventListener('beforeunload', onBeforeUnload));
  onBeforeUnmount(() => window.removeEventListener('beforeunload', onBeforeUnload));
}
