"""PubMed API service with permanent database storage.

This module provides publication metadata fetching from PubMed with:
- Permanent database storage (fetched once, stored forever)
- PMID validation (SQL injection prevention)
- Rate limiting handling
- Comprehensive error handling
- Provenance tracking

Note:
    Configuration is loaded from app.core.config.settings.
    PMID validation uses centralized patterns from app.core.patterns.
"""

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

import aiohttp
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.patterns import normalize_pmid
from app.core.retry import RetryConfig, retry_async
from app.services.rate_limiter import get_ncbi_limiter

logger = logging.getLogger(__name__)


def _cache_age_days(fetched_at: datetime) -> int:
    """Return whole days between ``fetched_at`` and now, timezone-safe.

    ``publication_metadata.fetched_at`` is a ``timestamptz`` column, so values
    read back from PostgreSQL are timezone-aware (UTC). Subtracting such a value
    from a naive ``datetime.now()`` raises ``TypeError: can't subtract
    offset-naive and offset-aware datetimes``. We normalise any naive input to
    UTC (covering legacy rows or SQLite-backed tests) and compare against an
    aware "now", per the modern ``datetime.now(timezone.utc)`` best practice.
    """
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - fetched_at).days


#: Titles that older syncs stored when PubMed gave no citation. Such a row holds
#: no citation data, so it counts as missing and the next sync repairs it.
PLACEHOLDER_TITLES = ("Title unavailable", "Unknown", "")

# Column limits of publication_metadata.
_MAX_JOURNAL_LENGTH = 255
_MAX_DOI_LENGTH = 100


# Custom exceptions
class PubMedError(Exception):
    """Base exception for PubMed API errors."""

    pass


class PubMedRateLimitError(PubMedError):
    """Rate limit exceeded (429)."""

    pass


class PubMedNotFoundError(PubMedError):
    """Publication not found (404)."""

    pass


class PubMedTimeoutError(PubMedError):
    """API request timed out."""

    pass


class PubMedAPIError(PubMedError):
    """General API error."""

    pass


def validate_pmid(pmid: str) -> str:
    """Validate and normalize PMID format.

    Security: Prevents SQL injection by validating format with regex.

    Args:
        pmid: PMID string (with or without PMID: prefix)

    Returns:
        Normalized PMID in format "PMID:12345678"

    Raises:
        ValueError: If PMID format is invalid

    Examples:
        >>> validate_pmid("30791938")
        'PMID:30791938'
        >>> validate_pmid("PMID:30791938")
        'PMID:30791938'
        >>> validate_pmid("PMID:999999999")  # Too long
        ValueError: Invalid PMID format: PMID:999999999. Expected PMID:12345678
        >>> validate_pmid("PMID:abc123")  # Non-numeric
        ValueError: Invalid PMID format: PMID:abc123. Expected PMID:12345678
    """
    # Use centralized pattern from app.core.patterns
    return normalize_pmid(pmid)


async def get_publication_metadata(
    pmid: str,
    db: AsyncSession,
    fetched_by: Optional[str] = "system",
    *,
    force: bool = False,
    session: Optional[aiohttp.ClientSession] = None,
    max_attempts: int = 1,
) -> dict:
    """Return citation metadata, from the database or else from PubMed.

    Commits *db* before calling PubMed so that no pooled connection is held
    during the network call.

    Args:
        pmid: PubMed ID (format: PMID:12345678 or 12345678)
        db: Database session
        fetched_by: User or system identifier for audit trail
        force: Fetch from PubMed even when a citation is stored
        session: Optional shared HTTP session
        max_attempts: PubMed attempts before the error is raised

    Returns:
        dict: Publication metadata with keys:
            - pmid (str): Normalized PMID
            - title (str): Publication title
            - authors (list): List of author dicts [{name, affiliation}]
            - journal (str): Journal name
            - year (int): Publication year
            - doi (str|None): DOI if available
            - abstract (str|None): Stored abstract, written by the full-text sync
            - data_source (str): "PubMed"
            - fetched_at (datetime): Cache timestamp

    Raises:
        ValueError: If PMID format is invalid
        PubMedNotFoundError: If publication not found
        PubMedError: If PubMed gives no usable answer; stored data is unchanged
    """
    pmid = validate_pmid(pmid)

    if not force:
        cached = await get_stored_metadata(pmid, db)
        if cached and cached["title"] not in PLACEHOLDER_TITLES:
            logger.debug(
                "Cache hit for %s (%s days old)",
                pmid,
                _cache_age_days(cached["fetched_at"]),
            )
            return cached

    if db.in_transaction():
        await db.commit()

    logger.info("Fetching %s from PubMed", pmid)
    metadata = await retry_async(
        _fetch_from_pubmed,
        pmid,
        session,
        config=RetryConfig(
            max_attempts=max_attempts,
            retryable_exceptions=(PubMedError,),
            non_retryable_exceptions=(PubMedNotFoundError,),
        ),
    )
    await _store_in_cache(metadata, db, fetched_by)

    # Read the row back: it also holds the abstract and the curated specialty.
    stored = await get_stored_metadata(pmid, db)
    return stored if stored is not None else metadata


async def get_stored_metadata(pmid: str, db: AsyncSession) -> Optional[dict]:
    """Return the stored row for a PMID, placeholders included.

    Args:
        pmid: Validated PMID in format PMID:12345678
        db: Database session

    Returns:
        dict|None: The stored metadata, or None when there is no row
    """
    query = text("""
        SELECT
            pmid,
            title,
            authors,
            journal,
            year,
            doi,
            abstract,
            data_source,
            fetched_at,
            fetched_by,
            api_version,
            medical_specialty
        FROM publication_metadata
        WHERE pmid = :pmid
    """)

    result = await db.execute(query, {"pmid": pmid})
    row = result.fetchone()

    if row:
        return {
            "pmid": row.pmid,
            "title": row.title,
            "authors": row.authors,  # Already JSONB
            "journal": row.journal,
            "year": row.year,
            "doi": row.doi,
            "abstract": row.abstract,
            "data_source": row.data_source,
            "fetched_at": row.fetched_at,
            "fetched_by": row.fetched_by,
            "api_version": row.api_version,
            "medical_specialty": row.medical_specialty or [],
        }

    return None


async def _fetch_from_pubmed(
    pmid: str, session: Optional[aiohttp.ClientSession] = None
) -> dict:
    """Fetch the citation of one PMID from PubMed ``esummary``.

    Args:
        pmid: Validated PMID in format PMID:12345678
        session: Optional shared HTTP session

    Returns:
        dict: Citation metadata

    Raises:
        PubMedRateLimitError: If rate limit exceeded (429)
        PubMedNotFoundError: If PubMed has no record for the PMID
        PubMedTimeoutError: If request times out
        PubMedAPIError: For other API errors and unusable answers
    """
    pubmed_config = settings.external_apis.pubmed
    params = {
        "db": "pubmed",
        "id": pmid.replace("PMID:", ""),
        "retmode": "json",
        "rettype": "abstract",
    }
    if settings.PUBMED_API_KEY:
        params["api_key"] = settings.PUBMED_API_KEY

    await get_ncbi_limiter().acquire()
    own_session = session is None
    http = session if session is not None else aiohttp.ClientSession()
    try:
        async with http.get(
            pubmed_config.base_url,
            params=params,
            timeout=aiohttp.ClientTimeout(total=pubmed_config.timeout_seconds),
        ) as response:
            if response.status == 429:
                raise PubMedRateLimitError("PubMed rate limit exceeded")
            if response.status != 200:
                raise PubMedAPIError(f"PubMed API returned status {response.status}")
            data = await response.json()
    except asyncio.TimeoutError as exc:
        raise PubMedTimeoutError(f"Timeout fetching {pmid}") from exc
    except (aiohttp.ClientError, ValueError) as exc:
        # The exception text can contain the request URL with the API key.
        raise PubMedAPIError(f"PubMed request failed: {type(exc).__name__}") from exc
    finally:
        if own_session:
            await http.close()

    return _parse_esummary(pmid, data)


def _parse_esummary(pmid: str, data: Any) -> dict:
    """Turn an ``esummary`` answer into citation metadata.

    Args:
        pmid: Validated PMID in format PMID:12345678
        data: Decoded JSON answer

    Returns:
        dict: Citation metadata that fits the table columns

    Raises:
        PubMedNotFoundError: If the answer says that the record does not exist
        PubMedAPIError: If the answer has no usable citation
    """
    result = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result, dict):
        # An error envelope says nothing about whether the PMID exists.
        raise PubMedAPIError("PubMed returned no result block")

    record = result.get(pmid.replace("PMID:", ""))
    if not isinstance(record, dict):
        raise PubMedAPIError(f"PubMed left {pmid} out of its answer")
    # Unknown PMIDs come back as a record that only holds an error message.
    if record.get("error"):
        raise PubMedNotFoundError(f"PMID {pmid} not found in PubMed")
    try:
        return _parse_record(pmid, record)
    except (AttributeError, TypeError, ValueError) as exc:
        raise PubMedAPIError(f"PubMed sent an unreadable record for {pmid}") from exc


def _parse_record(pmid: str, record: dict) -> dict:
    """Turn one ``esummary`` record into citation metadata."""
    title = record.get("title") or record.get("booktitle")
    if not isinstance(title, str) or not title:
        raise PubMedAPIError(f"PubMed returned no title for {pmid}")

    doi = _extract_doi(record)
    if doi and len(doi) > _MAX_DOI_LENGTH:
        # A truncated DOI would point to nothing or to another article.
        logger.warning("Dropping over-long DOI of %s", pmid)
        doi = None

    year = re.match(r"\s*(\d{4})", record.get("pubdate") or "")
    return {
        "pmid": pmid,
        "title": title,
        "authors": [
            {
                "name": author.get("name", ""),
                "affiliation": author.get("affinfo", ""),
            }
            for author in record.get("authors") or []
        ],
        "journal": (record.get("fulljournalname") or "")[:_MAX_JOURNAL_LENGTH],
        "year": int(year.group(1)) if year else None,
        "doi": doi,
        "abstract": None,
        "data_source": "PubMed",
        "fetched_at": datetime.now(timezone.utc),
    }


def _extract_doi(pub_data: dict) -> Optional[str]:
    """Extract DOI from PubMed article IDs."""
    for article_id in pub_data.get("articleids") or []:
        if article_id.get("idtype") == "doi":
            return article_id.get("value")
    return None


async def _store_in_cache(
    metadata: dict, db: AsyncSession, fetched_by: Optional[str] = "system"
) -> None:
    """Insert or refresh the citation columns of one publication.

    An existing row keeps its abstract, coverage, licence, passages and curated
    specialty, because esummary does not deliver any of them. It also keeps
    each citation field that the new record leaves empty.

    Args:
        metadata: Publication metadata dict
        db: Database session
        fetched_by: User or system identifier
    """
    query = text("""
        INSERT INTO publication_metadata AS m (
            pmid, title, authors, journal, year, doi,
            data_source, fetched_by, fetched_at, api_version
        )
        VALUES (
            :pmid, :title, :authors, :journal, :year, :doi,
            :data_source, :fetched_by, :fetched_at, :api_version
        )
        ON CONFLICT (pmid) DO UPDATE SET
            title = EXCLUDED.title,
            authors = COALESCE(NULLIF(EXCLUDED.authors, '[]'), m.authors),
            journal = COALESCE(NULLIF(EXCLUDED.journal, ''), m.journal),
            year = COALESCE(EXCLUDED.year, m.year),
            doi = COALESCE(EXCLUDED.doi, m.doi),
            fetched_at = EXCLUDED.fetched_at,
            fetched_by = EXCLUDED.fetched_by,
            api_version = EXCLUDED.api_version
    """)

    await db.execute(
        query,
        {
            "pmid": metadata["pmid"],
            "title": metadata["title"],
            "authors": json.dumps(
                metadata["authors"]
            ),  # Convert to JSON string for JSONB column
            "journal": metadata["journal"],
            "year": metadata["year"],
            "doi": metadata["doi"],
            "data_source": metadata["data_source"],
            "fetched_by": fetched_by,
            "fetched_at": metadata["fetched_at"],
            "api_version": settings.external_apis.pubmed.version,
        },
    )

    await db.commit()
