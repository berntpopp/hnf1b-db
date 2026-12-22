// src/composables/useComments.js — D.2 discussion tab state for one record.
import { ref, computed, onScopeDispose } from 'vue';
import {
  listComments,
  createComment,
  updateComment,
  resolveComment,
  unresolveComment,
  deleteComment,
} from '@/api/domain/comments';
import { createLatestRequest } from '@/utils/latestRequest';

const PAGE_SIZE = 50;

/**
 * Comments composable for a single record, oldest comment first.
 *
 * @param {string} recordType - e.g. "phenopacket"
 * @param {import('vue').Ref<string>} recordId - Reactive record UUID string.
 * @returns {Object} { comments, total, loading, error, hasMore, load, loadMore, post, edit, resolve, unresolve, remove }
 */
export function useComments(recordType, recordId) {
  const comments = ref([]);
  const total = ref(0);
  const loading = ref(false);
  const error = ref(null);
  const hasMore = computed(() => comments.value.length < total.value);
  const latest = createLatestRequest();

  async function fetchPage(page) {
    const isCurrent = latest.begin();
    loading.value = true;
    error.value = null;
    try {
      const { data } = await listComments({
        recordType,
        recordId: recordId.value,
        page,
        size: PAGE_SIZE,
      });
      if (!isCurrent()) return;

      // Merged by id: a comment posted or deleted here shifts the server's pages.
      const byId = new Map(
        [...comments.value, ...data.data].map((comment) => [comment.id, comment])
      );
      comments.value = [...byId.values()].sort(
        (a, b) => Date.parse(a.created_at) - Date.parse(b.created_at)
      );
      total.value = data.meta.total;
    } catch (e) {
      if (!isCurrent()) return;
      error.value = e;
      window.logService?.error?.('comments.load failed', {
        recordId: recordId.value,
        error: e.message,
      });
    } finally {
      if (isCurrent()) loading.value = false;
    }
  }

  /** Start over with the first page of the current record. */
  const load = () => {
    comments.value = [];
    total.value = 0;
    return fetchPage(1);
  };

  const loadMore = () => fetchPage(Math.floor(comments.value.length / PAGE_SIZE) + 1);

  const post = async (bodyMarkdown, mentionUserIds = []) => {
    const { data } = await createComment({
      recordType,
      recordId: recordId.value,
      bodyMarkdown,
      mentionUserIds,
    });
    comments.value.push(data);
    total.value += 1;
    return data;
  };

  const edit = async (id, bodyMarkdown, mentionUserIds = []) => {
    const { data } = await updateComment(id, { bodyMarkdown, mentionUserIds });
    const i = comments.value.findIndex((c) => c.id === id);
    if (i !== -1) comments.value[i] = data;
    return data;
  };

  const resolve = async (id) => {
    const { data } = await resolveComment(id);
    const i = comments.value.findIndex((c) => c.id === id);
    if (i !== -1) comments.value[i] = data;
  };

  const unresolve = async (id) => {
    const { data } = await unresolveComment(id);
    const i = comments.value.findIndex((c) => c.id === id);
    if (i !== -1) comments.value[i] = data;
  };

  const remove = async (id) => {
    await deleteComment(id);
    comments.value = comments.value.filter((c) => c.id !== id);
    total.value = Math.max(0, total.value - 1);
  };

  onScopeDispose(() => latest.invalidate());

  return {
    comments,
    total,
    loading,
    error,
    hasMore,
    load,
    loadMore,
    post,
    edit,
    resolve,
    unresolve,
    remove,
  };
}
