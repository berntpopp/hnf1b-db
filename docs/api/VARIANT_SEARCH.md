# Variant Search

`GET /api/v2/phenopackets/aggregate/all-variants` lists the variants of all
published individuals, one row per variant. It is public.

## Parameters

| Parameter | Example | Meaning |
|---|---|---|
| `query` | `c.1654-2A>T`, `p.Arg177Ter`, `17:37739439` | Text in the HGVS notations, the variant ID or the coordinates (GRCh38). At most 200 characters. |
| `variant_type` | `deletion` | `SNV`, `deletion`, `duplication`, `insertion`, `indel`, `inversion` or `CNV` |
| `classification` | `PATHOGENIC` | ACMG class: `PATHOGENIC`, `LIKELY_PATHOGENIC`, `UNCERTAIN_SIGNIFICANCE`, `LIKELY_BENIGN` or `BENIGN` |
| `gene` | `HNF1B` | Gene symbol |
| `consequence` | `Frameshift` | Molecular consequence, for example `Nonsense`, `Missense`, `Splice Donor`, `Start Lost` or `3' UTR Variant`; the Swagger UI lists all values |
| `domain` | `POU Homeodomain` | Protein domain that contains the variant |
| `sort` | `-individualCount` | `simple_id`, `variant_id`, `transcript`, `protein`, `variant_type`, `hg38`, `classificationVerdict` or `individualCount`; `-` sorts descending |
| `page[number]`, `page[size]` | `1`, `100` | Page, and rows per page (at most 500) |

Filters combine with AND. `pathogenicity` still works but is deprecated; use
`classification`. An invalid value returns 400 or 422 with an explanation.

## Response

```json
{
  "data": [
    {
      "simple_id": "Var1",
      "variant_id": "ga4gh:VA.xxx",
      "label": "HNF1B:c.544+1G>A",
      "gene_symbol": "HNF1B",
      "gene_id": "HGNC:11630",
      "structural_type": "SNV",
      "pathogenicity": "PATHOGENIC",
      "classification_conflict": false,
      "phenopacket_count": 15,
      "hg38": "chr17-37739439-C-T",
      "transcript": "NM_000458.4:c.544+1G>A",
      "protein": null,
      "molecular_consequence": "Splice Donor"
    }
  ],
  "meta": { "page": { "currentPage": 1, "pageSize": 100, "totalPages": 1, "totalRecords": 1 } },
  "links": { "self": "...", "first": "...", "prev": null, "next": null, "last": "..." }
}
```

- `phenopacket_count` is the number of published individuals with the variant.
- `simple_id` is permanent. A variant keeps its number; numbers can have gaps and
  are not a rank.
- If reports classify a variant differently, `pathogenicity` is the most severe
  class and `classification_conflict` is `true`.

## Examples

```bash
API=http://localhost:8000/api/v2/phenopackets/aggregate/all-variants

curl -G "$API" --data-urlencode "query=c.1654-2A>T"
curl -G "$API" -d variant_type=deletion -d classification=PATHOGENIC
curl -G "$API" --data-urlencode "consequence=Splice Donor" -d gene=HNF1B
```

Encode the notation, as `--data-urlencode` does: a plain `+` in a URL means a space.

## Code

- Route: `backend/app/phenopackets/routers/aggregations/all_variants.py`
- Input checks: `backend/app/phenopackets/variant_search_validation.py`
- Consequences: `backend/app/phenopackets/molecular_consequence.py`
- Tests: `backend/tests/test_variant_search.py`
