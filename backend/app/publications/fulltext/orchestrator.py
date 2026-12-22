"""Per-publication orchestration: fetch -> license-gate -> chunk -> persist.

Ties the leaf modules together into the unit of work shared by the admin sync
endpoint and the one-off backfill script. Fetching is injected via
:class:`PublicationFetchers` so the orchestration logic (the license gate,
chunking, sequencing, and persistence) is tested with in-memory fakes and no
network. :func:`build_fetchers` wires the real clients over an aiohttp session.

Also exposes :func:`backfill_embeddings`, the async batched driver that embeds
passages whose stored ``text_hash`` is stale (used only when the optional
embedding provider is available).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Awaitable, Callable, Optional, Sequence, TypeVar

import aiohttp
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.retry import RetryConfig, retry_async
from app.publications.fulltext import persistence
from app.publications.fulltext.abstract_client import fetch_abstracts
from app.publications.fulltext.chunking import (
    TokenCounter,
    chunk_section,
    get_tokenizer,
)
from app.publications.fulltext.coverage import (
    classify_coverage,
    is_license_allowed,
    normalize_license,
)
from app.publications.fulltext.embeddings import (
    EmbeddingProvider,
    hash_text,
)
from app.publications.fulltext.fulltext_client import (
    fetch_bioc,
    fetch_europepmc_core,
    fetch_jats,
    resolve_pmcids,
)
from app.publications.fulltext.types import (
    AbstractResult,
    CoverageDecision,
    FullTextResult,
    PassageRow,
    RawSection,
    UpstreamFetchError,
    make_passage_id,
)
from app.services.rate_limiter import (
    RateLimiter,
    get_europepmc_limiter,
    get_ncbi_limiter,
    get_pubtator_limiter,
)

logger = logging.getLogger(__name__)

_T = TypeVar("_T")


@dataclass
class PubOutcome:
    """Result of processing a single publication.

    Attributes:
        pmid: Normalized PMID.
        coverage: Assigned coverage tier.
        abstract_fetched: Whether a non-empty abstract was stored.
        full_text_fetched: Whether license-permitted body passages were stored.
        license_skipped: Whether body text existed but was dropped by the gate.
        passages_written: Number of passage rows written.
        error: What could not be fetched, else ``None``. Content that is
            stored for a failed leg is still there.
    """

    pmid: str
    coverage: str = "title_only"
    abstract_fetched: bool = False
    full_text_fetched: bool = False
    license_skipped: bool = False
    passages_written: int = 0
    error: Optional[str] = None


@dataclass
class PublicationFetchers:
    """Injected async fetchers for one publication's external data.

    Attributes:
        fetch_abstract: ``pmid -> AbstractResult | None``.
        fetch_fulltext: ``pmid -> FullTextResult | None`` with license/OA merged.
    """

    fetch_abstract: Callable[[str], Awaitable[Optional[AbstractResult]]]
    fetch_fulltext: Callable[[str], Awaitable[Optional[FullTextResult]]]


#: Sync runs in the background, so short upstream problems are waited out.
_FETCH_RETRY = RetryConfig(
    max_attempts=3,
    base_delay=2.0,
    max_delay=30.0,
    retryable_exceptions=(
        UpstreamFetchError,
        aiohttp.ClientError,
        asyncio.TimeoutError,
    ),
)


async def _call_upstream(limiter: RateLimiter, call: Callable[[], Awaitable[_T]]) -> _T:
    """Run one external request within the upstream's rate limit, with retries."""

    async def attempt() -> _T:
        await limiter.acquire()
        return await call()

    return await retry_async(attempt, config=_FETCH_RETRY)


def build_fetchers(
    session: aiohttp.ClientSession,
    *,
    abstract_api_key: Optional[str] = None,
) -> PublicationFetchers:
    """Wire real external clients into a :class:`PublicationFetchers`.

    Args:
        session: A shared aiohttp client session.
        abstract_api_key: Optional NCBI API key for higher efetch rate limits.

    Returns:
        A :class:`PublicationFetchers` bound to the live NCBI / PubTator /
        EuropePMC endpoints from configuration.
    """
    from app.core.config import settings

    apis = settings.external_apis

    async def _fetch_abstract(pmid: str) -> Optional[AbstractResult]:
        results = await _call_upstream(
            get_ncbi_limiter(),
            lambda: fetch_abstracts(
                [pmid],
                session=session,
                base_url=apis.efetch.base_url,
                api_key=abstract_api_key,
                batch_size=apis.efetch.batch_size,
                timeout=apis.efetch.timeout_seconds,
            ),
        )
        return results.get(f"PMID:{pmid.replace('PMID:', '')}")

    async def _resolve_one_pmcid(pmid: str) -> Optional[str]:
        bare = pmid.replace("PMID:", "")
        resolved = await _call_upstream(
            get_ncbi_limiter(),
            lambda: resolve_pmcids(
                [bare],
                session=session,
                base_url=apis.idconv.base_url,
                tool=apis.idconv.tool,
                email=apis.idconv.email,
                batch_size=apis.idconv.batch_size,
                timeout=apis.idconv.timeout_seconds,
            ),
        )
        return resolved.get(bare)

    async def _fetch_fulltext(pmid: str) -> Optional[FullTextResult]:
        bioc = await _call_upstream(
            get_pubtator_limiter(),
            lambda: fetch_bioc(
                pmid,
                session=session,
                base_url=apis.pubtator3.base_url,
                timeout=apis.pubtator3.timeout_seconds,
            ),
        )
        is_oa, raw_license = await _call_upstream(
            get_europepmc_limiter(),
            lambda: fetch_europepmc_core(
                pmid,
                session=session,
                base_url=apis.europepmc.base_url,
                timeout=apis.europepmc.timeout_seconds,
            ),
        )
        sections = bioc.sections if bioc is not None else ()
        pmcid = bioc.pmcid if bioc is not None else None
        source = "pubtator_full_bioc"
        if not sections:
            # Fallback: JATS via EuropePMC when PubTator had no body but the
            # record is open access and we can resolve a PMCID.
            pmcid = pmcid or await _resolve_one_pmcid(pmid)
            if pmcid and is_oa:
                jats_id = pmcid
                sections = await _call_upstream(
                    get_europepmc_limiter(),
                    lambda: fetch_jats(
                        jats_id,
                        session=session,
                        base_url=apis.europepmc.base_url,
                        timeout=apis.europepmc.timeout_seconds,
                    ),
                )
                source = "europe_pmc_jats" if sections else source
        # Without a body, pmcid/license/OA still go into the metadata.
        return FullTextResult(
            pmid=f"PMID:{pmid.replace('PMID:', '')}",
            pmcid=pmcid,
            license=raw_license,
            is_open_access=is_oa,
            sections=sections,
            source=source,
        )

    return PublicationFetchers(
        fetch_abstract=_fetch_abstract, fetch_fulltext=_fetch_fulltext
    )


def build_passage_rows(
    pmid: str,
    sections: Sequence,
    *,
    max_tokens: int,
    overlap_tokens: int,
    tokenizer: Optional[TokenCounter] = None,
) -> list[PassageRow]:
    """Chunk license-permitted sections into ordered, persistable passage rows.

    Each :class:`~app.publications.fulltext.types.RawSection` is chunked
    independently (never crossing the section boundary). A per-section index
    makes ``passage_id`` unique within ``(pmid, section)`` even when several raw
    blocks share a section label, while ``seq`` gives a stable global order.

    Args:
        pmid: PMID (prefixed or bare).
        sections: Ordered ``RawSection`` objects that passed the license gate.
        max_tokens: Chunk window size.
        overlap_tokens: Chunk window overlap.
        tokenizer: Tokenizer to use; defaults to :func:`get_tokenizer`.

    Returns:
        Ordered passage rows ready for persistence.
    """
    active = tokenizer if tokenizer is not None else get_tokenizer()
    rows: list[PassageRow] = []
    per_section_idx: dict[str, int] = {}
    seq = 0
    for raw in sections:
        for chunk in chunk_section(
            raw.section,
            raw.text,
            max_tokens=max_tokens,
            overlap_tokens=overlap_tokens,
            tokenizer=active,
        ):
            idx = per_section_idx.get(raw.section, 0)
            per_section_idx[raw.section] = idx + 1
            rows.append(
                PassageRow(
                    pmid=f"PMID:{pmid.replace('PMID:', '')}",
                    passage_id=make_passage_id(pmid, raw.section, idx),
                    section=raw.section,
                    seq=seq,
                    text=chunk.text,
                    char_count=chunk.char_count,
                    token_count=chunk.token_count,
                    source="",  # set by caller from coverage decision
                )
            )
            seq += 1
    return rows


async def process_publication(
    db: AsyncSession,
    pmid: str,
    *,
    fetchers: PublicationFetchers,
    allowed_licenses: Sequence[str],
    chunk_max_tokens: int = 510,
    chunk_overlap_tokens: int = 50,
    tokenizer: Optional[TokenCounter] = None,
) -> PubOutcome:
    """Fetch, license-gate, chunk, and persist one publication's content.

    A fetcher that raises has learned nothing about the publication. What is
    stored for that leg then stays as it is, ``outcome.error`` names the failed
    leg, and ``fulltext_fetched_at`` does not advance, so the next sync tries
    again. Only an actual "there is none" answer clears stored content.

    Database errors propagate so the caller can isolate them per PMID.

    Args:
        db: The async session. It is committed before the network calls, to
            release its connection, and once after the writes.
        pmid: PMID (prefixed or bare). Its citation row must exist.
        fetchers: Injected external fetchers.
        allowed_licenses: License allow-set for the gate.
        chunk_max_tokens: Chunk window size.
        chunk_overlap_tokens: Chunk window overlap.
        tokenizer: Tokenizer override (defaults to the active tokenizer).

    Returns:
        A :class:`PubOutcome` summarizing what was stored.
    """
    normalized = f"PMID:{pmid.replace('PMID:', '')}"
    outcome = PubOutcome(pmid=normalized)

    stored = await persistence.fetch_stored_coverage(db, normalized)
    await db.commit()
    if stored is None:
        outcome.error = "no citation stored"
        return outcome
    outcome.coverage = stored.coverage or "title_only"

    failures: list[str] = []
    abstract_text = stored.abstract
    try:
        abstract_result = await fetchers.fetch_abstract(pmid)
        # efetch leaves out PMIDs it cannot serve; that is not "no abstract".
        if abstract_result is not None:
            abstract_text = abstract_result.text
            outcome.abstract_fetched = bool(abstract_text)
    except Exception as exc:  # noqa: BLE001 - any failure means "nothing learned"
        failures.append(f"abstract: {_describe(exc)}")

    fulltext: Optional[FullTextResult] = None
    fulltext_failed = False
    try:
        fulltext = await fetchers.fetch_fulltext(pmid)
    except Exception as exc:  # noqa: BLE001 - any failure means "nothing learned"
        fulltext_failed = True
        failures.append(f"full text: {_describe(exc)}")

    if failures:
        outcome.error = "; ".join(failures)
        logger.warning("fetch incomplete for %s: %s", normalized, outcome.error)
    if len(failures) == 2:
        return outcome

    had_body = bool(fulltext and fulltext.sections)
    keep_body = stored.coverage == "full_text" and (
        fulltext_failed or (not had_body and _permits_body(fulltext, allowed_licenses))
    )
    decision = classify_coverage(
        abstract=abstract_text, fulltext=fulltext, allowed_licenses=allowed_licenses
    )
    if fulltext_failed or keep_body:
        decision = CoverageDecision(
            coverage="full_text" if keep_body else decision.coverage,
            license=decision.license or stored.license,
            pmcid=decision.pmcid,
            sections=(),
        )

    outcome.coverage = decision.coverage
    outcome.full_text_fetched = had_body and decision.coverage == "full_text"
    outcome.license_skipped = had_body and decision.coverage != "full_text"

    await persistence.update_metadata_coverage(
        db,
        normalized,
        abstract=abstract_text,
        coverage=decision.coverage,
        license=decision.license,
        # A PMCID is permanent, so a missing one is a lookup gap.
        pmcid=decision.pmcid or stored.pmcid,
        fulltext_fetched_at=None if failures else datetime.now(timezone.utc),
    )
    if not keep_body:
        passages = _build_passages(
            normalized,
            decision,
            abstract_text,
            max_tokens=chunk_max_tokens,
            overlap_tokens=chunk_overlap_tokens,
            tokenizer=tokenizer,
        )
        outcome.passages_written = await persistence.replace_passages(
            db, normalized, passages
        )
    await db.commit()
    return outcome


def _describe(exc: Exception) -> str:
    """Return a log-safe description of a fetch error.

    aiohttp errors can carry the request URL, and that URL can hold an API key.
    """
    if isinstance(exc, UpstreamFetchError):
        return str(exc)
    return type(exc).__name__


def _permits_body(
    fulltext: Optional[FullTextResult], allowed_licenses: Sequence[str]
) -> bool:
    """Return whether the current license still permits a stored body."""
    return fulltext is not None and is_license_allowed(
        normalize_license(fulltext.license),
        is_open_access=fulltext.is_open_access,
        allowed=allowed_licenses,
    )


def _build_passages(
    pmid: str,
    decision: CoverageDecision,
    abstract_text: Optional[str],
    *,
    max_tokens: int,
    overlap_tokens: int,
    tokenizer: Optional[TokenCounter],
) -> list[PassageRow]:
    """Build the ordered passages (abstract first, then the permitted body).

    The abstract is a passage of its own so that ``abstract_only`` publications
    are searchable too. It is left out when the body already contains it
    (PubTator BioC), to avoid storing it twice.
    """
    body_rows = build_passage_rows(
        pmid,
        decision.sections,
        max_tokens=max_tokens,
        overlap_tokens=overlap_tokens,
        tokenizer=tokenizer,
    )
    abstract_rows: list[PassageRow] = []
    if abstract_text and not any(r.section == "abstract" for r in body_rows):
        abstract_rows = build_passage_rows(
            pmid,
            [RawSection(section="abstract", text=abstract_text, order=0)],
            max_tokens=max_tokens,
            overlap_tokens=overlap_tokens,
            tokenizer=tokenizer,
        )
    body_source = decision.source or "pubtator_full_bioc"
    return [
        replace(row, seq=seq, source=source)
        for seq, (row, source) in enumerate(
            [(r, "pubmed_efetch_abstract") for r in abstract_rows]
            + [(r, body_source) for r in body_rows]
        )
    ]


async def backfill_embeddings(
    db: AsyncSession,
    provider: EmbeddingProvider,
    *,
    batch_size: int = 32,
    max_passages: Optional[int] = None,
) -> int:
    """Embed passages whose stored ``text_hash`` is stale, in batches.

    Skips passages already embedded with a matching ``text_hash`` for the
    provider's model, so re-runs are idempotent and cheap.

    Args:
        db: The async session (committed per batch).
        provider: The embedding provider.
        batch_size: Number of passages embedded and committed per batch.
        max_passages: Optional cap on total passages embedded this run.

    Returns:
        The number of passages embedded.
    """
    model_name = provider.model_name
    # Compute the stale set once: it reads and hashes every stored passage.
    stale = await persistence.fetch_passages_needing_embedding(
        db, model_name=model_name, text_hash_of=hash_text, limit=max_passages
    )
    await db.commit()
    embedded = 0
    for start in range(0, len(stale), batch_size):
        batch = stale[start : start + batch_size]
        vectors = await provider.embed([text for _, _, text in batch], is_query=False)
        for (passage_id, pmid, passage_text), vector in zip(batch, vectors):
            await persistence.upsert_embedding(
                db,
                passage_id=passage_id,
                pmid=pmid,
                model_name=model_name,
                embedding=vector,
                text_hash=hash_text(passage_text),
            )
        await db.commit()
        embedded += len(batch)
        logger.info("embedded %s passages (model=%s)", embedded, model_name)
    return embedded
