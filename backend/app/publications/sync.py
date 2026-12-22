# noqa: visibility: a sync must cover the publications of drafts too, and every caller is an admin route or an operator script
"""The publication sync shared by every route and script that offers one.

A sync has a plan and a run. The plan lists which cited publications need their
citation from PubMed and which need their abstract and full text. The run
fetches them one by one. Each failure is counted, and stored data stays when an
upstream service gives no answer.

Callers: ``POST /admin/sync/publications``, ``POST /publications/sync``,
``scripts/sync_publication_metadata.py`` and
``scripts/backfill_publications.py``.
"""
# ruff: noqa: E501 - SQL and the visibility marker read better unwrapped

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

import aiohttp
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.publications.fulltext.orchestrator import (
    PublicationFetchers,
    build_fetchers,
    process_publication,
)
from app.publications.service import (
    PLACEHOLDER_TITLES,
    PubMedError,
    PubMedNotFoundError,
    get_publication_metadata,
)

logger = logging.getLogger(__name__)

#: SQL CTE with every distinct, well-formed PMID that a live record cites.
CITED_PMIDS_CTE = """
cited_pmids AS (
    SELECT DISTINCT ext_ref->>'id' AS pmid
    FROM phenopackets,
         jsonb_array_elements(phenopacket->'metaData'->'externalReferences') AS ext_ref
    WHERE ext_ref->>'id' ~ '^PMID:[0-9]{1,8}$'
      AND deleted_at IS NULL
)"""

_PUBMED_ATTEMPTS = 3

# An upstream that failed this often in a row is down. Stopping spares it, and
# the publications that were not tried are counted as errors.
_MAX_CONSECUTIVE_FAILURES = 10


@dataclass(frozen=True)
class SyncPlan:
    """What one publication sync has to fetch.

    Attributes:
        cited: Number of publications cited by live records.
        cited_with_citation: How many of them have a stored citation.
        citations: PMIDs whose citation is fetched from PubMed.
        fulltexts: PMIDs whose abstract and full text are fetched.
    """

    cited: int = 0
    cited_with_citation: int = 0
    citations: frozenset[str] = field(default_factory=frozenset)
    fulltexts: frozenset[str] = field(default_factory=frozenset)

    @property
    def pmids(self) -> list[str]:
        """All PMIDs to process, in numeric order."""
        return sorted(
            self.citations | self.fulltexts, key=lambda p: int(p.split(":")[1])
        )

    def limited_to(self, limit: Optional[int]) -> "SyncPlan":
        """Return a plan for only the first *limit* PMIDs (``None`` for all)."""
        if limit is None:
            return self
        kept = frozenset(self.pmids[:limit])
        return SyncPlan(
            cited=self.cited,
            cited_with_citation=self.cited_with_citation,
            citations=self.citations & kept,
            fulltexts=self.fulltexts & kept,
        )


@dataclass
class SyncCounts:
    """Aggregate counts of a publication sync.

    Attributes:
        processed: Publications for which every planned fetch succeeded.
        abstracts_fetched: Publications for which an abstract was fetched.
        full_text_fetched: Publications that gained license-permitted passages.
        license_skipped: Publications whose body text was dropped by the gate.
        errors: Publications with a failed fetch or an incomplete answer, or not
            tried after an outage.
    """

    processed: int = 0
    abstracts_fetched: int = 0
    full_text_fetched: int = 0
    license_skipped: int = 0
    errors: int = 0


async def plan_publication_sync(
    db: AsyncSession,
    *,
    force: bool = False,
    include_fulltext: bool = True,
    refetch_fulltext: bool = False,
) -> SyncPlan:
    """Work out which cited publications need a fetch.

    A citation is missing when there is no row or only a placeholder row. An
    abstract and full text are due when they were never fetched completely or
    longer ago than ``publications_rag.fulltext_staleness_days``.

    Args:
        db: The async session.
        force: Plan every citation, whether stored or not. This does not
            re-fetch full texts that are still fresh.
        include_fulltext: Whether to plan abstracts and full texts at all.
        refetch_fulltext: Plan abstracts and full texts that are still fresh too.

    Returns:
        The plan.
    """
    result = await db.execute(
        text(
            f"""
            WITH {CITED_PMIDS_CTE}
            SELECT c.pmid,
                   (pm.pmid IS NOT NULL AND pm.title <> ALL(:placeholders)) AS has_citation,
                   COALESCE(
                       pm.fulltext_fetched_at > now() - make_interval(days => :staleness),
                       FALSE
                   ) AS has_fulltext
            FROM cited_pmids c
            LEFT JOIN publication_metadata pm ON pm.pmid = c.pmid
            """
        ),
        {
            "placeholders": list(PLACEHOLDER_TITLES),
            "staleness": settings.publications_rag.fulltext_staleness_days,
        },
    )
    rows = result.fetchall()
    return SyncPlan(
        cited=len(rows),
        cited_with_citation=sum(row.has_citation for row in rows),
        citations=frozenset(r.pmid for r in rows if force or not r.has_citation),
        fulltexts=frozenset(
            r.pmid
            for r in rows
            if include_fulltext and (refetch_fulltext or not r.has_fulltext)
        ),
    )


async def run_publication_sync(
    db: AsyncSession,
    plan: SyncPlan,
    *,
    fetched_by: str,
    on_progress: Optional[Callable[[SyncCounts], Awaitable[None]]] = None,
) -> SyncCounts:
    """Fetch everything in *plan*, isolating failures per publication.

    Args:
        db: The async session. No connection is held during network calls.
        plan: The plan from :func:`plan_publication_sync`.
        fetched_by: Audit label stored with fetched citations.
        on_progress: Called with the counts after every publication.

    Returns:
        The aggregate counts; ``processed + errors`` equals the plan size.
    """
    counts = SyncCounts()
    pmids = plan.pmids
    consecutive_failures = 0
    async with aiohttp.ClientSession() as session:
        fetchers = build_fetchers(session, abstract_api_key=settings.PUBMED_API_KEY)
        for index, pmid in enumerate(pmids):
            try:
                errors, upstream_failed = await _sync_one(
                    db,
                    pmid,
                    plan=plan,
                    session=session,
                    fetchers=fetchers,
                    fetched_by=fetched_by,
                    counts=counts,
                )
            except PubMedNotFoundError:
                # PubMed answered, so this is not a sign of an outage.
                counts.errors += 1
                consecutive_failures = 0
                logger.warning("PubMed has no record for %s", pmid)
            else:
                # An incomplete answer is an error too, but no sign of an outage.
                consecutive_failures = (
                    consecutive_failures + 1 if upstream_failed else 0
                )
                if errors:
                    counts.errors += 1
                    logger.warning("sync of %s incomplete: %s", pmid, "; ".join(errors))
                else:
                    counts.processed += 1

            if consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
                not_tried = len(pmids) - index - 1
                counts.errors += not_tried
                logger.error(
                    "publication sync stopped after %s failures in a row, "
                    "%s publications not tried",
                    consecutive_failures,
                    not_tried,
                )
                if on_progress is not None:
                    await on_progress(counts)
                break
            if on_progress is not None:
                await on_progress(counts)
    logger.info("publication sync finished: %s", counts)
    return counts


async def _sync_one(
    db: AsyncSession,
    pmid: str,
    *,
    plan: SyncPlan,
    session: aiohttp.ClientSession,
    fetchers: PublicationFetchers,
    fetched_by: str,
    counts: SyncCounts,
) -> tuple[list[str], bool]:
    """Run the planned fetches of one publication.

    Returns:
        What failed or was incomplete, and whether an upstream gave no usable
        answer at all.

    Raises:
        PubMedNotFoundError: When PubMed has no record for the PMID.
    """
    rag = settings.publications_rag
    errors: list[str] = []
    upstream_failed = False
    if pmid in plan.citations:
        try:
            await get_publication_metadata(
                pmid,
                db,
                fetched_by=fetched_by,
                force=True,
                session=session,
                max_attempts=_PUBMED_ATTEMPTS,
            )
        except PubMedNotFoundError:
            raise
        except Exception as exc:  # noqa: BLE001 - isolate per PMID, continue batch
            # Without a rollback one failed insert would fail all later ones.
            await db.rollback()
            if not isinstance(exc, PubMedError):
                logger.exception("citation of %s could not be stored", pmid)
            upstream_failed = True
            errors.append(f"citation: {type(exc).__name__}")
    if pmid in plan.fulltexts:
        try:
            outcome = await process_publication(
                db,
                pmid,
                fetchers=fetchers,
                allowed_licenses=rag.allowed_licenses,
                chunk_max_tokens=rag.chunk_max_tokens,
                chunk_overlap_tokens=rag.chunk_overlap_tokens,
            )
            if outcome.error:
                errors.append(outcome.error)
            upstream_failed = upstream_failed or outcome.upstream_failed
            counts.abstracts_fetched += int(outcome.abstract_fetched)
            counts.full_text_fetched += int(outcome.full_text_fetched)
            counts.license_skipped += int(outcome.license_skipped)
        except Exception as exc:  # noqa: BLE001 - isolate per PMID, continue batch
            await db.rollback()
            logger.exception("full-text processing failed for %s", pmid)
            upstream_failed = True
            errors.append(f"full text: {type(exc).__name__}")
    return errors, upstream_failed
