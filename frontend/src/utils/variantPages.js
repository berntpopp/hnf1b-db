import { getVariants } from '@/api';

/** Largest page the all-variants endpoint returns. */
const PAGE_SIZE = 500;

/**
 * Load every page of the aggregated variants. One page holds at most 500, so
 * reading only the first would silently drop the rest.
 *
 * @param {Object} [filters] - Filters for `getVariants` (e.g. `classification`)
 * @returns {Promise<Object[]>} All matching variants, without duplicates
 */
export async function getAllVariants(filters = {}) {
  const first = await getVariants({ ...filters, pageSize: PAGE_SIZE });
  const byId = new Map(first.data.map((variant) => [variant.variant_id, variant]));
  // One at a time: the endpoint is limited to a few requests per second.
  for (let page = 2; page <= (first.meta?.totalPages ?? 1); page += 1) {
    const next = await getVariants({ ...filters, page, pageSize: PAGE_SIZE });
    next.data.forEach((variant) => byId.set(variant.variant_id, variant));
  }
  return [...byId.values()];
}
