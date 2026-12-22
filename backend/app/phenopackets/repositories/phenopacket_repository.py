"""PhenopacketRepository: pure data-access layer for phenopackets.

Mirrors the pattern already in use in ``backend/app/search/`` — the
class is stateless apart from the injected async session, and every
method exposes a single query surface the router / service layers can
rely on without touching SQLAlchemy directly.

Only the queries used by the ``crud`` router layer live here. The
``aggregations`` / ``comparisons`` / ``search`` modules already own
their own query layers and continue to do so.
"""

from __future__ import annotations

import logging
from typing import List, Optional

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.phenopackets.models import Phenopacket, PhenopacketAudit


def _with_actor_eager_loads(stmt: Select) -> Select:
    """Attach ``selectinload`` options for audit-actor FKs and draft_owner.

    Used on every read path that may eventually render the phenopacket
    through ``build_phenopacket_response``. Eager loading means the
    render layer can read the relationship attribute synchronously
    (without tripping the MissingGreenlet guard in async contexts) and
    also avoids the classic N+1 on list responses.

    ``draft_owner`` is included because ``build_phenopacket_response``
    accesses ``pp.draft_owner.username`` for the Wave 7 D.1 state-machine
    fields — omitting it would cause a ``MissingGreenlet`` error in async
    context whenever a phenopacket has a non-NULL ``draft_owner_id``.

    ``editing_revision`` is included because ``build_phenopacket_response``
    reads ``pp.editing_revision`` to compute ``effective_state`` (D.2).
    ``selectinload`` is lazy on a NULL FK so the common case (no in-flight
    edit) costs zero extra queries.
    """
    return stmt.options(
        selectinload(Phenopacket.created_by_user),
        selectinload(Phenopacket.updated_by_user),
        selectinload(Phenopacket.deleted_by_user),
        selectinload(Phenopacket.draft_owner),
        selectinload(Phenopacket.editing_revision),  # D.2: effective_state
    )


logger = logging.getLogger(__name__)


class PhenopacketRepository:
    """Async data-access object for the ``Phenopacket`` table.

    Each method returns plain model instances or primitive values —
    never ``HTTPException`` or any HTTP-aware type. The caller (a
    service or a router) is responsible for translating "not found"
    into the appropriate HTTP response.
    """

    def __init__(self, session: AsyncSession) -> None:
        """Wire the repository to an async session."""
        self._session = session

    # ------------------------------------------------------------------ read

    async def get_by_id(
        self, phenopacket_id: str, *, include_deleted: bool = False
    ) -> Optional[Phenopacket]:
        """Fetch a phenopacket by its public id.

        Soft-deleted rows are filtered out by the global ``do_orm_execute``
        event listener in ``app.database``. Set ``include_deleted=True`` to
        read history-only records via the ``include_deleted`` execution option
        escape hatch — used by the audit-history endpoint, which still needs
        to render old entries for deleted phenopackets.
        """
        stmt = _with_actor_eager_loads(
            select(Phenopacket).where(Phenopacket.phenopacket_id == phenopacket_id)
        )
        if include_deleted:
            stmt = stmt.execution_options(include_deleted=True)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    # ---------------------------------------------------------------- mutate

    def add(self, phenopacket: Phenopacket) -> None:
        """Stage a new phenopacket row. The caller commits."""
        self._session.add(phenopacket)

    async def flush_and_refresh(self, phenopacket: Phenopacket) -> None:
        """Flush staged work and refresh ``phenopacket``; caller commits."""
        await self._session.flush()
        await self._session.refresh(phenopacket)

    # ------------------------------------------------------------- audit log

    async def list_audit_history(self, phenopacket_id: str) -> List[PhenopacketAudit]:
        """Return audit entries for a phenopacket, newest first.

        Eager-loads ``changed_by_user`` so the router can render the
        actor username without lazy-loading in an async context.
        """
        stmt = (
            select(PhenopacketAudit)
            .where(PhenopacketAudit.phenopacket_id == phenopacket_id)
            .order_by(PhenopacketAudit.changed_at.desc())
            .options(selectinload(PhenopacketAudit.changed_by_user))
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    # ------------------------------------------------- debug / reporting use

    @property
    def session(self) -> AsyncSession:
        """Expose the underlying session for callers that need raw SQL.

        Used by the ``crud_related`` router for the heavy JSONB
        by-variant / by-publication queries that don't benefit from
        being wrapped in dedicated repository methods.
        """
        return self._session
