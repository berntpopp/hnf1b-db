import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';

const { clear } = vi.hoisted(() => ({ clear: vi.fn() }));
vi.mock('@/api/domain/comments', () => ({
  listComments: vi.fn(),
  createComment: vi.fn(),
  updateComment: vi.fn(),
  resolveComment: vi.fn(),
  unresolveComment: vi.fn(),
  deleteComment: vi.fn(),
}));
vi.mock('@/stores/authStore', () => ({
  useAuthStore: () => ({ user: { id: 1, role: 'curator' } }),
}));
vi.mock('@/components/comments/CommentComposer.vue', () => ({
  default: {
    name: 'CommentComposer',
    props: ['editingComment', 'submitting'],
    emits: ['submit', 'cancel'],
    methods: { clear },
    template: '<div />',
  },
}));

import * as api from '@/api/domain/comments';
import DiscussionTab from '@/components/comments/DiscussionTab.vue';

const comment = (n) => ({
  id: n,
  body_markdown: `Comment ${n}`,
  created_at: new Date(2026, 0, 1, 0, n).toISOString(),
  resolved_at: null,
});
const page = (from, to, total) => ({
  data: {
    data: Array.from({ length: to - from + 1 }, (_, i) => comment(from + i)),
    meta: { total },
  },
});

async function mountTab() {
  const wrapper = mount(DiscussionTab, {
    props: { recordId: 'record-1' },
    global: { plugins: [createVuetify({ components })], stubs: { CommentItem: true } },
  });
  await flushPromises();
  return {
    wrapper,
    composer: wrapper.findComponent({ name: 'CommentComposer' }),
    ids: () =>
      wrapper
        .findComponent({ name: 'CommentList' })
        .props('comments')
        .map((c) => c.id),
  };
}

describe('DiscussionTab', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    api.listComments.mockResolvedValue(page(1, 2, 2));
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
  });

  it('clears the composer after a comment was stored', async () => {
    api.createComment.mockResolvedValue({ data: comment(3) });
    const { composer, ids } = await mountTab();
    composer.vm.$emit('submit', { bodyMarkdown: 'Hi', mentionUserIds: [] });
    expect(clear).not.toHaveBeenCalled();
    await flushPromises();
    expect(clear).toHaveBeenCalledTimes(1);
    expect(ids()).toEqual([1, 2, 3]);
  });

  it('keeps the text and says why when posting fails', async () => {
    api.createComment.mockRejectedValue({
      message: 'failed',
      response: { status: 422, data: { detail: 'Mentioned user is inactive' } },
    });
    const { wrapper, composer } = await mountTab();
    composer.vm.$emit('submit', { bodyMarkdown: 'Hi', mentionUserIds: [] });
    await flushPromises();
    expect(clear).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain('could not be posted: Mentioned user is inactive');
    expect(composer.props('submitting')).toBe(false);
  });

  it('loads comments beyond the first 50 without duplicates', async () => {
    api.listComments.mockResolvedValueOnce(page(1, 50, 60));
    const { wrapper, composer, ids } = await mountTab();
    api.createComment.mockResolvedValue({ data: comment(61) });
    composer.vm.$emit('submit', { bodyMarkdown: 'New', mentionUserIds: [] });
    await flushPromises();

    api.listComments.mockResolvedValueOnce(page(51, 61, 61));
    const more = wrapper.findAll('button').find((b) => b.text() === 'Load more comments');
    await more.trigger('click');
    await flushPromises();
    expect(api.listComments.mock.lastCall[0].page).toBe(2);
    expect(ids()).toEqual(Array.from({ length: 61 }, (_, i) => i + 1));
    expect(wrapper.text()).not.toContain('Load more comments');
  });

  it('shows a failed load with a retry', async () => {
    api.listComments.mockRejectedValueOnce(new Error('offline'));
    const { wrapper, ids } = await mountTab();
    expect(wrapper.text()).toContain('Could not load comments');
    await wrapper.findComponent({ name: 'LoadErrorAlert' }).vm.$emit('retry');
    await flushPromises();
    expect(ids()).toEqual([1, 2]);
  });

  it('never shows comments of the previous record', async () => {
    let deliverOld;
    api.listComments.mockImplementationOnce(() => new Promise((r) => (deliverOld = r)));
    const { wrapper, ids } = await mountTab();
    api.listComments.mockResolvedValueOnce(page(7, 7, 1));
    await wrapper.setProps({ recordId: 'record-2' });
    await flushPromises();
    deliverOld(page(1, 2, 2));
    await flushPromises();
    expect(ids()).toEqual([7]);
  });
});
