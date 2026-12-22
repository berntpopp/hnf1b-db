import { describe, it, expect, vi } from 'vitest';
import { defineComponent, h, nextTick, ref } from 'vue';
import { mount } from '@vue/test-utils';
import { useResponsiveChartWidth } from '@/composables/useResponsiveChartWidth';

describe('useResponsiveChartWidth', () => {
  it('measures a container that only appears after mount, and lets go of it again', async () => {
    const observe = vi.fn();
    const disconnect = vi.fn();
    globalThis.ResizeObserver = class {
      observe(el) {
        observe(el);
      }
      disconnect() {
        disconnect();
      }
    };
    const visible = ref(false);
    let size;
    mount(
      defineComponent({
        setup() {
          const container = ref(null);
          size = useResponsiveChartWidth(container, { maxWidth: 1200 });
          return () => (visible.value ? h('div', { ref: container, class: 'late' }) : null);
        },
      })
    );
    expect(observe).not.toHaveBeenCalled();

    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(360);
    visible.value = true;
    await nextTick();
    expect(observe).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(size.width.value).toBe(360));

    visible.value = false;
    await nextTick();
    expect(disconnect).toHaveBeenCalled();
  });
});
