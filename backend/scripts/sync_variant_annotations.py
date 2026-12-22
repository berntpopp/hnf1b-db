#!/usr/bin/env python3
"""Fetch missing variant annotations from Ensembl VEP.

Works on the same variants as the admin sync: every distinct variant of a published
phenopacket, including CNVs with a start and an end position. Stored
annotations are only replaced, never removed.

Usage:
    python scripts/sync_variant_annotations.py --dry-run
    python scripts/sync_variant_annotations.py --limit 10
    python scripts/sync_variant_annotations.py
    python scripts/sync_variant_annotations.py --force   # refresh all

Requires migrations, a valid DATABASE_URL and internet access. The exit code is
1 when a variant could not be annotated.
"""

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Optional

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.api.admin.sync_service import fetch_variants_to_sync
from app.core.config import settings
from app.database import async_session_maker
from app.search.mv_refresh import schedule_refresh_if_stale
from app.variants.service import get_variant_annotations_batch


async def main(
    dry_run: bool = False,
    limit: Optional[int] = None,
    force: bool = False,
    batch_size: Optional[int] = None,
) -> int:
    """Sync the annotations and return the number of errors.

    Args:
        dry_run: Only list what would be fetched.
        limit: Maximum number of variants to fetch.
        force: Fetch stored annotations again too.
        batch_size: Variants per VEP request (default from the settings).
    """
    batch_size = batch_size or settings.external_apis.vep.batch_size
    failed: list[str] = []
    async with async_session_maker() as db:
        variant_ids = (await fetch_variants_to_sync(db, force=force))[:limit]
        print(f"To fetch: {len(variant_ids)} variants")
        if dry_run:
            for variant_id in variant_ids:
                print(f"  {variant_id}")
            print("Dry run, nothing was changed.")
            return 0
        if not variant_ids:
            return 0
        for start in range(0, len(variant_ids), batch_size):
            batch = variant_ids[start : start + batch_size]
            results = await get_variant_annotations_batch(
                batch, db, fetched_by="sync_script", batch_size=batch_size, force=force
            )
            failed += [vid for vid in batch if not results.get(vid)]
            print(f"  {start + len(batch)}/{len(variant_ids)} done")

    await schedule_refresh_if_stale(max_age_seconds=0)
    print(f"Annotated: {len(variant_ids) - len(failed)}, errors: {len(failed)}")
    for variant_id in failed:
        print(f"  not annotated: {variant_id}")
    return len(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync variant annotations from VEP")
    parser.add_argument("--dry-run", action="store_true", help="Only list variants")
    parser.add_argument("--limit", type=int, help="Fetch at most N variants")
    parser.add_argument(
        "--force", action="store_true", help="Fetch stored annotations again too"
    )
    parser.add_argument("--batch-size", type=int, help="Variants per VEP request")
    args = parser.parse_args()
    errors = asyncio.run(main(args.dry_run, args.limit, args.force, args.batch_size))
    sys.exit(1 if errors else 0)
