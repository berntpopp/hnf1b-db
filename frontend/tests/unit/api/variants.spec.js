import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/api/transport', () => ({ apiClient: { get: vi.fn() } }));

import { apiClient } from '@/api/transport';
import { getVariants } from '@/api/domain/variants';

describe('getVariants', () => {
  beforeEach(() => vi.clearAllMocks());

  it('passes on whether individuals carry contradicting classifications', async () => {
    apiClient.get.mockResolvedValue({
      data: {
        data: [
          { simple_id: 'Var1', pathogenicity: 'PATHOGENIC', classification_conflict: true },
          { simple_id: 'Var2', pathogenicity: 'BENIGN' },
        ],
      },
    });
    const { data } = await getVariants();
    expect(data.map((variant) => variant.classification_conflict)).toEqual([true, false]);
  });
});
