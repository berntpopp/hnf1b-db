"""Helpers for user-supplied text that ends up in a search predicate."""

from typing import Annotated

from pydantic import AfterValidator
from pydantic_core import PydanticCustomError


def _reject_nul(value: str) -> str:
    """Reject NUL, which PostgreSQL text cannot hold (it would surface as a 500)."""
    if "\x00" in value:
        raise PydanticCustomError("nul_character", "must not contain a NUL character")
    return value


# Query-parameter type: invalid input becomes a 422 before any SQL runs.
# A required parameter must use Annotated[SearchText, Query(...)]: FastAPI drops
# the validator from ``q: SearchText = Query(...)``.
SearchText = Annotated[str, AfterValidator(_reject_nul)]

# Highest page number accepted by offset-paged searches. Far beyond any result
# set, and small enough that the OFFSET always fits a PostgreSQL bigint.
MAX_PAGE_NUMBER = 1_000_000


def escape_like(value: str) -> str:
    r"""Escape ``\``, ``%`` and ``_`` so they match literally in (I)LIKE."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
