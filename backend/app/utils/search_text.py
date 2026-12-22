"""Helpers for user-supplied text that ends up in a search predicate."""

import re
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


# A minus where websearch_to_tsquery reads "not", but before no letter or
# phrase: a dash between words, or a position such as the "-2A>G" of an intron.
_LITERAL_MINUS = re.compile(r'(?:(?<=[\s(])|^)-+(?![^\W\d_]|["-])\S*')


def websearch_text(query: str) -> str:
    """Return ``query`` for ``websearch_to_tsquery``, with literal minus signs.

    Only ``-word`` and ``-"some words"`` exclude. Any other minus is quoted, so
    that it is read like the same characters in the searched text.
    """
    # Text between quotes is literal already. Drop a quote that is never closed.
    parts = query.split('"')
    if len(parts) % 2 == 0:
        parts[-2:] = [" ".join(parts[-2:])]
    last = len(parts) - 1
    for index in range(0, len(parts), 2):
        # A minus right before the next quote belongs to that phrase.
        text = parts[index]
        negates_phrase = index != last and re.search(r"(?:^|[\s(])-$", text)
        body = text[:-1] if negates_phrase else text
        body = _LITERAL_MINUS.sub(lambda found: f'"{found[0]}"', body)
        parts[index] = body + ("-" if negates_phrase else "")
    return '"'.join(parts)
