#!/usr/bin/env python3
"""Helper functions for docker-entrypoint.sh.

This module provides database query functions that are called from the
entrypoint script, avoiding complex shell escaping for SQL queries.

The pairs ``publication_metadata``/``pmids`` and
``variant_annotations``/``variants`` cover the same set that the matching sync
works on. The entrypoint starts a sync while the first is below the second.
"""

import asyncio
import sys

from sqlalchemy import text

from app.api.admin.queries import fetch_vep_sync_stats
from app.database import async_session_maker
from app.publications.sync import plan_publication_sync
from app.reference.service import get_reference_data_status


async def count_phenopackets() -> int:
    """Count total phenopackets in database."""
    async with async_session_maker() as session:
        result = await session.execute(
            text("SELECT COUNT(*) FROM phenopackets WHERE deleted_at IS NULL")
        )
        return result.scalar() or 0


async def count_publication_metadata() -> int:
    """Count cited publications whose citation is stored."""
    async with async_session_maker() as session:
        plan = await plan_publication_sync(session, include_fulltext=False)
        return plan.cited_with_citation


async def count_unique_pmids() -> int:
    """Count publications cited by phenopackets."""
    async with async_session_maker() as session:
        plan = await plan_publication_sync(session, include_fulltext=False)
        return plan.cited


async def count_variant_annotations() -> int:
    """Count variants of published phenopackets that have an annotation."""
    async with async_session_maker() as session:
        _, annotated = await fetch_vep_sync_stats(session)
        return annotated


async def count_unique_variants() -> int:
    """Count variants of published phenopackets that VEP can annotate."""
    async with async_session_maker() as session:
        total, _ = await fetch_vep_sync_stats(session)
        return total


async def count_chr17q12_genes() -> int:
    """Count genes in the chr17q12 region."""
    async with async_session_maker() as session:
        return (await get_reference_data_status(session)).chr17q12_gene_count


async def count_genomes(assembly_name: str = "GRCh38") -> int:
    """Count genomes with given assembly name."""
    async with async_session_maker() as session:
        result = await session.execute(
            text("SELECT COUNT(*) FROM reference_genomes WHERE name = :name"),
            {"name": assembly_name},
        )
        return result.scalar() or 0


COMMANDS = {
    "phenopackets": count_phenopackets,
    "publication_metadata": count_publication_metadata,
    "pmids": count_unique_pmids,
    "variant_annotations": count_variant_annotations,
    "variants": count_unique_variants,
    "chr17q12_genes": count_chr17q12_genes,
    "genomes": count_genomes,
}


def main():
    """CLI entry point."""
    if len(sys.argv) < 2:
        print("Usage: python -m scripts.entrypoint_helpers <command>", file=sys.stderr)
        print(f"Commands: {', '.join(COMMANDS.keys())}", file=sys.stderr)
        sys.exit(1)

    command = sys.argv[1]
    if command not in COMMANDS:
        print(f"Unknown command: {command}", file=sys.stderr)
        print(f"Available: {', '.join(COMMANDS.keys())}", file=sys.stderr)
        sys.exit(1)

    try:
        result = asyncio.run(COMMANDS[command]())
        print(result)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        print("0")  # Default to 0 on error


if __name__ == "__main__":
    main()
