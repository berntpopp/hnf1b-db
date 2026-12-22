#!/usr/bin/env python3
"""Fetch missing publication citations from PubMed.

Covers every publication that a live phenopacket cites. Citations that are
missing or only a placeholder are fetched; stored data is never removed. For
abstracts and full texts see ``backfill_publications.py``.

Usage:
    python scripts/sync_publication_metadata.py --dry-run
    python scripts/sync_publication_metadata.py --limit 10
    python scripts/sync_publication_metadata.py
    python scripts/sync_publication_metadata.py --force   # refresh all citations

Requires migrations, a valid DATABASE_URL and internet access. The exit code is
1 when a citation could not be fetched.
"""

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Optional

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.database import async_session_maker
from app.publications.sync import plan_publication_sync, run_publication_sync
from app.search.mv_refresh import schedule_refresh_if_stale


async def main(
    dry_run: bool = False, limit: Optional[int] = None, force: bool = False
) -> int:
    """Sync the citations and return the number of errors.

    Args:
        dry_run: Only list what would be fetched.
        limit: Maximum number of publications to fetch.
        force: Fetch stored citations again too.
    """
    async with async_session_maker() as db:
        plan = await plan_publication_sync(db, force=force, include_fulltext=False)
        print(f"Cited publications: {plan.cited}, stored: {plan.cited_with_citation}")
        plan = plan.limited_to(limit)
        print(f"To fetch: {len(plan.pmids)}")
        if dry_run:
            for pmid in plan.pmids:
                print(f"  {pmid}")
            print("Dry run, nothing was changed.")
            return 0
        if not plan.pmids:
            return 0
        counts = await run_publication_sync(db, plan, fetched_by="sync_script")

    # Publication titles are part of the global search index.
    await schedule_refresh_if_stale(max_age_seconds=0)
    print(f"Fetched: {counts.processed}, errors: {counts.errors}")
    return counts.errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync publication citations")
    parser.add_argument("--dry-run", action="store_true", help="Only list the PMIDs")
    parser.add_argument("--limit", type=int, help="Fetch at most N publications")
    parser.add_argument(
        "--force", action="store_true", help="Fetch stored citations again too"
    )
    args = parser.parse_args()
    sys.exit(1 if asyncio.run(main(args.dry_run, args.limit, args.force)) else 0)
