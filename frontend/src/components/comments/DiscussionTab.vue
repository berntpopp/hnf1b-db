<!-- src/components/comments/DiscussionTab.vue -->
<template>
  <div class="discussion-tab">
    <CommentComposer
      ref="composer"
      :editing-comment="editingComment"
      :submitting="submitting"
      :inert="submitting || undefined"
      @submit="onSubmit"
      @cancel="editingComment = null"
    />
    <v-alert
      v-if="actionError"
      type="error"
      variant="tonal"
      density="compact"
      closable
      class="mt-3"
      @click:close="actionError = ''"
    >
      {{ actionError }}
    </v-alert>
    <v-divider class="my-4" />
    <CommentList
      :comments="comments"
      :loading="loading"
      :current-user-id="authStore.user.id"
      :current-user-role="authStore.user.role"
      @edit="onEdit"
      @toggle-resolve="onToggleResolve"
      @delete="onDelete"
    />
    <LoadErrorAlert
      v-if="error"
      :error="error"
      label="comments"
      :loading="loading"
      @retry="comments.length ? loadMore() : load()"
    />
    <v-btn v-else-if="hasMore" variant="tonal" :loading="loading" @click="loadMore">
      Load more comments
    </v-btn>
  </div>
</template>

<script setup>
import { ref, onMounted, toRef, watch } from 'vue';
import { useAuthStore } from '@/stores/authStore';
import { useComments } from '@/composables/useComments';
import LoadErrorAlert from '@/components/common/LoadErrorAlert.vue';
import { formatApiError } from '@/utils/apiError';
import CommentComposer from './CommentComposer.vue';
import CommentList from './CommentList.vue';

// recordType defaults to 'phenopacket' for the existing PagePhenopacket
// caller, but is exposed as a prop so the component can be reused for
// any record type the backend exposes via /api/v2/comments
// (Copilot PR #254 review, DiscussionTab.vue:47).
const props = defineProps({
  recordId: { type: String, required: true },
  recordType: { type: String, default: 'phenopacket' },
});

const authStore = useAuthStore();
const recordIdRef = toRef(props, 'recordId');

const {
  comments,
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
} = useComments(props.recordType, recordIdRef);

const composer = ref(null);
const editingComment = ref(null);
const submitting = ref(false);
const actionError = ref('');

/** Run a write and show why it failed. Resolves to whether it succeeded. */
const attempt = async (action, failureMessage) => {
  actionError.value = '';
  try {
    await action();
    return true;
  } catch (e) {
    actionError.value = `${failureMessage}: ${formatApiError(e, 'request failed')}`;
    window.logService?.error('Comment action failed', { action: failureMessage, error: e.message });
    return false;
  }
};

const onEdit = (c) => {
  editingComment.value = c;
};

const onSubmit = async ({ bodyMarkdown, mentionUserIds }) => {
  submitting.value = true;
  try {
    if (editingComment.value) {
      const { id } = editingComment.value;
      const saved = await attempt(
        () => edit(id, bodyMarkdown, mentionUserIds),
        'The comment could not be saved'
      );
      if (saved) editingComment.value = null;
    } else {
      const posted = await attempt(
        () => post(bodyMarkdown, mentionUserIds),
        'The comment could not be posted'
      );
      // Only now: a failed post must leave the text for another try.
      if (posted) composer.value?.clear();
    }
  } finally {
    submitting.value = false;
  }
};

const onToggleResolve = (c) =>
  attempt(
    () => (c.resolved_at ? unresolve(c.id) : resolve(c.id)),
    'The comment status could not be changed'
  );

const onDelete = async (c) => {
  if (!window.confirm('Delete this comment?')) return;
  await attempt(() => remove(c.id), 'The comment could not be deleted');
};

// Guard: only call load() when recordId is truthy so that mounting the
// component before phenopacketMeta arrives (discussionRecordId === '')
// does not fire a malformed API request.
const safeLoad = () => {
  if (recordIdRef.value) load();
};
onMounted(safeLoad);
watch(recordIdRef, () => {
  editingComment.value = null;
  actionError.value = '';
  safeLoad();
});
</script>

<style scoped>
.discussion-tab {
  padding: 16px;
}
</style>
