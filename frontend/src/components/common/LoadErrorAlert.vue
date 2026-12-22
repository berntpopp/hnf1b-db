<!-- src/components/common/LoadErrorAlert.vue -->
<!-- Says that a request failed and offers a retry, so a failure never looks like "no data". -->
<template>
  <v-alert type="error" variant="tonal" density="compact">
    {{ message }}
    <span v-if="stale">The rows below are from the last successful load.</span>
    <template #append>
      <v-btn
        size="small"
        variant="text"
        color="error"
        prepend-icon="mdi-refresh"
        :loading="loading"
        @click="$emit('retry')"
      >
        Try again
      </v-btn>
    </template>
  </v-alert>
</template>

<script setup>
import { computed } from 'vue';
import { formatApiError } from '@/utils/apiError';

const props = defineProps({
  error: { type: Object, required: true },
  /** What failed to load, e.g. "phenopackets" */
  label: { type: String, default: 'data' },
  /** True when older rows are still on screen */
  stale: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
});

defineEmits(['retry']);

const message = computed(
  () =>
    `Could not load ${props.label}: ${formatApiError(props.error, 'request failed').replace(/\.$/, '')}.`
);
</script>
