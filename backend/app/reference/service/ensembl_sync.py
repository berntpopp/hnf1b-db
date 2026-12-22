"""Ensembl REST sync for the chr17q12 region.

Fetches genes in the chr17q12 region from Ensembl and upserts them
into the local ``genes`` table. Extracted during Wave 4 from the
monolithic ``reference/service.py``.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.reference.models import Gene
from app.services.rate_limiter import get_ensembl_limiter

from .constants import (
    CHR17Q12_REGION,
    ENSEMBL_API_BASE,
    VALID_BIOTYPES,
)
from .hnf1b_importer import get_gene_by_symbol, get_or_create_grch38_genome
from .types import SyncResult

logger = logging.getLogger(__name__)

_SOURCE = "Ensembl REST API"


async def fetch_genes_from_ensembl(
    region: str = CHR17Q12_REGION,
    timeout: int = 30,
) -> list[dict]:
    """Fetch genes in a genomic region from the Ensembl REST API.

    Raises ``httpx.HTTPError`` on non-200 responses.
    """
    url = f"{ENSEMBL_API_BASE}/overlap/region/human/{region}"
    params = {"feature": "gene", "content-type": "application/json"}

    async with httpx.AsyncClient(timeout=timeout) as client:
        await get_ensembl_limiter().acquire()
        logger.info("Fetching genes from Ensembl: %s", region)
        response = await client.get(url, params=params)
        response.raise_for_status()

        data = response.json()
        if not isinstance(data, list):
            raise ValueError("Ensembl did not return a list of genes")
        logger.info("Received %s features from Ensembl", len(data))
        return data


def parse_gene_from_ensembl(feature: dict) -> dict | None:
    """Parse a single Ensembl feature dict into a gene row.

    Returns ``None`` for unwanted biotypes (pseudogenes etc.).
    """
    biotype = feature.get("biotype")
    if biotype not in VALID_BIOTYPES:
        return None

    return {
        "symbol": feature.get("external_name") or feature.get("id"),
        # Ensembl sends null for genes without a description; the column is NOT NULL.
        "name": feature.get("description") or "",
        "ensembl_id": feature.get("id"),
        "start": feature.get("start"),
        "end": feature.get("end"),
        "strand": "+" if feature.get("strand") == 1 else "-",
        "biotype": biotype,
        "version": feature.get("version"),
    }


def _add_error(result: SyncResult, message: str) -> None:
    """Count one error and keep its message."""
    result.errors += 1
    result.error_messages = [*(result.error_messages or []), message]


def _parse_features(features: list[dict], result: SyncResult) -> list[dict]:
    """Return the wanted genes; count those without usable data in *result*."""
    genes: list[dict] = []
    for feature in features:
        try:
            gene = parse_gene_from_ensembl(feature)
        except AttributeError:
            _add_error(result, "Ensembl sent a malformed gene")
            continue
        if gene is None:
            continue
        if not (
            gene["ensembl_id"]
            and gene["start"]
            and gene["end"]
            and feature.get("strand") in (1, -1)
        ):
            result.skipped += 1
            logger.warning("Skipped %s: incomplete record", gene["symbol"])
            continue
        genes.append(gene)
    return genes


async def _check_completeness(
    db: AsyncSession, genome_id: uuid.UUID, region: str, received: int
) -> None:
    """Refuse an answer that has far fewer genes than are stored.

    Raises:
        ValueError: When the answer cannot be the complete list of the region.
    """
    chromosome, _, span = region.partition(":")
    start, _, end = span.partition("-")
    stored = await db.scalar(
        select(func.count())
        .select_from(Gene)
        .where(
            Gene.genome_id == genome_id,
            Gene.source == _SOURCE,
            Gene.chromosome == chromosome,
            Gene.start <= int(end),
            Gene.end >= int(start),
        )
    )
    if not received or received < (stored or 0) / 2:
        raise ValueError(
            f"Ensembl returned {received} genes for region {region}, "
            f"{stored} are stored; nothing was changed"
        )


async def _upsert_gene(db: AsyncSession, genome_id: uuid.UUID, gene_data: dict) -> bool:
    """Write one gene and return whether it was stored before."""
    extra_data = {
        "ensembl_id": gene_data["ensembl_id"],
        "biotype": gene_data["biotype"],
        "version": gene_data["version"],
    }
    existing = await get_gene_by_symbol(db, gene_data["symbol"], genome_id)
    if existing is None:
        db.add(
            Gene(
                id=uuid.uuid4(),
                symbol=gene_data["symbol"],
                name=gene_data["name"],
                chromosome="17",
                start=gene_data["start"],
                end=gene_data["end"],
                strand=gene_data["strand"],
                genome_id=genome_id,
                ensembl_id=gene_data["ensembl_id"],
                source=_SOURCE,
                source_version="GRCh38",
                extra_data=extra_data,
            )
        )
        return False
    existing.name = gene_data["name"] or existing.name
    existing.start = gene_data["start"]
    existing.end = gene_data["end"]
    existing.strand = gene_data["strand"]
    existing.ensembl_id = gene_data["ensembl_id"]
    existing.source = _SOURCE
    existing.source_version = "GRCh38"
    # Keep curated entries such as the HNF1B aliases.
    existing.extra_data = {**(existing.extra_data or {}), **extra_data}
    return True


async def sync_chr17q12_genes(
    db: AsyncSession,
    region: str = CHR17Q12_REGION,
    dry_run: bool = False,
    limit: Optional[int] = None,
) -> SyncResult:
    """Sync chr17q12 region genes from the Ensembl REST API.

    Creates or updates genes in the local ``genes`` table and never deletes
    one. A gene that cannot be stored is counted as an error and does not affect
    the others; an answer with far fewer genes than stored is refused.
    ``dry_run=True`` rolls back at the end instead of committing.
    ``limit`` caps the number of genes processed for testing.
    """
    result = SyncResult(error_messages=[])

    try:
        # Fetch first, so that no transaction is open during the network call.
        features = await fetch_genes_from_ensembl(region)
        genome, _ = await get_or_create_grch38_genome(db)

        genome_id = genome.id

        genes_data = _parse_features(features, result)
        await _check_completeness(db, genome_id, region, len(genes_data))

        if limit:
            genes_data = genes_data[:limit]

        logger.info("Processing %s valid genes", len(genes_data))

        for gene_data in genes_data:
            try:
                # A savepoint, so that one bad gene does not undo the others.
                async with db.begin_nested():
                    updated = await _upsert_gene(db, genome_id, gene_data)
            except (SQLAlchemyError, TypeError, ValueError) as exc:
                _add_error(result, f"{gene_data['symbol']}: {type(exc).__name__}")
                logger.error("Could not store gene %s: %s", gene_data["symbol"], exc)
                continue
            if updated:
                result.updated += 1
            else:
                result.imported += 1

        if not dry_run:
            await db.commit()
            logger.info(
                "chr17q12 sync completed: %s imported, %s updated, %s skipped",
                result.imported,
                result.updated,
                result.skipped,
            )
        else:
            await db.rollback()
            logger.info("chr17q12 dry run: would process %s genes", result.total)

    except httpx.HTTPError as exc:
        await db.rollback()
        _add_error(result, f"HTTP error: {exc}")
        logger.error("Failed to fetch from Ensembl: %s", exc)
    except (SQLAlchemyError, ValueError, KeyError) as exc:
        await db.rollback()
        _add_error(result, str(exc))
        logger.error("Failed to sync chr17q12 genes: %s", exc)

    return result
