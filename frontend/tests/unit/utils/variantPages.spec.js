import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('@/api', () => ({ getVariants: vi.fn() }));

import { getVariants } from '@/api';
import { getAllVariants } from '@/utils/variantPages';

describe('getAllVariants', () => {
  beforeEach(() => {
    getVariants.mockReset();
  });

  it('reads every page and drops duplicates between pages', async () => {
    const pages = [['a', 'b'], ['b', 'c'], ['d']];
    getVariants.mockImplementation(async ({ page = 1 }) => ({
      data: pages[page - 1].map((id) => ({ variant_id: id })),
      meta: { totalPages: 3 },
    }));
    const all = await getAllVariants({ classification: 'PATHOGENIC' });
    expect(all.map((v) => v.variant_id)).toEqual(['a', 'b', 'c', 'd']);
    expect(getVariants).toHaveBeenCalledTimes(3);
    expect(getVariants).toHaveBeenLastCalledWith({
      classification: 'PATHOGENIC',
      page: 3,
      pageSize: 500,
    });
  });

  it('fails as a whole when a later page fails', async () => {
    getVariants
      .mockResolvedValueOnce({ data: [{ variant_id: 'a' }], meta: { totalPages: 2 } })
      .mockRejectedValueOnce(new Error('page 2'));
    await expect(getAllVariants()).rejects.toThrow('page 2');
  });
});
