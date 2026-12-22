"""One mapping from ``PhenopacketStateService`` failures to HTTP errors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException

from app.phenopackets.review.policy import ReviewPolicyError
from app.phenopackets.services.state_service import PhenopacketStateService

_STATUS_AND_CODE: dict[type[Exception], tuple[int, str]] = {
    PhenopacketStateService.RecordNotFound: (404, "not_found"),
    PhenopacketStateService.RevisionMismatch: (409, "revision_mismatch"),
    PhenopacketStateService.ReviewRevisionMismatch: (409, "review_revision_mismatch"),
    PhenopacketStateService.EditInProgress: (409, "edit_in_progress"),
    PhenopacketStateService.InvalidTransition: (409, "invalid_transition"),
    PhenopacketStateService.ForbiddenNotOwner: (403, "forbidden_not_owner"),
    PhenopacketStateService.InvalidRationale: (422, "invalid_rationale"),
    PhenopacketStateService.AttestationRequired: (422, "attestation_required"),
}
_REVIEW_CONFLICT_CODES = {"review_closed", "unresolved_review_issues"}

# What a route catches around a state-service call.
STATE_SERVICE_ERRORS: tuple[type[Exception], ...] = (
    *_STATUS_AND_CODE,
    PermissionError,
)


@dataclass(frozen=True)
class StateError:
    """HTTP meaning of one state-service failure."""

    status: int
    code: str
    message: str
    context: dict[str, Any] = field(default_factory=dict)


def describe_state_error(error: Exception) -> StateError:
    """Return the HTTP meaning of an error listed in ``STATE_SERVICE_ERRORS``."""
    if isinstance(error, PhenopacketStateService.RecordNotFound):
        return StateError(404, "not_found", "Phenopacket not found")
    if isinstance(error, ReviewPolicyError):
        status = 409 if error.code in _REVIEW_CONFLICT_CODES else 403
        return StateError(status, error.code, error.message, error.context)
    if isinstance(error, PermissionError):
        return StateError(403, "forbidden_role", str(error))
    status, code = _STATUS_AND_CODE[type(error)]
    return StateError(status, code, str(error))


def state_http_exception(error: Exception) -> HTTPException:
    """Return the ``HTTPException`` the record and transition routes raise."""
    described = describe_state_error(error)
    if described.status == 404:
        return HTTPException(status_code=404, detail=described.message)
    return HTTPException(
        status_code=described.status,
        detail={
            "code": described.code,
            "message": described.message,
            **described.context,
        },
    )
