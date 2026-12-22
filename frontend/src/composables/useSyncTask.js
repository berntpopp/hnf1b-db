/**
 * Composable for managing async sync-task polling state machines.
 *
 * Encapsulates the common pattern of: start a background sync task,
 * poll for status until it reaches a terminal state, then clean up.
 * The next poll is scheduled only after the previous one was answered, and
 * polling ends on component unmount.
 *
 * @param {Object} options
 * @param {Function} options.startFn - Async function that kicks off the sync task.
 *   Receives any args passed to start(). Must return { data: { task_id, status, items_to_process, ... } }.
 * @param {Function} options.statusFn - Async function that polls task status.
 *   Receives the task_id. Must return { data: { task_id, status, progress, processed, total, errors, ... } }.
 * @param {Function} [options.onComplete] - Called with the task when it ends as 'completed' or
 *   'completed_with_errors'.
 * @param {Function} [options.onError] - Called with an error detail string on failure.
 * @param {number} [options.pollIntervalMs=2000] - Milliseconds between status polls.
 * @param {number} [options.maxFailedPolls=5] - Consecutive failed polls before giving up.
 * @param {number} [options.clearTaskAfterMs=5000] - Milliseconds before clearing the task ref after terminal state.
 * @returns {{ task: Ref, inProgress: Ref<boolean>, start: Function, stop: Function }}
 *
 * @example
 * const { task, inProgress, start, stop } = useSyncTask({
 *   startFn: (force) => API.startPublicationSync(force),
 *   statusFn: (taskId) => API.getPublicationSyncStatus(taskId),
 *   onComplete: () => fetchStatus(),
 *   onError: (detail) => { error.value = detail; },
 * });
 */

import { ref, onUnmounted } from 'vue';

import { formatApiError } from '@/utils/apiError';

const FINISHED = ['completed', 'completed_with_errors'];

export function useSyncTask({
  startFn,
  statusFn,
  onComplete = () => {},
  onError = () => {},
  pollIntervalMs = 2000,
  maxFailedPolls = 5,
  clearTaskAfterMs = 5000,
}) {
  const task = ref(null);
  const inProgress = ref(false);
  let timer = null;
  let failedPolls = 0;
  // Counts starts and stops, so an answer that arrives after either is ignored.
  let run = 0;

  function finish() {
    inProgress.value = false;
    timer = setTimeout(() => {
      task.value = null;
    }, clearTaskAfterMs);
  }

  function schedulePoll(thisRun) {
    timer = setTimeout(() => poll(thisRun), pollIntervalMs);
  }

  async function poll(thisRun) {
    let data;
    try {
      ({ data } = await statusFn(task.value?.task_id));
    } catch (err) {
      if (thisRun !== run) return;
      failedPolls += 1;
      window.logService?.error('useSyncTask poll failed', { error: err.message, failedPolls });
      if (failedPolls < maxFailedPolls) {
        schedulePoll(thisRun);
        return;
      }
      finish();
      onError(
        `Lost track of the sync, which may still be running: ${formatApiError(err, 'status unavailable')}`
      );
      return;
    }
    if (thisRun !== run) return;

    failedPolls = 0;
    task.value = data;
    if (FINISHED.includes(data.status)) {
      finish();
      onComplete(data);
    } else if (data.status === 'failed') {
      finish();
      onError(data.message || 'sync task failed');
    } else {
      schedulePoll(thisRun);
    }
  }

  async function start(...startArgs) {
    stop();
    const thisRun = run;
    inProgress.value = true;
    try {
      const { data } = await startFn(...startArgs);
      if (thisRun !== run) return;
      if (FINISHED.includes(data.status)) {
        inProgress.value = false;
        task.value = null;
        onComplete(data);
        return;
      }
      task.value = {
        task_id: data.task_id,
        status: data.status,
        progress: 0,
        processed: 0,
        total: data.items_to_process,
        errors: 0,
      };
      failedPolls = 0;
      schedulePoll(thisRun);
    } catch (err) {
      if (thisRun !== run) return;
      inProgress.value = false;
      const detail = formatApiError(err, 'sync failed');
      window.logService?.error('useSyncTask start failed', { error: detail });
      onError(detail);
    }
  }

  function stop() {
    run += 1;
    clearTimeout(timer);
    inProgress.value = false;
  }

  onUnmounted(stop);

  return { task, inProgress, start, stop };
}
