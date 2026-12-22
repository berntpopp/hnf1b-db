/**
 * Route for one global-search or autocomplete result.
 *
 * The search index prefixes ids to keep them unique across types ("pp_…",
 * "pub_PMID:…"); those prefixes are not part of the record's own id.
 *
 * @param {{ id?: string, label?: string, type?: string, subtype?: string }} result
 * @returns {import('vue-router').RouteLocationRaw}
 */
export function searchResultRoute(result) {
  const id = String(result.id ?? '');
  const label = result.label ?? '';

  switch (result.type) {
    case 'Phenopacket':
      return { name: 'PagePhenopacket', params: { phenopacket_id: id.replace(/^pp_/, '') } };
    case 'Publication':
      return {
        name: 'PagePublication',
        params: { publication_id: id.replace(/^pub_/, '').replace(/^PMID:/i, '') },
      };
    case 'Variant':
      // The list matches on the notation without its gene prefix ("HNF1B:").
      return { name: 'Variants', query: { q: label.replace(/^[A-Z0-9]+:/, '') || label } };
    case 'Gene Feature':
      if (result.subtype === 'Domain') return { name: 'Variants', query: { domain: label } };
      return { name: 'Home' };
    default:
      // Genes and transcripts have no page of their own; the start page shows both.
      return { name: 'Home' };
  }
}
