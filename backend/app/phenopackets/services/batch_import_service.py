"""Validate or commit a batch of phenopacket documents submitted by a curator."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.phenopackets.models import (
    BatchImportResponse,
    BatchImportRowResult,
    Phenopacket,
)
from app.phenopackets.repositories import PhenopacketRepository
from app.phenopackets.services.phenopacket_service import (
    PhenopacketService,
    ServiceConflict,
    ServiceDatabaseError,
    ServiceValidationError,
    deleted_id_message,
)
from app.phenopackets.validator import storable_text

logger = logging.getLogger(__name__)


async def run_batch_import(
    db: AsyncSession,
    phenopackets: list[dict[str, Any]],
    *,
    dry_run: bool,
    actor: User,
    background_tasks: Any | None = None,
) -> BatchImportResponse:
    """Validate and optionally commit a batch of phenopackets.

    Both modes run :meth:`PhenopacketService.prepare` and the same id checks.
    A dry run stops there; a live run inserts the prepared documents as drafts,
    each in its own savepoint, and commits once. A row that fails to insert,
    for example because another user just took its id, affects only itself.

    Args:
        db: Session whose transaction this function commits or rolls back.
        phenopackets: Submitted documents, in the order rows are reported.
        dry_run: Validate only.
        actor: Curator recorded as creator and draft owner.
        background_tasks: Queue for the search refresh after a live import.
    """
    # A rollback expires ``actor``, and reading it then needs database I/O.
    actor_id = actor.id
    service = PhenopacketService(PhenopacketRepository(db))
    existing_ids = await _existing_record_ids(db, phenopackets)

    results: list[BatchImportRowResult] = []
    prepared: list[tuple[BatchImportRowResult, dict[str, Any]]] = []
    seen_batch_ids: set[str] = set()
    for idx, document in enumerate(phenopackets):
        phenopacket_id = _identifier(document)
        subject_id = _identifier(document.get("subject"))
        errors: list[str] = []
        if not phenopacket_id.strip():
            errors.append("Missing required field: id")
        elif phenopacket_id in seen_batch_ids:
            errors.append(
                f"Duplicate phenopacket ID '{storable_text(phenopacket_id)}' "
                "within batch"
            )
        seen_batch_ids.add(phenopacket_id)
        if not subject_id.strip():
            errors.append("Missing required field: subject.id")
        already_exists = phenopacket_id in existing_ids
        if already_exists:
            errors.append(
                deleted_id_message(phenopacket_id)
                if existing_ids[phenopacket_id]
                else f"Phenopacket with ID '{phenopacket_id}' already exists "
                "in database"
            )

        content: dict[str, Any] | None = None
        try:
            content = await service.prepare(document)
        except ServiceValidationError as exc:
            errors.extend(exc.errors)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            # A row whose structure the checks do not expect must not fail the
            # rows around it. Database errors do propagate.
            logger.warning("Batch import row %d could not be checked: %r", idx, exc)
            errors.append("Validation error: the document structure is not supported")

        result = BatchImportRowResult(
            row_index=idx,
            phenopacket_id=storable_text(phenopacket_id),
            subject_id=storable_text(subject_id),
            valid=not errors,
            errors=errors,
            already_exists=already_exists,
        )
        results.append(result)
        if result.valid and content is not None:
            prepared.append((result, content))

    if dry_run:
        # Guarantee dry-run writes nothing
        await db.rollback()
        committed_rows = 0
    else:
        committed_rows = await _commit_batch(db, service, prepared, actor_id)
        if committed_rows and background_tasks is not None:
            from app.search.mv_refresh import schedule_refresh_if_stale

            background_tasks.add_task(schedule_refresh_if_stale)

    valid_rows = sum(1 for result in results if result.valid)
    return BatchImportResponse(
        dry_run=dry_run,
        total_rows=len(results),
        valid_rows=valid_rows,
        invalid_rows=len(results) - valid_rows,
        committed_rows=committed_rows,
        results=results,
    )


def _identifier(value: Any) -> str:
    """Return the id of a document or subject for matching, or an empty string."""
    raw_id = value.get("id") if isinstance(value, dict) else None
    return "" if raw_id is None else str(raw_id)


async def _existing_record_ids(
    db: AsyncSession, phenopackets: list[dict[str, Any]]
) -> dict[str, bool]:
    """Map each batch id already in the database to whether it is soft-deleted."""
    candidate_ids = {
        phenopacket_id
        for phenopacket_id in map(_identifier, phenopackets)
        # PostgreSQL refuses such text even as a query parameter.
        if phenopacket_id and storable_text(phenopacket_id) == phenopacket_id
    }
    rows = await db.execute(
        select(Phenopacket.phenopacket_id, Phenopacket.deleted_at)
        .where(Phenopacket.phenopacket_id.in_(candidate_ids))
        .execution_options(include_deleted=True)
    )
    return {row.phenopacket_id: row.deleted_at is not None for row in rows}


async def _commit_batch(
    db: AsyncSession,
    service: PhenopacketService,
    prepared: list[tuple[BatchImportRowResult, dict[str, Any]]],
    actor_id: int,
) -> int:
    """Insert and commit prepared rows, and return how many the database holds."""
    inserted: list[BatchImportRowResult] = []
    for result, content in prepared:
        try:
            await service.insert_prepared(content, actor_id=actor_id)
        except (ServiceConflict, ServiceDatabaseError) as exc:
            result.valid = False
            result.already_exists = isinstance(exc, ServiceConflict)
            result.errors.append(f"Commit failed: {exc}")
        else:
            inserted.append(result)
    try:
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        logger.exception("Batch import commit failed")
        for result in inserted:
            result.valid = False
            result.errors.append("Commit failed: the database rejected the batch")
        return 0
    return len(inserted)
