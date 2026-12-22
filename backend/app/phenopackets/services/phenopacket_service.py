"""PhenopacketService: business rules and orchestration for phenopacket CRUD.

The router and the batch importer delegate here for everything that is not
HTTP plumbing: preparing a submitted document (sanitise, stamp, canonicalize,
validate), creating a record with its first revision and audit entry, and
soft-deleting or restoring one. Edits and workflow transitions belong to
``PhenopacketStateService``.

Transactions belong to the caller: nothing here commits, and nothing rolls back
more than the savepoint it opened. Failures surface as ``ServiceError``
subclasses, which callers translate for their own audience.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.models.user import User
from app.phenopackets.models import (
    Phenopacket,
    PhenopacketCreate,
)
from app.phenopackets.repositories import PhenopacketRepository
from app.phenopackets.services.state_service import PhenopacketStateService
from app.phenopackets.validation.domain import DomainValidator
from app.phenopackets.validator import (
    PhenopacketSanitizer,
    PhenopacketValidator,
    storage_errors,
)
from app.utils.audit import create_audit_entry

logger = logging.getLogger(__name__)

_SYSTEM_ACTOR_USERNAME = "system"
_SYSTEM_ACTOR_EMAIL = "system@hnf1b-db.local"
_SYSTEM_ACTOR_PASSWORD_HASH = (
    "$argon2id$v=19$m=19456,t=2,p=1$0000000000000000$"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
)


# =============================================================================
# Service-level error hierarchy
# =============================================================================


class ServiceError(Exception):
    """Base class for errors raised by :class:`PhenopacketService`."""


class ServiceNotFound(ServiceError):
    """Raised when the requested phenopacket does not exist or is soft-deleted."""


class ServiceValidationError(ServiceError):
    """Raised when sanitised input fails schema validation.

    Carries the ``errors`` dict produced by ``PhenopacketValidator``.
    """

    def __init__(self, errors: Any) -> None:
        """Wire the validator errors dict into the exception state."""
        super().__init__("Phenopacket failed validation")
        self.errors = errors


class ServiceConflict(ServiceError):
    """Raised for 409 situations.

    ``detail`` is the structured JSON payload the HTTP layer will use
    as the ``HTTPException.detail``. ``code`` distinguishes the two
    flavours callers care about:

    - ``"duplicate_id"``    → request tried to create a phenopacket with
      an id that already exists (soft-deleted records keep their id)
    - ``"revision_mismatch"`` → optimistic locking failed
    - ``"not_deleted"``     → restore was asked for a record that is live
    """

    def __init__(self, detail: Any, *, code: str) -> None:
        """Wire the structured payload and a short code into the exception."""
        super().__init__(str(detail))
        self.detail = detail
        self.code = code


class ServiceDatabaseError(ServiceError):
    """Raised for database failures that no caller input explains.

    The message is safe to show: SQL and parameters go to the log only.
    """


def deleted_id_message(phenopacket_id: str) -> str:
    """Return the message for an id that a soft-deleted record still holds."""
    return (
        f"Phenopacket with ID '{phenopacket_id}' already exists but was deleted; "
        "an administrator can restore it"
    )


def stamp_curated_at(sanitized: Dict[str, Any]) -> None:
    """Overwrite ``hnf1bCuration.curatedAt`` with the server clock, in place.

    Curation console design spec §3.6: ``ReviewDate`` /
    ``hnf1bCuration.curatedAt`` must be "auto-stamped, server clock", not
    client-stamped. The curation console (plan Task 8,
    ``PhenopacketCreateEdit.vue``'s ``stampCuration()``) still sets a client
    ``Date.toISOString()`` value before submit -- that value is harmless
    (it's overwritten here) and keeps the console's own optimistic UI
    working before the round-trip completes -- but the persisted value must
    come from the server so it cannot be forged or skewed by the caller's
    clock, exactly like an HTTP request's own timestamp would be.

    Deliberately narrow: only touches a block that is already present in
    the sanitized payload. Never synthesizes an ``hnf1bCuration`` block for
    a caller that submitted none (e.g. non-curation writers), and never
    touches ``curatedBy`` or any other field -- those are out of scope for
    this task (plan Task 9 §c). The v2 source ledger has no ``curatedAt``
    either: its closed schema stamps each correction instead.
    """
    block = sanitized.get("hnf1bCuration")
    if isinstance(block, dict) and "observationsById" not in block:
        block["curatedAt"] = datetime.now(timezone.utc).isoformat()


# =============================================================================
# Service class
# =============================================================================


class PhenopacketService:
    """Business-logic layer for phenopacket create / update / delete."""

    def __init__(
        self,
        repo: PhenopacketRepository,
        background_tasks: Any | None = None,
    ) -> None:
        """Wire the service to a repository (which owns the db session)."""
        self._repo = repo
        self.background_tasks = background_tasks
        self._validator = PhenopacketValidator()
        self._sanitizer = PhenopacketSanitizer()

    async def _resolve_revision_actor(self, actor_id: Optional[int]) -> User:
        """Return an attributable actor for an immutable revision.

        API requests provide a real user id.  The legacy service API also
        permits batch callers to pass ``None``; those writes are attributed to
        the disabled, non-login ``system`` user rather than creating an
        invalid anonymous revision.  The upsert is safe when two import
        workers initialise a previously empty database concurrently.
        """
        if actor_id is None:
            actor_id = await self._system_actor_id()
        actor = await self._repo.session.get(User, actor_id)
        if actor is None:
            raise ServiceDatabaseError("revision actor could not be resolved")
        return actor

    async def _system_actor_id(self) -> int:
        """Return the id of the disabled ``system`` user, creating it if needed."""
        stmt = (
            insert(User)
            .values(
                username=_SYSTEM_ACTOR_USERNAME,
                email=_SYSTEM_ACTOR_EMAIL,
                hashed_password=_SYSTEM_ACTOR_PASSWORD_HASH,
                full_name="System",
                role="admin",
                is_active=False,
                is_verified=True,
                is_fixture_user=False,
            )
            .on_conflict_do_nothing(index_elements=[User.username])
            .returning(User.id)
        )
        created_id = (await self._repo.session.execute(stmt)).scalar_one_or_none()
        if created_id is not None:
            return int(created_id)

        existing_id = await self._repo.session.scalar(
            select(User.id).where(User.username == _SYSTEM_ACTOR_USERNAME)
        )
        if existing_id is None:
            raise ServiceDatabaseError("system actor could not be resolved")
        return int(existing_id)

    async def get(
        self, phenopacket_id: str, *, include_deleted: bool = False
    ) -> Optional[Phenopacket]:
        """Fetch a phenopacket by id through the service layer.

        Thin pass-through to :meth:`PhenopacketRepository.get_by_id`
        that gives callers a service-level read API so they don't have
        to reach into the repository directly. ``include_deleted=True``
        also returns soft-deleted rows — used by the audit/timeline
        views that still want to render history for deleted items.
        """
        return await self._repo.get_by_id(
            phenopacket_id, include_deleted=include_deleted
        )

    async def prepare(
        self, document: Dict[str, Any], *, expected_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Turn a submitted document into the exact content to persist.

        Create, legacy edit, and both batch-import modes go through here, so a
        dry run cannot accept a document that the live run then refuses.

        Args:
            document: Untrusted phenopacket document; never modified.
            expected_id: Id the document must carry when it replaces a record.

        Raises:
            ServiceValidationError: The document cannot be persisted.
        """
        try:
            sanitized = self._check_document(document, expected_id)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            # The checks assume the general shape of a phenopacket, so a string
            # where they expect a list raises. That is the client's error.
            logger.warning("Document could not be checked", exc_info=True)
            raise ServiceValidationError(
                ["Validation error: the document structure is not supported"]
            ) from exc
        # Reference-data checks that need the database (spec §4.5).
        domain_errors = await DomainValidator(self._repo.session).validate(sanitized)
        if domain_errors:
            raise ServiceValidationError(domain_errors)
        return sanitized

    def _check_document(
        self, document: Dict[str, Any], expected_id: Optional[str]
    ) -> Dict[str, Any]:
        """Run the checks of :meth:`prepare` that need no database."""
        sanitized = self._sanitizer.sanitize_phenopacket(document)
        errors = storage_errors(sanitized)
        if errors:
            raise ServiceValidationError(errors)
        stamp_curated_at(sanitized)
        try:
            sanitized = PhenopacketStateService._canonicalize_for_persistence(
                sanitized, publish=False
            )
        except PhenopacketStateService.InvalidTransition as exc:
            raise ServiceValidationError([str(exc)]) from exc
        errors = self._validator.validate(sanitized)
        if errors:
            raise ServiceValidationError(errors)
        if expected_id is None and sanitized["id"] != sanitized["id"].strip():
            # "P1 " would become a second record for the person behind "P1".
            raise ServiceValidationError(["id: must not start or end with whitespace"])
        if expected_id is not None and sanitized["id"] != expected_id:
            raise ServiceValidationError(
                [f"id: must match the record being updated ({expected_id})"]
            )
        return sanitized

    async def create(
        self,
        payload: PhenopacketCreate,
        *,
        actor_id: Optional[int],
    ) -> Phenopacket:
        """Validate a document and create its record.

        The ``actor_id`` is the authenticated user's ``users.id``.
        Nullable so batch import scripts can pass ``None`` for
        unattributed system inserts.

        Raises:
        ------
        ServiceValidationError
            The document cannot be persisted; see :meth:`prepare`.
        ServiceConflict (code="duplicate_id")
            A live or soft-deleted phenopacket already uses the id.
        ServiceDatabaseError
            Any other database error.
        """
        document = await self.prepare(payload.phenopacket)
        phenopacket = await self.insert_prepared(document, actor_id=actor_id)
        self._schedule_search_refresh()
        # Re-fetch via the repository so the actor FK relationships are
        # eager-loaded for the response renderer.
        reloaded = await self._repo.get_by_id(document["id"])
        return reloaded if reloaded is not None else phenopacket

    async def insert_prepared(
        self, document: Dict[str, Any], *, actor_id: Optional[int]
    ) -> Phenopacket:
        """Insert a :meth:`prepare` result with its first revision and audit row.

        Runs in its own savepoint. On failure only this record is undone, so
        earlier rows of the caller's transaction survive.
        """
        session = self._repo.session
        try:
            async with session.begin_nested():
                actor = await self._resolve_revision_actor(actor_id)
                phenopacket = Phenopacket(
                    phenopacket_id=document["id"],
                    phenopacket=document,
                    # ``_append_revision`` advances this to 1.
                    revision=0,
                    created_by_id=actor_id,
                    draft_owner_id=actor.id,
                )
                self._repo.add(phenopacket)
                await session.flush()
                revision = await PhenopacketStateService(session)._append_revision(
                    phenopacket,
                    state="draft",
                    content=document,
                    change_patch=None,
                    change_reason="Initial creation",
                    actor=actor,
                    from_state=None,
                    to_state="draft",
                    event_type="created",
                )
                phenopacket.editing_revision_id = revision.id
                await create_audit_entry(
                    db=session,
                    phenopacket_id=phenopacket.phenopacket_id,
                    action="CREATE",
                    old_value=None,
                    new_value=document,
                    changed_by_id=actor_id,
                    change_reason="Initial creation",
                )
                await self._repo.flush_and_refresh(phenopacket)
        except IntegrityError as exc:
            # Postgres SQLSTATE 23505 = unique_violation (PEP 249 compliant).
            # Prefer the structured sqlstate over substring matching because
            # error text varies across locales and driver versions.
            sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
            if sqlstate == "23505":
                raise await self._duplicate_id_conflict(document["id"]) from exc
            raise self._database_error("create", document["id"], exc) from exc
        except (SQLAlchemyError, ValueError) as exc:
            # ``create_audit_entry`` reports a missing audit row as ValueError.
            raise self._database_error("create", document["id"], exc) from exc
        return phenopacket

    async def _duplicate_id_conflict(self, phenopacket_id: str) -> ServiceConflict:
        """Explain an id collision, including with a record nobody can see."""
        existing = await self._repo.get_by_id(phenopacket_id, include_deleted=True)
        if existing is not None and existing.deleted_at is not None:
            detail = deleted_id_message(phenopacket_id)
        else:
            detail = f"Phenopacket with ID '{phenopacket_id}' already exists"
        return ServiceConflict(detail, code="duplicate_id")

    @staticmethod
    def _database_error(
        operation: str, phenopacket_id: str, exc: Exception
    ) -> ServiceDatabaseError:
        """Log the cause and return an error that carries no SQL."""
        logger.error(
            "Failed to %s phenopacket %s", operation, phenopacket_id, exc_info=exc
        )
        return ServiceDatabaseError(
            f"Database error: could not {operation} the phenopacket"
        )

    def _schedule_search_refresh(self) -> None:
        """Queue a materialized-view refresh when the caller supplied a queue."""
        if self.background_tasks is not None and hasattr(
            self.background_tasks, "add_task"
        ):
            from app.search.mv_refresh import schedule_refresh_if_stale

            self.background_tasks.add_task(schedule_refresh_if_stale)

    async def _lock_for_lifecycle_change(
        self, phenopacket_id: str
    ) -> Optional[Phenopacket]:
        """Lock one record, soft-deleted or not, and read its current row."""
        stmt = (
            select(Phenopacket)
            .where(Phenopacket.phenopacket_id == phenopacket_id)
            .with_for_update()
            .execution_options(populate_existing=True, include_deleted=True)
        )
        return (await self._repo.session.execute(stmt)).scalar_one_or_none()

    @staticmethod
    def _require_revision(phenopacket: Phenopacket, expected_revision: int) -> None:
        """Raise when the caller acted on an outdated revision."""
        if phenopacket.revision != expected_revision:
            raise ServiceConflict(
                {
                    "error": "Conflict detected",
                    "message": (
                        f"Phenopacket was modified by another user. "
                        f"Expected revision {expected_revision}, "
                        f"but current revision is {phenopacket.revision}"
                    ),
                    "current_revision": phenopacket.revision,
                    "expected_revision": expected_revision,
                },
                code="revision_mismatch",
            )

    async def soft_delete(
        self,
        phenopacket_id: str,
        change_reason: str,
        *,
        actor_id: Optional[int],
        actor_username: Optional[str] = None,
        expected_revision: int,
    ) -> Dict[str, Any]:
        """Soft-delete a phenopacket and create an audit entry.

        Workflow state and revision pointers stay as they are, so
        :meth:`restore` brings the record back exactly as it was.

        Returns the deletion metadata the router renders directly:
        ``deleted_by`` echoes ``actor_username`` for display (the persisted FK
        is ``actor_id``) and ``revision`` is what a restore has to present.

        Raises:
        ------
        ServiceNotFound
            The record is missing or already soft-deleted.
        ServiceConflict (code="revision_mismatch")
            ``expected_revision`` is not the current revision.
        ServiceDatabaseError
            Any other database error.
        """
        phenopacket = await self._lock_for_lifecycle_change(phenopacket_id)
        if phenopacket is None or phenopacket.deleted_at is not None:
            raise ServiceNotFound(
                f"Phenopacket {phenopacket_id} not found or already deleted"
            )
        self._require_revision(phenopacket, expected_revision)

        deleted_at = datetime.now(timezone.utc)
        try:
            async with self._repo.session.begin_nested():
                phenopacket.deleted_at = deleted_at
                phenopacket.deleted_by_id = actor_id
                await create_audit_entry(
                    db=self._repo.session,
                    phenopacket_id=phenopacket_id,
                    action="DELETE",
                    old_value=phenopacket.phenopacket,
                    new_value=None,
                    changed_by_id=actor_id,
                    change_reason=change_reason,
                )
        except (SQLAlchemyError, ValueError) as exc:
            raise self._database_error("delete", phenopacket_id, exc) from exc

        self._schedule_search_refresh()
        return {
            "message": f"Phenopacket {phenopacket_id} deleted successfully",
            "deleted_at": deleted_at.isoformat(),
            "deleted_by": actor_username,
            "revision": expected_revision,
        }

    async def restore(
        self,
        phenopacket_id: str,
        change_reason: str,
        *,
        actor_id: int,
        expected_revision: int,
    ) -> Phenopacket:
        """Undo a soft delete and record who did it (spec invariant I7).

        Only the deletion marker changes. A record that was published is public
        again at once, and an open draft continues with its owner.

        Raises:
        ------
        ServiceNotFound
            No record, live or deleted, has this id.
        ServiceConflict
            ``not_deleted`` when the record is live, ``revision_mismatch`` when
            ``expected_revision`` is not the current revision.
        ServiceDatabaseError
            Any other database error.
        """
        phenopacket = await self._lock_for_lifecycle_change(phenopacket_id)
        if phenopacket is None:
            raise ServiceNotFound(f"Phenopacket {phenopacket_id} not found")
        if phenopacket.deleted_at is None:
            raise ServiceConflict(
                {
                    "code": "not_deleted",
                    "message": f"Phenopacket {phenopacket_id} is not deleted",
                },
                code="not_deleted",
            )
        self._require_revision(phenopacket, expected_revision)

        try:
            async with self._repo.session.begin_nested():
                phenopacket.deleted_at = None
                phenopacket.deleted_by_id = None
                await create_audit_entry(
                    db=self._repo.session,
                    phenopacket_id=phenopacket_id,
                    action="RESTORE",
                    old_value=None,
                    new_value=phenopacket.phenopacket,
                    changed_by_id=actor_id,
                    change_reason=change_reason,
                )
        except (SQLAlchemyError, ValueError) as exc:
            raise self._database_error("restore", phenopacket_id, exc) from exc

        self._schedule_search_refresh()
        reloaded = await self._repo.get_by_id(phenopacket_id)
        return reloaded if reloaded is not None else phenopacket
