"""PhenopacketStateService — the §6 transaction sequences and draft discard.

Every public method acquires ``SELECT ... FOR UPDATE`` on the phenopacket row,
checks the optimistic lock, and stages one append-only revision. Callers own
the surrounding transaction and are solely responsible for committing.

Spec reference:
  .planning/specs/2026-04-12-wave-7-d1-state-machine-design.md §6.
"""

from __future__ import annotations

import hashlib
import json
import logging
from copy import deepcopy
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.comments.models import Comment
from app.models.user import User
from app.phenopackets.models import (
    ApprovalAttestation,
    Phenopacket,
    PhenopacketRevision,
)
from app.phenopackets.review.policy import ReviewPolicy, ReviewPolicyError
from app.phenopackets.services.revision_ledger import (
    build_ledger_v2_payload,
    content_sha256,
    ledger_sha256,
    published_origin_id,
)
from app.phenopackets.services.transitions import (
    DISCARDABLE_STATES,
    Role,
    State,
    TransitionError,
    check_transition,
)
from app.utils.audit import compute_json_patch

logger = logging.getLogger(__name__)


class PhenopacketStateService:
    """All state transitions and clone-to-draft logic for phenopackets."""

    # ------------------------------------------------------------------
    # Custom exceptions (raised instead of HTTP codes — callers translate)
    # ------------------------------------------------------------------

    class InvalidTransition(Exception):
        """Guard-matrix violation, or no approved row found at publish."""

    class RevisionMismatch(Exception):
        """Optimistic-lock failure: expected_revision != current revision."""

    class ReviewRevisionMismatch(Exception):
        """The nominated immutable review snapshot is no longer active or exact."""

    class InvalidRationale(Exception):
        """A transition rationale is empty after normalization or too long."""

    class AttestationRequired(Exception):
        """Approval lacks the affirmative independent-review attestations."""

    class EditInProgress(Exception):
        """Record already has a clone-to-draft edit open (editing_revision_id set)."""

    class ForbiddenNotOwner(Exception):
        """Curator is not the draft owner and not admin."""

    class RecordNotFound(Exception):
        """Record does not exist anymore by the time the mutation acquires its lock."""

    # ------------------------------------------------------------------

    def __init__(
        self,
        db: AsyncSession,
        background_tasks: Any | None = None,
    ) -> None:
        """Initialise with an async database session and optional background tasks."""
        self.db = db
        self.background_tasks = background_tasks

    @staticmethod
    def _canonicalize_for_persistence(
        content: dict[str, Any], *, publish: bool = False
    ) -> dict[str, Any]:
        """Apply Lane A's v2 projection adapter when it is available.

        The adapter is intentionally imported lazily: this state-machine
        branch remains independently runnable until the curation package is
        integrated, and adapter-defined legacy packets are copied unchanged.
        """
        try:
            from app.phenopackets.curation.adapters import (
                CurationProjectionError,
                canonicalize_curation_document,
            )
        except ModuleNotFoundError as exc:
            if exc.name in {
                "app.phenopackets.curation",
                "app.phenopackets.curation.adapters",
            }:
                return deepcopy(content)
            raise

        try:
            return canonicalize_curation_document(content, publish=publish)
        except CurationProjectionError as exc:
            raise PhenopacketStateService.InvalidTransition(
                f"invalid curation projection: {exc}"
            ) from exc

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _lock_and_check(
        self, record_id: UUID, expected_revision: int
    ) -> Phenopacket:
        """Lock the phenopacket row FOR UPDATE and validate optimistic lock."""
        # The previous state-machine operation may have assigned the working
        # copy or pointer after its own revision insert.  Flush those caller-
        # owned pending assignments before ``populate_existing`` refreshes the
        # locked row, otherwise a second operation in the same transaction can
        # silently discard its own in-flight state.
        await self.db.flush()
        stmt = (
            select(Phenopacket)
            .where(
                Phenopacket.id == record_id,
                Phenopacket.deleted_at.is_(None),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        pp = (await self.db.execute(stmt)).scalar_one_or_none()
        if pp is None:
            raise self.RecordNotFound(f"Phenopacket {record_id!r} not found")
        if pp.revision != expected_revision:
            raise self.RevisionMismatch(
                f"expected revision {expected_revision}, current is {pp.revision}"
            )
        return pp

    def _is_owner(self, pp: Phenopacket, actor: User) -> bool:
        """True when actor's id matches draft_owner_id (and owner is set)."""
        return pp.draft_owner_id is not None and pp.draft_owner_id == actor.id

    async def _latest_revision_row(self, record_id: UUID) -> PhenopacketRevision | None:
        """Return the most-recent revision row for this record, or None."""
        result = await self.db.execute(
            select(PhenopacketRevision)
            .where(PhenopacketRevision.record_id == record_id)
            .order_by(PhenopacketRevision.revision_number.desc())
            .limit(1)
        )
        return result.scalars().first()

    async def _append_revision(
        self,
        pp: Phenopacket,
        *,
        state: str,
        content: dict[str, Any],
        change_patch: list[dict[str, Any]] | None,
        change_reason: str,
        actor: User,
        from_state: str | None,
        to_state: str,
        event_type: str,
        parent_revision_id: int | None = None,
        import_run_id: UUID | None = None,
        decision_metadata: dict[str, Any] | None = None,
    ) -> PhenopacketRevision:
        """Append and flush a revision; never update historical revision rows.

        ``from_state`` is ``None`` only for the revision that creates a record,
        so any other call also marks ``actor`` as the record's last editor.
        """
        parent = parent_revision_id
        if parent is None:
            latest = await self._latest_revision_row(pp.id)
            parent = latest.id if latest is not None else None
        pp.revision += 1
        if from_state is not None:
            pp.updated_by_id = actor.id
        curation = content.get("hnf1bCuration", {})
        projection_payload = {
            field: content.get(field)
            for field in (
                "id",
                "subject",
                "phenotypicFeatures",
                "diseases",
                "interpretations",
                "measurements",
                "metaData",
            )
            if field in content
        }
        projection_hash = hashlib.sha256(
            json.dumps(
                projection_payload, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
        full_content_sha256 = content_sha256(content)
        ledger_payload = build_ledger_v2_payload(
            parent_revision_id=parent,
            revision_number=pp.revision,
            state=state,
            event_type=event_type,
            from_state=from_state,
            to_state=to_state,
            change_reason=change_reason,
            change_patch=change_patch,
            content_sha256=full_content_sha256,
            projection_hash=projection_hash,
            actor_id=actor.id,
            actor_role=actor.role,
            decision_metadata=decision_metadata,
        )
        revision = PhenopacketRevision(
            record_id=pp.id,
            parent_revision_id=parent,
            revision_number=pp.revision,
            state=state,
            content_jsonb=content,
            change_patch=change_patch,
            change_reason=change_reason,
            actor_id=actor.id,
            import_run_id=import_run_id,
            from_state=from_state,
            to_state=to_state,
            event_type=event_type,
            profile_schema_version=str(curation.get("schemaVersion", "legacy")),
            projection_version=str(
                curation.get("projection", {}).get("algorithmVersion", "legacy")
            ),
            ledger_hash=ledger_sha256(ledger_payload),
            projection_hash=projection_hash,
            actor_role=actor.role,
            decision_metadata=decision_metadata,
            content_sha256=full_content_sha256,
            ledger_version=2,
        )
        self.db.add(revision)
        await self.db.flush()
        return revision

    async def _effective_state(self, pp: Phenopacket) -> State:
        """Return the state governing edit-cycle decisions for this phenopacket.

        Spec invariant I9 — pure function of (pp.state, editing_revision_id,
        editing revision's state). If editing_revision_id is set, the
        referenced revision row's state is authoritative; otherwise pp.state.
        """
        if pp.editing_revision_id is None:
            return cast(State, pp.state)
        rev = (
            await self.db.execute(
                select(PhenopacketRevision).where(
                    PhenopacketRevision.id == pp.editing_revision_id
                )
            )
        ).scalar_one()
        return cast(State, rev.state)

    # ------------------------------------------------------------------
    # §6.1 — Clone-to-draft (published) or in-place edit (draft / changes_requested)
    # ------------------------------------------------------------------

    async def edit_record(
        self,
        record_id: UUID,
        *,
        new_content: dict[str, Any],
        change_reason: str,
        expected_revision: int,
        actor: User,
        import_run_id: UUID | None = None,
    ) -> Phenopacket:
        """Save new content to a phenopacket.

        Dispatches on the effective state (spec §4.2.1):
        - effective == 'published' (editing_revision_id IS NULL) → §6.1 clone-to-draft.
        - effective ∈ {draft, changes_requested}                 → §6.3 in-place save.
        - effective ∈ {in_review, approved}                      → 409 edit_forbidden.
        - effective == 'archived'                          → 409 invalid_transition.
        """
        pp = await self._lock_and_check(record_id, expected_revision)
        new_content = self._canonicalize_for_persistence(new_content)
        effective = await self._effective_state(pp)

        if effective == "published":
            return await self._clone_to_draft(
                pp, new_content, change_reason, actor, import_run_id=import_run_id
            )

        if effective in ("draft", "changes_requested"):
            return await self._inplace_save(
                pp, new_content, change_reason, actor, import_run_id=import_run_id
            )

        if effective in ("in_review", "approved"):
            raise self.InvalidTransition(
                f"cannot edit a record whose effective state is {effective!r};"
                " withdraw or resubmit first"
            )

        # archived
        raise self.InvalidTransition(
            f"cannot edit a record whose effective state is {effective!r}"
        )

    async def _clone_to_draft(
        self,
        pp: Phenopacket,
        new_content: dict[str, Any],
        change_reason: str,
        actor: User,
        *,
        import_run_id: UUID | None = None,
    ) -> Phenopacket:
        """§6.1 transaction: insert a draft revision row, update working copy."""
        if pp.editing_revision_id is not None:
            raise self.EditInProgress(
                f"record already has an in-progress edit "
                f"(editing_revision_id={pp.editing_revision_id})"
            )

        # Compute patch from public head content
        head_row = (
            await self.db.execute(
                select(PhenopacketRevision).where(
                    PhenopacketRevision.id == pp.head_published_revision_id
                )
            )
        ).scalar_one()
        patch = compute_json_patch(head_row.content_jsonb, new_content)

        rev = await self._append_revision(
            pp,
            state="draft",
            content=new_content,
            change_patch=patch,
            change_reason=change_reason,
            actor=actor,
            from_state="published",
            to_state="draft",
            event_type="draft_created",
            import_run_id=import_run_id,
        )

        # pp.phenopacket is NOT overwritten when cloning an already-published
        # phenopacket. It continues to hold the head_published_revision content
        # so stored generated columns (features_count, has_variant, search_vector)
        # and Materialized Views never leak uncommitted draft changes (DATA-04).
        # Curator working copies are served from editing_revision.content_jsonb.
        pp.editing_revision_id = rev.id
        pp.editing_revision = rev
        pp.draft_owner_id = actor.id
        # state stays 'published'; head_published_revision_id unchanged

        return pp

    async def _inplace_save(
        self,
        pp: Phenopacket,
        new_content: dict[str, Any],
        change_reason: str,
        actor: User,
        *,
        import_run_id: UUID | None = None,
    ) -> Phenopacket:
        """§6.3 transaction: bump revision + overwrite working copy, no new row."""
        # Ownership check — §6.3: actor must be owner OR admin; no NULL carve-out.
        # _is_owner() returns False when draft_owner_id is None, so NULL-owner
        # drafts are correctly rejected for non-admin curators.
        not_admin = actor.role != "admin"
        if not_admin and not self._is_owner(pp, actor):
            raise self.ForbiddenNotOwner(
                f"actor {actor.id} is not the draft owner ({pp.draft_owner_id})"
            )

        previous = await self._latest_revision_row(pp.id)
        patch = (
            compute_json_patch(previous.content_jsonb, new_content)
            if previous is not None
            else None
        )
        revision = await self._append_revision(
            pp,
            state=await self._effective_state(pp),
            content=new_content,
            change_patch=patch,
            change_reason=change_reason,
            actor=actor,
            from_state=await self._effective_state(pp),
            to_state=await self._effective_state(pp),
            event_type="draft_saved",
            import_run_id=import_run_id,
        )
        if pp.head_published_revision_id is None:
            pp.phenopacket = new_content
        pp.editing_revision_id = revision.id
        pp.editing_revision = revision
        return pp

    # ------------------------------------------------------------------
    # §6.2 + §6.4 — State transitions
    # ------------------------------------------------------------------

    async def transition(
        self,
        record_id: UUID,
        *,
        to_state: str,
        reason: str,
        expected_revision: int,
        actor: User,
        candidate_revision_id: int | None = None,
        candidate_content_sha256: str | None = None,
        approved_revision_id: int | None = None,
        approved_content_sha256: str | None = None,
        attestation: ApprovalAttestation | None = None,
    ) -> tuple[Phenopacket, PhenopacketRevision]:
        """Perform a state transition per the §4.1 guard matrix.

        Delegates to :meth:`_publish` for ``to_state='published'`` (§6.2).
        All other transitions follow the §6.4 simple-transition path.
        """
        reason = self._normalized_rationale(reason)
        if to_state == "approved" and not isinstance(attestation, ApprovalAttestation):
            raise self.AttestationRequired(
                "Approval requires affirmative independent-review and "
                "no-conflict attestations."
            )
        pp = await self._lock_and_check(record_id, expected_revision)

        # §4.2.1: guard matrix reads the *effective* state (revision row if a
        # clone-to-draft edit is in flight, pp.state otherwise) so that a
        # cloned draft whose pp.state is still 'published' can advance through
        # the review cycle.
        effective = await self._effective_state(pp)
        try:
            check_transition(
                cast(State, effective),
                cast(State, to_state),
                role=cast(Role, actor.role),
                is_owner=self._is_owner(pp, actor),
            )
        except TransitionError as exc:
            if exc.code == "invalid_transition":
                raise self.InvalidTransition(str(exc)) from exc
            if exc.code == "forbidden_not_owner":
                raise self.ForbiddenNotOwner(str(exc)) from exc
            # forbidden_role
            raise PermissionError(str(exc)) from exc

        if to_state == "approved":
            return await self._approve(
                pp,
                reason,
                actor,
                candidate_revision_id=candidate_revision_id,
                candidate_content_sha256=candidate_content_sha256,
                attestation=attestation,
            )

        if (effective, to_state) in {
            ("in_review", "changes_requested"),
            ("approved", "changes_requested"),
        }:
            candidate = await self._active_review_candidate(pp)
            await ReviewPolicy.require_independent_reviewer(
                self.db,
                pp,
                candidate,
                actor,
                0,
                action="request_changes",
            )

        if to_state == "published":
            res = await self._publish(
                pp,
                reason,
                actor,
                approved_revision_id=approved_revision_id,
                approved_content_sha256=approved_content_sha256,
            )
        else:
            res = await self._simple_transition(pp, to_state, reason, actor)

        if self.background_tasks is not None and hasattr(
            self.background_tasks, "add_task"
        ):
            if to_state in ("published", "archived"):
                from app.search.mv_refresh import schedule_refresh_if_stale

                self.background_tasks.add_task(schedule_refresh_if_stale)

        return res

    async def _approve(
        self,
        pp: Phenopacket,
        reason: str,
        actor: User,
        *,
        candidate_revision_id: int | None,
        candidate_content_sha256: str | None,
        attestation: ApprovalAttestation | None,
    ) -> tuple[Phenopacket, PhenopacketRevision]:
        """Approve the exact active canonical candidate under the record lock."""
        if (
            candidate_revision_id is None
            or candidate_content_sha256 is None
            or attestation is None
            or pp.editing_revision_id != candidate_revision_id
        ):
            raise self.ReviewRevisionMismatch(
                "active review candidate does not match the nominated snapshot"
            )

        candidate = (
            await self.db.execute(
                select(PhenopacketRevision).where(
                    PhenopacketRevision.id == candidate_revision_id,
                    PhenopacketRevision.record_id == pp.id,
                    PhenopacketRevision.state == "in_review",
                )
            )
        ).scalar_one_or_none()
        if candidate is None:
            raise self.ReviewRevisionMismatch(
                "active review candidate does not match the nominated snapshot"
            )
        actual_digest = content_sha256(candidate.content_jsonb)
        if (
            candidate.content_sha256 != actual_digest
            or candidate_content_sha256 != actual_digest
        ):
            raise self.ReviewRevisionMismatch(
                "active review candidate does not match the nominated snapshot"
            )

        unresolved_count = await self._unresolved_review_issue_count(pp)
        await ReviewPolicy.require_independent_reviewer(
            self.db,
            pp,
            candidate,
            actor,
            unresolved_count,
            action="approve",
        )

        approved_content = deepcopy(candidate.content_jsonb)
        decision_metadata = {
            "schemaVersion": 1,
            "candidate_revision_id": candidate.id,
            "candidate_content_sha256": actual_digest,
            "attestation": attestation.model_dump(mode="json"),
            "rationale": reason,
        }
        approved = await self._append_revision(
            pp,
            state="approved",
            content=approved_content,
            change_patch=compute_json_patch(pp.phenopacket, approved_content),
            change_reason=reason,
            actor=actor,
            from_state="in_review",
            to_state="approved",
            event_type="state_transition",
            parent_revision_id=candidate.id,
            decision_metadata=decision_metadata,
        )

        if pp.head_published_revision_id is None:
            pp.state = "approved"
            pp.phenopacket = approved_content
        pp.editing_revision_id = approved.id
        pp.editing_revision = approved
        return pp, approved

    async def _active_review_candidate(self, pp: Phenopacket) -> PhenopacketRevision:
        """Load the immutable submission snapshot for the active review cycle."""
        if pp.editing_revision_id is None:
            raise ReviewPolicyError(
                "review_author_unknown",
                "Reviewer independence cannot be established from the audit history.",
            )
        active = await self.db.get(PhenopacketRevision, pp.editing_revision_id)
        if active is None or active.record_id != pp.id:
            raise ReviewPolicyError(
                "review_author_unknown",
                "Reviewer independence cannot be established from the audit history.",
            )
        return await ReviewPolicy.active_candidate(self.db, pp, active)

    async def _unresolved_review_issue_count(self, pp: Phenopacket) -> int:
        """Count live unresolved blocking issues in the active edit cycle."""
        stmt = (
            select(func.count(Comment.id))
            .join(
                PhenopacketRevision,
                PhenopacketRevision.id == Comment.review_revision_id,
            )
            .where(
                Comment.record_type == "phenopacket",
                Comment.record_id == pp.id,
                Comment.review_revision_id.is_not(None),
                Comment.resolved_at.is_(None),
                Comment.deleted_at.is_(None),
                PhenopacketRevision.record_id == pp.id,
            )
        )
        if pp.head_published_revision_id is not None:
            head = await self.db.get(PhenopacketRevision, pp.head_published_revision_id)
            if head is None or head.record_id != pp.id:
                raise ReviewPolicyError(
                    "review_author_unknown",
                    "Reviewer independence cannot be established "
                    "from the audit history.",
                )
            stmt = stmt.where(
                PhenopacketRevision.revision_number > head.revision_number
            )
        return int((await self.db.execute(stmt)).scalar_one())

    async def _simple_transition(
        self,
        pp: Phenopacket,
        to_state: str,
        reason: str,
        actor: User,
    ) -> tuple[Phenopacket, PhenopacketRevision]:
        """§6.4: bump revision, snapshot working copy into a new row, advance state.

        Spec §4.2.1 — from_state reads effective state, not pp.state. pp.state
        advancement is gated by I8: only for never-published records OR on archive.
        """
        from_state = await self._effective_state(pp)

        # Determine the current working content being transitioned
        content_to_snapshot = pp.phenopacket
        if (
            pp.editing_revision_id is not None
            and pp.head_published_revision_id is not None
        ):
            editing_rev = await self.db.get(PhenopacketRevision, pp.editing_revision_id)
            if editing_rev is not None and editing_rev.content_jsonb is not None:
                content_to_snapshot = editing_rev.content_jsonb
        if to_state == "in_review":
            # Reviewers approve exactly what gets published. The canonical form
            # goes into the new snapshot only: the draft row is append-only.
            content_to_snapshot = self._canonicalize_for_persistence(
                content_to_snapshot, publish=True
            )

        # Compute the patch against the *previous transition's* content, not the
        # latest draft-in-progress row. After a clone + in-place save the latest
        # row is the draft row, whose content equals content_to_snapshot, giving an
        # empty patch. We want "content before this transition → content after."
        prev = (
            await self.db.execute(
                select(PhenopacketRevision)
                .where(
                    PhenopacketRevision.record_id == pp.id,
                    PhenopacketRevision.revision_number < pp.revision,
                )
                .order_by(PhenopacketRevision.revision_number.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        patch = (
            compute_json_patch(prev.content_jsonb, content_to_snapshot)
            if prev
            else None
        )

        rev = await self._append_revision(
            pp,
            state=to_state,
            content=content_to_snapshot,
            change_patch=patch,
            change_reason=reason,
            actor=actor,
            from_state=from_state,
            to_state=to_state,
            event_type="state_transition",
        )

        # I8: pp.state advances only for never-published records OR archive.
        if pp.head_published_revision_id is None or to_state == "archived":
            pp.state = to_state
            if pp.head_published_revision_id is None:
                pp.phenopacket = content_to_snapshot

        if to_state == "archived":
            # archive is terminal: clear both owner and edit pointer
            pp.draft_owner_id = None
            pp.editing_revision_id = None
            pp.editing_revision = None
        else:
            # Update editing_revision_id to track the in-flight snapshot.
            # draft_owner_id is preserved through submit / withdraw / resubmit
            # so the curator can continue owning through the review cycle.
            pp.editing_revision_id = rev.id
            pp.editing_revision = rev

        # Persist the projection after the immutable revision insert so any
        # same-transaction review-issue writer observes the active candidate.
        # Transaction ownership remains with the router/caller.
        await self.db.flush()
        return pp, rev

    async def discard_draft(
        self,
        record_id: UUID,
        *,
        reason: str,
        expected_revision: int,
        actor: User,
    ) -> tuple[Phenopacket, PhenopacketRevision]:
        """Abandon the open draft of a published record; public content stays.

        Appends a ``published`` revision that repeats the current head and moves
        the head pointer to it. The discarded revisions stay in the ledger, and
        because a review cycle starts after the head, their open issues and
        contributors no longer affect the next cycle.

        Only a draft still in its author's hands can go: a candidate under
        review has to be withdrawn, and an approved one reopened, first.

        Raises:
            InvalidRationale: ``reason`` is blank or too long.
            RecordNotFound: The record does not exist or is soft-deleted.
            RevisionMismatch: ``expected_revision`` is not current.
            InvalidTransition: There is no discardable draft.
            ForbiddenNotOwner: A curator does not own the draft.
        """
        reason = self._normalized_rationale(reason)
        pp = await self._lock_and_check(record_id, expected_revision)
        effective = await self._effective_state(pp)
        if pp.head_published_revision_id is None:
            raise self.InvalidTransition(
                "only a draft of a published record can be discarded"
            )
        if effective not in DISCARDABLE_STATES:
            raise self.InvalidTransition(
                f"cannot discard a draft whose effective state is {effective!r}"
            )
        if actor.role != "admin" and not self._is_owner(pp, actor):
            raise self.ForbiddenNotOwner(
                f"actor {actor.id} is not the draft owner ({pp.draft_owner_id})"
            )

        discarded = await self.db.get(PhenopacketRevision, pp.editing_revision_id)
        head = await self.db.get(PhenopacketRevision, pp.head_published_revision_id)
        assert discarded is not None and head is not None  # enforced by foreign keys
        content = deepcopy(head.content_jsonb)
        revision = await self._append_revision(
            pp,
            state="published",
            content=content,
            change_patch=compute_json_patch(discarded.content_jsonb, content),
            change_reason=reason,
            actor=actor,
            from_state=effective,
            to_state="published",
            event_type="draft_discarded",
            parent_revision_id=discarded.id,
            decision_metadata={
                "schemaVersion": 1,
                "discarded_revision_id": discarded.id,
                "published_revision_id": published_origin_id(head),
            },
        )
        pp.head_published_revision_id = revision.id
        pp.editing_revision_id = None
        pp.editing_revision = None
        pp.draft_owner_id = None
        await self.db.flush()
        return pp, revision

    def _normalized_rationale(self, reason: str) -> str:
        """Return a trimmed rationale of 1 to 500 characters or raise."""
        reason = reason.strip()
        if not reason or len(reason) > 500:
            raise self.InvalidRationale(
                "Transition rationale must contain 1 to 500 non-whitespace characters."
            )
        return reason

    async def _publish(
        self,
        pp: Phenopacket,
        reason: str,
        actor: User,
        *,
        approved_revision_id: int | None,
        approved_content_sha256: str | None,
    ) -> tuple[Phenopacket, PhenopacketRevision]:
        """§6.2 head-swap: promote the approved revision to published + head."""
        if (
            approved_revision_id is None
            or approved_content_sha256 is None
            or pp.editing_revision_id != approved_revision_id
        ):
            raise self.ReviewRevisionMismatch(
                "active approval does not match the nominated snapshot"
            )
        approved = (
            await self.db.execute(
                select(PhenopacketRevision).where(
                    PhenopacketRevision.id == approved_revision_id,
                    PhenopacketRevision.record_id == pp.id,
                    PhenopacketRevision.state == "approved",
                )
            )
        ).scalar_one_or_none()
        if approved is None:
            raise self.ReviewRevisionMismatch(
                "active approval does not match the nominated snapshot"
            )
        actual_digest = content_sha256(approved.content_jsonb)
        if (
            approved.content_sha256 != actual_digest
            or approved_content_sha256 != actual_digest
        ):
            raise self.ReviewRevisionMismatch(
                "active approval does not match the nominated snapshot"
            )

        published_content = deepcopy(approved.content_jsonb)
        published = await self._append_revision(
            pp,
            state="published",
            content=published_content,
            change_patch=compute_json_patch(pp.phenopacket, published_content),
            change_reason=reason,
            actor=actor,
            from_state="approved",
            to_state="published",
            event_type="published",
            parent_revision_id=approved.id,
        )
        pp.state = "published"
        pp.phenopacket = published_content
        pp.head_published_revision_id = published.id
        pp.editing_revision_id = None  # cleared on publish (§6.2 step 10)
        pp.editing_revision = None
        pp.draft_owner_id = None  # I5: cleared on publish

        return pp, published
