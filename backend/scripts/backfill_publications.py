#!/usr/bin/env python3
"""Backfill publication abstracts, open-access full text and embeddings.

Runs the same sync as the admin endpoints over the publications that live
phenopackets cite: citation (if missing), abstract, and full text where the
licence permits it. Data stays as it is when an upstream service fails.
Publications whose full text was fetched within
``publications_rag.fulltext_staleness_days`` are skipped, except with
``--force``. With ``--embeddings``, passages with a current embedding are
skipped.

Usage:
    python scripts/backfill_publications.py --dry-run
    python scripts/backfill_publications.py --limit 10
    python scripts/backfill_publications.py --embeddings   # needs sentence-transformers
    python scripts/backfill_publications.py --force

Requires migrations, a valid DATABASE_URL and internet access. The exit code is
1 when a publication could not be fetched completely.
"""

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Optional

# Add backend to path so ``app`` imports resolve when run as a script.
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.core.config import settings
from app.database import async_session_maker
from app.publications.fulltext.embeddings import get_embedding_provider
from app.publications.fulltext.orchestrator import backfill_embeddings
from app.publications.sync import plan_publication_sync, run_publication_sync
from app.search.mv_refresh import schedule_refresh_if_stale


async def main(
    *,
    dry_run: bool = False,
    limit: Optional[int] = None,
    force: bool = False,
    embeddings: bool = False,
) -> int:
    """Run the backfill and return the number of errors."""
    async with async_session_maker() as db:
        plan = await plan_publication_sync(db, refetch_fulltext=force)
        plan = plan.limited_to(limit)
        print(f"Cited publications: {plan.cited}, to process: {len(plan.pmids)}")
        if dry_run:
            for pmid in plan.pmids:
                print(f"  {pmid}")
            print("Dry run, nothing was changed.")
            return 0

        errors = 0
        if plan.pmids:
            counts = await run_publication_sync(db, plan, fetched_by="backfill")
            errors = counts.errors
            print(f"Processed:         {counts.processed}")
            print(f"Abstracts fetched: {counts.abstracts_fetched}")
            print(f"Full text fetched: {counts.full_text_fetched}")
            print(f"License-skipped:   {counts.license_skipped}")
            print(f"Errors:            {counts.errors}")
            await schedule_refresh_if_stale(max_age_seconds=0)

        if embeddings:
            await _embed_passages(db)
        return errors


async def _embed_passages(db) -> None:
    """Embed the passages without a current embedding."""
    rag = settings.publications_rag
    provider = get_embedding_provider(
        model_name=rag.embedding_model,
        query_prefix=rag.embedding_query_prefix,
        batch_size=rag.embedding_batch_size,
        dim=rag.embedding_dim,
    )
    if provider is None:
        print("Embeddings skipped: sentence-transformers is not installed.")
        return
    embedded = await backfill_embeddings(
        db, provider, batch_size=rag.embedding_batch_size
    )
    print(f"Embedded {embedded} passages with {provider.model_name}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backfill publication full text")
    parser.add_argument(
        "--dry-run", action="store_true", help="Show what would be processed"
    )
    parser.add_argument("--limit", type=int, help="Process at most N publications")
    parser.add_argument(
        "--force", action="store_true", help="Ignore the staleness window"
    )
    parser.add_argument(
        "--embeddings",
        action="store_true",
        help="Also backfill embeddings (needs sentence-transformers)",
    )
    args = parser.parse_args()

    errors = asyncio.run(
        main(
            dry_run=args.dry_run,
            limit=args.limit,
            force=args.force,
            embeddings=args.embeddings,
        )
    )
    sys.exit(1 if errors else 0)
