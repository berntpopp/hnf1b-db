import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils';

const { ngl } = vi.hoisted(() => ({ ngl: { stages: [], load: null, textColor: null } }));

vi.mock('ngl', () => {
  class Stage {
    constructor() {
      this.lines = 0;
      this.disposed = false;
      ngl.stages.push(this);
    }
    loadFile() {
      return ngl.load();
    }
    addComponentFromObject() {
      this.lines++;
      return { addRepresentation() {} };
    }
    removeComponent() {
      this.lines--;
    }
    dispose() {
      this.disposed = true;
    }
    handleResize() {}
    autoView() {}
    setParameters() {}
  }
  class Shape {
    addCylinder() {}
    addText(position, color) {
      ngl.textColor = color;
    }
  }
  return { Stage, Shape, Selection: class {} };
});

vi.mock('@/utils/dnaDistanceCalculator', () => ({
  DNADistanceCalculator: class {
    initialize() {}
    calculateResidueToHelixDistance(position) {
      return { distance: position };
    }
    getDistanceLineCoordinates() {
      const point = { x: 0, y: 0, z: 0 };
      return { start: point, end: point, color: '#ff0000', distanceFormatted: '1.0' };
    }
  },
  STRUCTURE_START: 90,
  STRUCTURE_END: 308,
}));

import StructureViewer from '@/components/gene/protein-structure/StructureViewer.vue';

const structure = () => ({
  addRepresentation: vi.fn(() => ({})),
  removeRepresentation: vi.fn(),
  removeAllRepresentations: vi.fn(),
  autoView: vi.fn(),
  structure: { eachAtom: vi.fn() },
});
const at = (position) => ({ variant_id: `P${position}`, protein: `p.Arg${position}Cys` });

enableAutoUnmount(afterEach);

describe('StructureViewer', () => {
  beforeEach(() => {
    window.logService = { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() };
    ngl.stages.length = 0;
    ngl.load = async () => structure();
  });

  const mountLoaded = async (props) => {
    const wrapper = mount(StructureViewer, { props });
    await vi.waitFor(() => expect(wrapper.emitted('loaded')).toBeTruthy());
    await flushPromises();
    return wrapper;
  };

  it('adds distances for variants that arrive after the structure', async () => {
    const wrapper = await mountLoaded({ showAllVariants: true, variants: [at(100)] });
    const cachedIds = () => Object.keys(wrapper.emitted('distances-calculated').at(-1)[0]);
    expect(cachedIds()).toEqual(['P100']);
    await wrapper.setProps({ variants: [at(100), at(240)] });
    expect(cachedIds()).toEqual(['P100', 'P240']);
  });

  it('keeps the distance line when the drawing style changes', async () => {
    const wrapper = await mountLoaded({
      variants: [at(100)],
      activeVariant: at(100),
      activeVariantAAPosition: 100,
      activeVariantInStructure: true,
    });
    const [stage] = ngl.stages;
    await wrapper.setProps({ showDistanceLine: true });
    expect(stage.lines).toBe(1);
    expect(ngl.textColor).toHaveLength(3);
    expect(ngl.textColor.every(Number.isFinite)).toBe(true); // '#fff' has three digits
    await wrapper.setProps({ colorByDomain: true });
    await wrapper.setProps({ representation: 'surface' });
    await wrapper.setProps({ showDNA: false });
    expect(stage.lines).toBe(1);
    await wrapper.setProps({ showDistanceLine: false });
    expect(stage.lines).toBe(0);
  });

  it('creates no stage when it is closed before NGL has loaded', async () => {
    const wrapper = mount(StructureViewer);
    wrapper.unmount();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(ngl.stages).toHaveLength(0);
    expect(window.logService.error).not.toHaveBeenCalled();
  });

  it('stops quietly when it is closed while the structure loads', async () => {
    let finish;
    ngl.load = () => new Promise((resolve) => (finish = resolve));
    const wrapper = mount(StructureViewer);
    await vi.waitFor(() => expect(finish).toBeTruthy());
    wrapper.unmount();
    finish(structure());
    await flushPromises();
    expect(ngl.stages[0].disposed).toBe(true);
    expect(wrapper.emitted('loaded')).toBeFalsy();
    expect(window.logService.error).not.toHaveBeenCalled();
  });
});
