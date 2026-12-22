"""Database-backed independent-review eligibility policy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.phenopackets.models import Phenopacket, PhenopacketRevision
from app.phenopackets.review.schemas import (
    ActionCapability,
    ReviewAction,
    ReviewBlockCode,
    ReviewCapabilities,
    ReviewState,
)

DecisionAction = Literal["request_changes", "approve"]
IssueAction = Literal["create", "resolve", "reopen"]
# Events that start a never-published record. The database functions
# ``lock_phenopacket_for_resolution_event`` and ``require_independent_review_actor``
# enforce the same two lists; change them together, with a migration.
ROOT_EVENTS = ("created", "source_imported")
# Events whose actor wrote content and so cannot review the same cycle.
CONTENT_EVENTS = (*ROOT_EVENTS, "draft_created", "draft_saved")


@dataclass(frozen=True)
class ReviewPolicyFacts:
    """Precomputed actor/cycle facts for pure, bounded capability evaluation."""

    effective_state: ReviewState
    owner_id: int | None
    submitter_id: int | None
    actor_contributed: bool
    unresolved_count: int
    candidate_is_active: bool = True
    authors_known: bool = True


class ReviewPolicyError(PermissionError):
    """Typed, content-free independent-review denial."""

    def __init__(
        self,
        code: ReviewBlockCode,
        message: str,
        context: dict[str, Any] | None = None,
    ) -> None:
        """Initialize a stable denial suitable for router translation."""
        super().__init__(message)
        self.code = code
        self.message = message
        self.context = context or {}


class ReviewPolicy:
    """Evaluate reviewer independence from immutable server-side audit rows."""

    _MESSAGES: dict[ReviewBlockCode, str] = {
        "self_review_forbidden": "The draft owner cannot review this candidate.",
        "reviewer_submitted": "The candidate submitter cannot review it.",
        "reviewer_contributed": (
            "A content contributor in this edit cycle cannot review the candidate."
        ),
        "review_author_unknown": (
            "Reviewer independence cannot be established from the audit history."
        ),
        "unresolved_review_issues": (
            "All blocking review issues must be resolved before approval."
        ),
        "review_closed": "This candidate is not open for the requested review action.",
    }

    @classmethod
    def evaluate_facts(
        cls, actor: User, facts: ReviewPolicyFacts
    ) -> ReviewCapabilities:
        """Evaluate review decisions without issuing database statements."""
        if not actor.is_active or actor.role not in ("curator", "admin"):
            return ReviewCapabilities(actions=[])

        blockers = cls._fact_blockers(actor, facts)
        actions: list[ActionCapability] = []
        if facts.effective_state == "in_review":
            actions.append(cls._capability("request_changes", blockers))
            approval_blockers = list(blockers)
            if facts.unresolved_count > 0:
                approval_blockers.append("unresolved_review_issues")
            actions.append(cls._capability("approve", approval_blockers))
            if actor.role == "admin" or (
                facts.owner_id is not None and actor.id == facts.owner_id
            ):
                actions.append(cls._capability("withdraw", []))
        elif facts.effective_state == "approved":
            actions.append(cls._capability("request_changes", blockers))
            if actor.role == "admin":
                actions.append(cls._capability("publish", []))
        else:
            actions.extend(
                [
                    cls._capability("request_changes", ["review_closed"]),
                    cls._capability("approve", ["review_closed"]),
                ]
            )
        return ReviewCapabilities(actions=actions)

    @classmethod
    def issue_capability_from_facts(
        cls,
        actor: User,
        facts: ReviewPolicyFacts,
        *,
        action: Literal["create_issue", "resolve", "reopen"],
        issue_is_current: bool = True,
    ) -> ActionCapability:
        """Evaluate one issue action from already-loaded review facts."""
        allowed_states = (
            {"in_review"}
            if action == "create_issue"
            else {"in_review", "changes_requested"}
        )
        if (
            not actor.is_active
            or actor.role not in ("curator", "admin")
            or facts.effective_state not in allowed_states
            or not issue_is_current
        ):
            return cls._capability(action, ["review_closed"])
        return cls._capability(action, cls._fact_blockers(actor, facts))

    @staticmethod
    def _fact_blockers(actor: User, facts: ReviewPolicyFacts) -> list[ReviewBlockCode]:
        """Return stable independence blockers from immutable precomputed facts."""
        if (
            not facts.authors_known
            or facts.owner_id is None
            or facts.submitter_id is None
        ):
            return ["review_author_unknown"]
        if not facts.candidate_is_active:
            return ["review_closed"]
        blockers: list[ReviewBlockCode] = []
        if actor.id == facts.owner_id:
            blockers.append("self_review_forbidden")
        if actor.id == facts.submitter_id:
            blockers.append("reviewer_submitted")
        if facts.actor_contributed:
            blockers.append("reviewer_contributed")
        return blockers

    @classmethod
    async def evaluate(
        cls,
        db: AsyncSession,
        phenopacket: Phenopacket,
        candidate_revision: PhenopacketRevision,
        actor: User,
        unresolved_count: int,
    ) -> ReviewCapabilities:
        """Return ordered capabilities without exposing candidate content.

        Args:
            db: Transaction-bound async session.
            phenopacket: Locked record whose active cycle is being evaluated.
            candidate_revision: Immutable ``in_review`` submission snapshot.
            actor: Authenticated actor.
            unresolved_count: Server-derived active-cycle blocking issue count.

        Returns:
            Actor-specific ordered review capabilities.
        """
        if not actor.is_active or actor.role not in ("curator", "admin"):
            return ReviewCapabilities(actions=[])

        effective_state, active_revision = await cls._effective_review_state(
            db, phenopacket
        )
        cycle_start = await cls._cycle_start_revision(db, phenopacket)
        candidate_ancestry_unknown = False
        try:
            expected_candidate = await cls.active_candidate(
                db, phenopacket, active_revision
            )
        except ReviewPolicyError as exc:
            expected_candidate = None
            candidate_ancestry_unknown = exc.code == "review_author_unknown"
        candidate_is_active = (
            expected_candidate is not None
            and expected_candidate.id == candidate_revision.id
        )

        ancestry_unknown = (
            candidate_ancestry_unknown
            or cycle_start is False
            or (
                cycle_start is not None
                and candidate_revision.revision_number <= cycle_start
            )
        )
        if phenopacket.draft_owner_id is None or ancestry_unknown:
            common_blockers: list[ReviewBlockCode] = ["review_author_unknown"]
        elif not candidate_is_active:
            common_blockers = ["review_closed"]
        else:
            common_blockers = await cls._independence_blockers(
                db, phenopacket, candidate_revision, actor
            )

        actions: list[ActionCapability] = []
        if effective_state == "in_review":
            actions.append(cls._capability("request_changes", common_blockers))
            approval_blockers = list(common_blockers)
            if unresolved_count > 0:
                approval_blockers.append("unresolved_review_issues")
            actions.append(cls._capability("approve", approval_blockers))
            if actor.role == "admin" or (
                phenopacket.draft_owner_id is not None
                and actor.id == phenopacket.draft_owner_id
            ):
                actions.append(cls._capability("withdraw", []))
        elif effective_state == "approved":
            actions.append(cls._capability("request_changes", common_blockers))
            if actor.role == "admin":
                actions.append(cls._capability("publish", []))
        else:
            actions.extend(
                [
                    cls._capability("request_changes", ["review_closed"]),
                    cls._capability("approve", ["review_closed"]),
                ]
            )

        return ReviewCapabilities(actions=actions)

    @classmethod
    async def require_independent_reviewer(
        cls,
        db: AsyncSession,
        phenopacket: Phenopacket,
        candidate_revision: PhenopacketRevision,
        actor: User,
        unresolved_count: int,
        *,
        action: DecisionAction,
    ) -> None:
        """Require one allowed independent-review decision capability.

        Raises:
            ReviewPolicyError: With the first stable blocker code and safe context.
        """
        capabilities = await cls.evaluate(
            db,
            phenopacket,
            candidate_revision,
            actor,
            unresolved_count,
        )
        capability = next(
            (item for item in capabilities.actions if item.action == action), None
        )
        if capability is not None and capability.allowed:
            return

        code = (
            capability.blocked_by[0]
            if capability is not None and capability.blocked_by
            else "review_closed"
        )
        context = (
            {"unresolved_count": unresolved_count}
            if code == "unresolved_review_issues"
            else {}
        )
        raise ReviewPolicyError(code, cls._MESSAGES[code], context)

    @classmethod
    async def require_issue_action(
        cls,
        db: AsyncSession,
        phenopacket: Phenopacket,
        candidate_revision: PhenopacketRevision,
        actor: User,
        *,
        action: IssueAction,
    ) -> None:
        """Require an independent reviewer for an active-cycle issue action.

        Creation is limited to an active ``in_review`` candidate. Resolution
        and reopening remain available after ``changes_requested`` so the
        issue ledger can be completed without reopening the whole review.
        """
        if not actor.is_active or actor.role not in ("curator", "admin"):
            raise cls._error("review_closed")

        effective_state, active_revision = await cls._effective_review_state(
            db, phenopacket
        )
        allowed_states = (
            {"in_review"} if action == "create" else {"in_review", "changes_requested"}
        )
        if effective_state not in allowed_states or active_revision is None:
            raise cls._error("review_closed")

        if action == "create":
            candidate_is_current = (
                candidate_revision.id == active_revision.id
                and candidate_revision.record_id == phenopacket.id
                and candidate_revision.state == "in_review"
            )
        else:
            candidate_is_current = await cls._candidate_in_active_cycle(
                db,
                phenopacket,
                active_revision,
                candidate_revision,
            )
        if not candidate_is_current:
            raise cls._error("review_closed")

        blockers = await cls._independence_blockers(
            db, phenopacket, candidate_revision, actor
        )
        if blockers:
            code = blockers[0]
            raise ReviewPolicyError(code, cls._MESSAGES[code])

    @staticmethod
    async def _candidate_in_active_cycle(
        db: AsyncSession,
        phenopacket: Phenopacket,
        active_revision: PhenopacketRevision,
        candidate: PhenopacketRevision,
    ) -> bool:
        """Return whether an in-review candidate is in the active ancestry."""
        if candidate.record_id != phenopacket.id or candidate.state != "in_review":
            return False

        head_id = phenopacket.head_published_revision_id
        head: PhenopacketRevision | None = None
        if head_id is not None:
            head = await db.get(PhenopacketRevision, head_id)
            if (
                head is None
                or head.record_id != phenopacket.id
                or head.state != "published"
                or candidate.revision_number <= head.revision_number
            ):
                return False

        current = active_revision
        visited: set[int] = set()
        candidate_seen = False
        while True:
            if current.id in visited or current.record_id != phenopacket.id:
                return False
            visited.add(current.id)
            if current.id == candidate.id:
                candidate_seen = True
            if head_id is not None and current.id == head_id:
                return candidate_seen and current.state == "published"
            if head_id is None and current.parent_revision_id is None:
                return candidate_seen and current.event_type in ROOT_EVENTS
            if current.parent_revision_id is None:
                return False
            parent = await db.get(PhenopacketRevision, current.parent_revision_id)
            if (
                parent is None
                or parent.record_id != phenopacket.id
                or parent.revision_number >= current.revision_number
            ):
                return False
            current = parent

    @staticmethod
    def _capability(
        action: ReviewAction, blockers: list[ReviewBlockCode]
    ) -> ActionCapability:
        """Build a capability while preserving blocker insertion order."""
        return ActionCapability(
            action=action,
            allowed=not blockers,
            blocked_by=tuple(blockers),
        )

    @staticmethod
    async def _effective_review_state(
        db: AsyncSession, phenopacket: Phenopacket
    ) -> tuple[str, PhenopacketRevision | None]:
        """Resolve the authoritative active state without trusting client input."""
        if phenopacket.editing_revision_id is None:
            return phenopacket.state, None
        active_revision = await db.get(
            PhenopacketRevision, phenopacket.editing_revision_id
        )
        if active_revision is None or active_revision.record_id != phenopacket.id:
            return phenopacket.state, None
        return active_revision.state, active_revision

    @classmethod
    async def active_candidate(
        cls,
        db: AsyncSession,
        phenopacket: Phenopacket,
        active_revision: PhenopacketRevision | None,
    ) -> PhenopacketRevision:
        """Resolve the inspected candidate from the active revision's direct chain.

        Raises:
            ReviewPolicyError: When active review ancestry is missing or invalid,
                or when the active state is no longer reviewable.
        """
        if active_revision is None or active_revision.record_id != phenopacket.id:
            raise cls._error("review_author_unknown")
        if active_revision.state == "in_review":
            return active_revision
        if active_revision.state != "approved":
            raise cls._error("review_closed")
        if active_revision.parent_revision_id is None:
            raise cls._error("review_author_unknown")

        candidate = await db.get(
            PhenopacketRevision, active_revision.parent_revision_id
        )
        if (
            candidate is None
            or candidate.record_id != phenopacket.id
            or candidate.state != "in_review"
            or candidate.revision_number >= active_revision.revision_number
        ):
            raise cls._error("review_author_unknown")
        return candidate

    @classmethod
    def _error(cls, code: ReviewBlockCode) -> ReviewPolicyError:
        """Build one typed policy error without duplicating safe messages."""
        return ReviewPolicyError(code, cls._MESSAGES[code])

    @classmethod
    async def _independence_blockers(
        cls,
        db: AsyncSession,
        phenopacket: Phenopacket,
        candidate: PhenopacketRevision,
        actor: User,
    ) -> list[ReviewBlockCode]:
        """Derive ordered owner, submitter, and content-contributor blockers."""
        cycle_start = await cls._cycle_start_revision(db, phenopacket)
        if (
            phenopacket.draft_owner_id is None
            or cycle_start is False
            or (cycle_start is not None and candidate.revision_number <= cycle_start)
        ):
            return ["review_author_unknown"]

        blockers: list[ReviewBlockCode] = []
        if actor.id == phenopacket.draft_owner_id:
            blockers.append("self_review_forbidden")
        if actor.id == candidate.actor_id:
            blockers.append("reviewer_submitted")

        contributor_stmt = select(PhenopacketRevision.id).where(
            PhenopacketRevision.record_id == phenopacket.id,
            PhenopacketRevision.actor_id == actor.id,
            PhenopacketRevision.event_type.in_(CONTENT_EVENTS),
        )
        if cycle_start is not None:
            contributor_stmt = contributor_stmt.where(
                PhenopacketRevision.revision_number > cycle_start
            )
        contributed = (await db.execute(contributor_stmt.limit(1))).scalar_one_or_none()
        if contributed is not None:
            blockers.append("reviewer_contributed")
        return blockers

    @staticmethod
    async def _cycle_start_revision(
        db: AsyncSession, phenopacket: Phenopacket
    ) -> int | None | Literal[False]:
        """Return the public-head number, ``None`` for new, or False if ambiguous."""
        if phenopacket.head_published_revision_id is None:
            return None
        head = await db.get(PhenopacketRevision, phenopacket.head_published_revision_id)
        if head is None or head.record_id != phenopacket.id:
            return False
        return cast(int, head.revision_number)
