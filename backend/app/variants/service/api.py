"""Cached VEP annotations for many variants."""

from __future__ import annotations

import asyncio
import logging
from typing import Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings

from .cache_ops import _get_cached_annotations_batch, _store_annotations_batch
from .ensembl import BACKGROUND_MAX_WAIT
from .errors import VEPError, VEPRateLimitError
from .validators import is_cnv_variant, validate_variant_id
from .vep_api import _fetch_from_vep

logger = logging.getLogger(__name__)

#: VEP lists every gene that a structural variant touches, about 200 KB each,
#: so larger requests would run into the timeout.
_MAX_CNV_BATCH_SIZE = 10


async def get_variant_annotations_batch(
    variant_ids: List[str],
    db: AsyncSession,
    fetched_by: Optional[str] = "system",
    batch_size: Optional[int] = None,
    *,
    force: bool = False,
) -> Dict[str, Optional[dict]]:
    """Return the annotations of *variant_ids*, fetching what is not stored.

    The function commits, so that no database connection is held while it waits
    for Ensembl. Stored annotations are only ever replaced, never removed.

    Args:
        variant_ids: Variant ids; invalid ones are skipped with a warning.
        db: The async session.
        fetched_by: Stored as the origin of new annotations.
        batch_size: Variants per VEP request (default from the settings).
        force: Fetch stored variants again too.

    Returns:
        A dict keyed by the validated variant id. The value is ``None`` when
        the variant could not be annotated and stored in this call, with
        *force* also when an older annotation is still stored.
    """
    batch_size = batch_size or settings.external_apis.vep.batch_size

    validated_ids: List[str] = []
    for variant_id in variant_ids:
        try:
            validated_ids.append(validate_variant_id(variant_id))
        except ValueError as exc:
            logger.warning("Skipping invalid variant: %s", exc)

    cached = {} if force else await _get_cached_annotations_batch(validated_ids, db)
    results: Dict[str, Optional[dict]] = {vid: cached.get(vid) for vid in validated_ids}
    missing = [vid for vid in results if vid not in cached]

    for batch in _split_into_batches(missing, batch_size):
        await db.commit()
        try:
            annotations = await _fetch_with_one_long_pause(batch)
            stored = await _store_annotations_batch(
                list(annotations.values()), db, fetched_by
            )
        except VEPError as exc:
            logger.error("VEP gave no answer for %s variants: %s", len(batch), exc)
            continue
        except Exception:  # noqa: BLE001 - isolate per request, continue with the rest
            await db.rollback()
            logger.exception("Could not annotate %s variants", len(batch))
            continue
        results.update({vid: annotations[vid] for vid in stored})

    return results


def _split_into_batches(variant_ids: List[str], batch_size: int) -> List[List[str]]:
    """Split into requests, structural variants apart from sequence variants."""
    cnvs = [vid for vid in variant_ids if is_cnv_variant(vid)]
    others = [vid for vid in variant_ids if not is_cnv_variant(vid)]
    return [
        group[start : start + size]
        for group, size in (
            (others, batch_size),
            (cnvs, min(batch_size, _MAX_CNV_BATCH_SIZE)),
        )
        for start in range(0, len(group), size)
    ]


async def _fetch_with_one_long_pause(batch: List[str]) -> Dict[str, dict]:
    """Fetch *batch*, waiting once when Ensembl asks for a long pause."""
    try:
        return await _fetch_from_vep(batch)
    except VEPRateLimitError as exc:
        # Ensembl's quota is per hour, so the header may ask for many minutes.
        # One bounded pause is enough here; the next sync picks up the rest.
        logger.warning("%s", exc)
        await asyncio.sleep(min(exc.retry_after or 0.0, BACKGROUND_MAX_WAIT))
        return await _fetch_from_vep(batch)
