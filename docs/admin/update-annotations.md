# Admin Guide: Updating Reference Annotations

How the genomic reference data (GRCh38 assembly, HNF1B gene, transcript, exons,
protein domains and the chr17q12 genes) gets into the database, and how to change
it.

## Where the data comes from

| Data | Source in the repository | Loaded by |
|---|---|---|
| GRCh38 assembly, HNF1B gene, transcript NM_000458.4 | `backend/app/reference/service/hnf1b_importer.py` | `make reference-init` |
| HNF1B exons and protein domains | `backend/app/reference/service/constants.py` | `make reference-init` |
| chr17q12 genes | Ensembl REST API | `make genes-sync` |
| Variant annotations | Ensembl VEP | `make variants-sync` |
| Publication metadata | PubMed | `make publications-sync` |

In Docker the targets are called `make docker-reference-init`,
`make docker-genes-sync` and so on. The API container also runs the reference
initialisation at every start. See [Import and sync data](../deployment/docker.md#import-and-sync-data).

The original sources of each value are listed in
[Data sources](../references/data-sources.md).

## Refresh the external data

1. [Back up the database](../deployment/docker.md#backup-and-restore).
2. See what would change, then run the sync:

   ```bash
   make genes-sync-dry
   make genes-sync
   ```

   `variants-sync` and `publications-sync` have the same `-dry` variants. All syncs
   can be repeated safely.

Administrators can start the same syncs in the web app under `/admin`.

## Change the HNF1B reference data

`make reference-init` creates only what is missing. It does not overwrite existing
rows, so a changed constant alone never reaches an existing database:

1. Compare the value with at least two of the
   [primary sources](../references/data-sources.md), and use GRCh38 coordinates.
   HNF1B is on the minus strand, so exon 1 has the highest coordinates.
2. Change the constant in `backend/app/reference/service/`.
3. Add an Alembic migration that updates the existing rows
   (`make db-migrate MESSAGE="..."`). It also corrects production at the next
   deployment.
4. Run `make db-upgrade` and check the result:

   ```bash
   curl -s http://localhost:8000/api/v2/reference/genes/HNF1B | jq
   curl -s http://localhost:8000/api/v2/reference/genes/HNF1B/transcripts | jq
   curl -s http://localhost:8000/api/v2/reference/genes/HNF1B/domains | jq
   ```

5. Open the gene and protein views in the web app and check the figures.

## Undo a change

[Restore the backup](../deployment/docker.md#backup-and-restore), or undo a
migration with `uv run alembic downgrade -1` in `backend/`.

## See also

- [Reference genome API](../api/reference-genome-api.md)
- [Reference schema](../database/reference-schema.md)
- [Data sources](../references/data-sources.md)
