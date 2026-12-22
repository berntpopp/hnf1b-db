"""Pure structural transition guard matrix.

No I/O. This layer validates state, role, and submit/withdraw ownership.
Actor-specific reviewer independence and blocking-issue decisions belong to
``ReviewPolicy`` and are enforced by the state service under its record lock.

Spec reference:
  .planning/specs/2026-04-12-wave-7-d1-state-machine-design.md §4.1.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast

State = Literal[
    "draft",
    "in_review",
    "changes_requested",
    "approved",
    "published",
    "archived",
]
Role = Literal["admin", "curator", "viewer"]
StructuralAction = Literal["submit", "resubmit", "archive", "discard_draft"]
StructuralBlockCode = Literal["forbidden_role", "forbidden_not_owner"]


class TransitionError(ValueError):
    """Raised when a proposed transition violates the guard matrix.

    ``code`` is one of:

    - ``invalid_transition`` — the (from_state, to_state) pair is not in the
      rule table.
    - ``forbidden_role`` — the caller's role is not allowed for this transition.
    - ``forbidden_not_owner`` — curator must be the draft owner for this
      transition.
    """

    def __init__(self, code: str, message: str) -> None:
        """Initialise with a machine-readable error code and a human message."""
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class StateTransition:
    """Describes one legal state transition and its authorization requirements."""

    from_state: State
    to_state: State
    requires_admin: bool
    # curator must be draft_owner_id or role == admin
    requires_ownership_or_admin: bool = False
    is_archive: bool = False


@dataclass(frozen=True)
class StructuralTransitionCapability:
    """One payload-compatible transition projected from the guard matrix."""

    action: StructuralAction
    allowed: bool
    blocked_by: tuple[StructuralBlockCode, ...] = ()


# ---------------------------------------------------------------------------
# Enumerated rule table — every legal structural (from_state, to_state) pair.
# Any pair NOT in this dict is an invalid transition.
# ---------------------------------------------------------------------------

_RULES: dict[tuple[State, State], StateTransition] = {
    # draft → in_review  (submit): curator must own OR admin
    ("draft", "in_review"): StateTransition(
        "draft",
        "in_review",
        requires_admin=False,
        requires_ownership_or_admin=True,
    ),
    # in_review → draft  (withdraw): curator must own OR admin
    ("in_review", "draft"): StateTransition(
        "in_review",
        "draft",
        requires_admin=False,
        requires_ownership_or_admin=True,
    ),
    # in_review → changes_requested: structural role check only; the state
    # service applies actor-specific independent-review policy under lock.
    ("in_review", "changes_requested"): StateTransition(
        "in_review",
        "changes_requested",
        requires_admin=False,
    ),
    # in_review → approved: structural role check only; policy is service-side.
    ("in_review", "approved"): StateTransition(
        "in_review",
        "approved",
        requires_admin=False,
    ),
    # changes_requested → in_review  (resubmit): curator must own OR admin
    ("changes_requested", "in_review"): StateTransition(
        "changes_requested",
        "in_review",
        requires_admin=False,
        requires_ownership_or_admin=True,
    ),
    # approved → changes_requested: an independent reviewer may reopen.
    ("approved", "changes_requested"): StateTransition(
        "approved",
        "changes_requested",
        requires_admin=False,
    ),
    # approved → published  (publish): admin only; triggers head-swap §6.2
    ("approved", "published"): StateTransition(
        "approved",
        "published",
        requires_admin=True,
    ),
}

# archive is available from every non-archived state; admin only (terminal)
for _s in ("draft", "in_review", "changes_requested", "approved", "published"):
    _RULES[(_s, "archived")] = StateTransition(
        _s,
        "archived",
        requires_admin=True,
        is_archive=True,
    )


# Effective states in which the open draft of a published record may be
# discarded. A candidate that reviewers are working on is not among them.
DISCARDABLE_STATES: tuple[State, ...] = ("draft", "changes_requested")


def check_transition(
    from_state: State,
    to_state: State,
    *,
    role: Role,
    is_owner: bool,
) -> StateTransition:
    """Validate a proposed state transition and return its rule on success.

    Args:
        from_state: Current state of the phenopacket.
        to_state: Requested next state.
        role: Role of the actor (``"admin"``, ``"curator"``, or ``"viewer"``).
        is_owner: True when the actor's user id equals ``draft_owner_id``.

    Returns:
        The matching :class:`StateTransition` rule.

    Raises:
        TransitionError: ``.code`` is one of ``invalid_transition``,
            ``forbidden_role``, or ``forbidden_not_owner``.
    """
    rule = _RULES.get((from_state, to_state))
    if rule is None:
        raise TransitionError(
            "invalid_transition",
            f"{from_state!r} -> {to_state!r} is not a legal transition",
        )

    # Viewer role can never perform any transition.
    if role not in ("admin", "curator"):
        raise TransitionError(
            "forbidden_role",
            f"role {role!r} is not permitted to perform state transitions",
        )

    # Admin-only transitions reject non-admin callers outright.
    if rule.requires_admin and role != "admin":
        raise TransitionError(
            "forbidden_role",
            f"transition to {to_state!r} requires admin role",
        )

    # Ownership-or-admin: admin always passes; curator must own.
    if rule.requires_ownership_or_admin and role != "admin" and not is_owner:
        raise TransitionError(
            "forbidden_not_owner",
            f"curator must be the draft owner (or admin) to transition to {to_state!r}",
        )

    return rule


def allowed_transitions(
    from_state: State,
    *,
    role: Role,
    is_owner: bool,
) -> set[State]:
    """Return the set of ``to_state`` values legal for (role, ownership).

    Args:
        from_state: Current state of the phenopacket.
        role: Role of the actor.
        is_owner: True when the actor is the draft owner.

    Returns:
        A (possibly empty) set of legal target states.
    """
    out: set[State] = set()
    for f, t in _RULES:
        if f != from_state:
            continue
        try:
            check_transition(from_state, t, role=role, is_owner=is_owner)
            out.add(t)
        except TransitionError:
            pass
    return out


def structural_transition_capabilities(
    from_state: State,
    *,
    role: Role,
    is_owner: bool,
    has_published_head: bool = False,
) -> list[StructuralTransitionCapability]:
    """Project simple UI actions and denials from the canonical rule table.

    Exact review decisions are intentionally excluded because they require
    revision identities, digests, or attestations supplied by the focused
    review workspace.
    """
    capabilities: list[StructuralTransitionCapability] = []
    for (rule_from, rule_to), _rule in _RULES.items():
        if rule_from != from_state:
            continue
        if rule_to == "in_review" and rule_from == "draft":
            action: StructuralAction = "submit"
        elif rule_to == "in_review" and rule_from == "changes_requested":
            action = "resubmit"
        elif rule_to == "archived":
            action = "archive"
        else:
            continue

        try:
            check_transition(
                from_state,
                rule_to,
                role=role,
                is_owner=is_owner,
            )
        except TransitionError as exc:
            if exc.code not in ("forbidden_role", "forbidden_not_owner"):
                continue
            capabilities.append(
                StructuralTransitionCapability(
                    action=action,
                    allowed=False,
                    blocked_by=(cast(StructuralBlockCode, exc.code),),
                )
            )
        else:
            capabilities.append(
                StructuralTransitionCapability(action=action, allowed=True)
            )
    if has_published_head and from_state in DISCARDABLE_STATES:
        allowed = role == "admin" or (role == "curator" and is_owner)
        capabilities.append(
            StructuralTransitionCapability(
                action="discard_draft",
                allowed=allowed,
                blocked_by=() if allowed else ("forbidden_not_owner",),
            )
        )
    return capabilities
