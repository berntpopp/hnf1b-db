"""Search repositories - Data access layer for search operations.

Following the Repository Pattern for clean separation between
business logic and data access.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.search_text import escape_like, websearch_text

# Search operators of websearch_to_tsquery: "phrase", OR and leading minus.
_OPERATORS = re.compile(r'"|(?:^|[\s(])-[^\W\d_]|\sor\s', re.IGNORECASE)

# Every word must match, honouring operators. 'english' matches the
# configuration of the index; 'simple' takes over when the query consists of
# English stop words only, such as the surname "Do".
_ALL_WORDS = """(CASE
    WHEN numnode(websearch_to_tsquery('english', :words)) > 0
    THEN websearch_to_tsquery('english', :words)
    ELSE websearch_to_tsquery('simple', :words)
END)"""

# Any word may match, as a prefix.
_ANY_PREFIX = (
    "(to_tsquery('english', :any_prefix) || to_tsquery('simple', :any_prefix))"
)


class GlobalSearchRepository:
    """Repository for the ``global_search_index`` materialized view.

    Uses hybrid search strategy combining:
    1. Full-text search over all words, with phrases, OR and exclusion
    2. Full-text prefix search over any word
    3. Substring match on the label

    A query that uses operators is taken literally: only step 1 applies,
    because the looser steps would bring back what the user excluded.
    """

    def __init__(self, db: AsyncSession) -> None:
        """Initialize with database session."""
        self.db = db

    @staticmethod
    def _prefix_tsquery(query: str) -> str:
        """Return ``query`` as an OR of prefix terms in ``to_tsquery`` syntax.

        Each word is passed as a quoted lexeme, so no character in it can act
        as tsquery syntax. Words without a letter or digit are dropped; the
        result is empty when none is left.
        """
        words = [word for word in query.split() if re.search(r"[^\W_]", word)]
        quoted = (word.replace("\\", "\\\\").replace("'", "''") for word in words)
        return " | ".join(f"'{word}':*" for word in quoted)

    def _match(self, query: str) -> tuple[str, dict[str, Any]] | None:
        """Return the match condition and its parameters, or None for no match."""
        any_prefix = self._prefix_tsquery(query)
        if not any_prefix:
            return None
        if _OPERATORS.search(query):
            return f"search_vector @@ {_ALL_WORDS}", {"words": websearch_text(query)}
        return (
            f"(search_vector @@ {_ALL_WORDS}"
            f" OR search_vector @@ {_ANY_PREFIX}"
            " OR label ILIKE :contains)",
            {
                "query": query,
                "words": websearch_text(query),
                "any_prefix": any_prefix,
                "contains": f"%{escape_like(query)}%",
            },
        )

    async def search(
        self,
        query: str,
        limit: int = 20,
        offset: int = 0,
        type_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search the global index, best match first.

        Args:
            query: Search query string
            limit: Maximum results to return
            offset: Pagination offset
            type_filter: Optional filter by entity type

        Returns:
            List of search result dictionaries
        """
        match = self._match(query)
        if match is None:
            return []
        condition, params = match
        params |= {"limit": limit, "offset": offset}
        if type_filter:
            condition += " AND type = :type_filter"
            params["type_filter"] = type_filter

        looser_ranks = (
            f"""
                WHEN search_vector @@ {_ANY_PREFIX}
                THEN ARRAY[2, ts_rank(search_vector, {_ANY_PREFIX}) * 0.8]
                ELSE ARRAY[1, similarity(label, :query) * 0.6]"""
            if "any_prefix" in params
            else ""
        )
        # rank = [match quality, score within that quality]
        sql = text(f"""
            SELECT id, label, type, subtype, extra_info, rank[2] AS score
            FROM (
                SELECT id, label, type, subtype, extra_info, CASE
                    WHEN search_vector @@ {_ALL_WORDS}
                    THEN ARRAY[3, ts_rank(search_vector, {_ALL_WORDS}) * 1.0]
                    {looser_ranks}
                END AS rank
                FROM global_search_index
                WHERE {condition}
            ) AS matches
            ORDER BY rank DESC, label ASC, id ASC
            LIMIT :limit OFFSET :offset
        """)

        result = await self.db.execute(sql, params)
        return [dict(row._mapping) for row in result.fetchall()]

    async def count(self, query: str) -> dict[str, int]:
        """Count the results of :meth:`search` per entity type.

        Args:
            query: Search query string

        Returns:
            Dictionary mapping type names to counts
        """
        match = self._match(query)
        if match is None:
            return {}
        condition, params = match
        sql = text(f"""
            SELECT type, COUNT(*) AS count
            FROM global_search_index
            WHERE {condition}
            GROUP BY type
            ORDER BY count DESC
        """)
        result = await self.db.execute(sql, params)
        return {str(row[0]): int(row[1]) for row in result.fetchall()}

    async def autocomplete(
        self,
        query: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Typeahead suggestions over the same hybrid index as ``search()``.

        Matches words anywhere in a label or in ``search_vector`` (disease and
        phenotype text of individuals, for instance), substrings of a label
        (``c.5`` -> ``HNF1B:c.544+1G>C``) and common typos. Ranked by match
        quality (best first):

        0. ``label`` starts with the query (classic typeahead, e.g. ``HNF1B``).
        1. Whole-word full-text match on ``search_vector``
           (e.g. ``diabetes`` -> "Renal cysts and diabetes syndrome").
        2. ``label`` contains the query as a substring (e.g. ``c.5``).
        3. Word-prefix full-text match (e.g. ``diab`` -> ``diabetes``).
        4. Fuzzy word-similarity match for typos (e.g. ``diabetis``).

        All predicates are index-backed (GIN on ``search_vector`` and a
        trigram GIN on ``label``), and the view is small, so this stays well
        within typeahead latency budgets.

        Args:
            query: Partial search term (>= 2 chars enforced at the router).
            limit: Maximum suggestions to return.

        Returns:
            List of autocomplete suggestion dictionaries.
        """
        any_prefix = self._prefix_tsquery(query)
        if not any_prefix:
            return []
        sql = text(f"""
            SELECT id, label, type, subtype, extra_info, score
            FROM (
                SELECT id, label, type, subtype, extra_info,
                    CASE
                        WHEN label ILIKE :prefix THEN 0
                        WHEN search_vector @@ {_ALL_WORDS} THEN 1
                        WHEN label ILIKE :contains THEN 2
                        WHEN search_vector @@ {_ANY_PREFIX} THEN 3
                        ELSE 4
                    END AS match_priority,
                    GREATEST(
                        word_similarity(:query, label),
                        ts_rank(search_vector, {_ANY_PREFIX})
                    ) AS score
                FROM global_search_index
                WHERE label ILIKE :contains
                   OR search_vector @@ {_ALL_WORDS}
                   OR search_vector @@ {_ANY_PREFIX}
                   OR :query <% label
            ) ranked
            ORDER BY match_priority ASC, score DESC, label ASC, id ASC
            LIMIT :limit
        """)

        escaped = escape_like(query)
        result = await self.db.execute(
            sql,
            {
                "query": query,
                "words": websearch_text(query),
                "any_prefix": any_prefix,
                "prefix": f"{escaped}%",
                "contains": f"%{escaped}%",
                "limit": limit,
            },
        )
        return [dict(row._mapping) for row in result.fetchall()]
