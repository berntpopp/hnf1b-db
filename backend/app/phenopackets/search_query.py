"""Query building for phenopacket search: results, count and facets.

The three share one visibility scope and one set of filters, so that a facet
count or a total can never disagree with the rows a search returns.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    ColumnElement,
    Double,
    Select,
    Text,
    cast,
    column,
    distinct,
    func,
    literal,
    literal_column,
    null,
    select,
    true,
    tuple_,
    union_all,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.phenopackets.models import Phenopacket, PhenopacketRevision
from app.phenopackets.query_builders import add_has_variants_filter, add_sex_filter
from app.phenopackets.repositories.visibility import curator_filter, public_head_query

_REVISION_VECTOR = PhenopacketRevision.__table__.c.search_vector

# Lax jsonpath: a missing "excluded" counts as present, as in GA4GH.
_PRESENT_FEATURES = "$.phenotypicFeatures[*] ? (!(@.excluded == true))"
_ALL_FEATURES = "$.phenotypicFeatures[*]"
_GENOMIC_INTERPRETATIONS = "$.interpretations[*].diagnosis.genomicInterpretations[*]"

_FACET_LIMIT = 20


@dataclass(frozen=True)
class PhenopacketSearchFilters:
    """User-supplied search criteria."""

    q: Optional[str] = None
    hpo_id: Optional[str] = None
    include_excluded: bool = False
    sex: Optional[str] = None
    gene: Optional[str] = None
    pmid: Optional[str] = None
    has_variants: Optional[bool] = None

    @property
    def query(self) -> Optional[str]:
        """Return the full-text query, or ``None`` when blank."""
        return self.q.strip() or None if self.q else None

    def link_params(self) -> Dict[str, Any]:
        """Return the query parameters that reproduce these filters in a link."""
        params: Dict[str, Any] = {
            "q": self.q or None,
            "hpo_id": self.hpo_id or None,
            "include_excluded": "true" if self.include_excluded else None,
            "sex": self.sex or None,
            "gene": self.gene or None,
            "pmid": self.pmid or None,
        }
        if self.has_variants is not None:
            params["has_variants"] = str(self.has_variants).lower()
        return {key: value for key, value in params.items() if value is not None}


def _path(document: Any, *keys: str) -> Any:
    """Return ``document -> 'key' -> ...`` with literal keys.

    Bound keys would stop PostgreSQL from matching the expression indexes on
    ``phenopacket_revisions``. Keys are constants of this module.
    """
    for key in keys:
        document = document.op("->", return_type=JSONB)(literal_column(f"'{key}'"))
    return document


def _text_at(document: Any, path: str) -> ColumnElement[Optional[str]]:
    """Return ``document #>> '{path}'``; ``path`` is a constant of this module."""
    return document.op("#>>", return_type=Text())(literal_column(f"'{{{path}}}'"))


def pathogenicity_sql(gi: str) -> str:
    """Return the ACMG class of the genomicInterpretation ``gi``, or NULL.

    Typed records state it in ``acmgPathogenicityClassification``, imported ones
    in ``interpretationStatus``. Both fields can hold other values, such as
    ``NOT_PROVIDED`` or ``CAUSATIVE``, that are no class.
    """
    classes = (
        "ARRAY['PATHOGENIC', 'LIKELY_PATHOGENIC', 'UNCERTAIN_SIGNIFICANCE', "
        "'LIKELY_BENIGN', 'BENIGN']"
    )
    stated = f"{gi}->'variantInterpretation'->>'acmgPathogenicityClassification'"
    legacy = f"{gi}->>'interpretationStatus'"
    return (
        f"(CASE WHEN {stated} = ANY({classes}) THEN {stated} "
        f"WHEN {legacy} = ANY({classes}) THEN {legacy} END)"
    )


def _json_values(document: Any, path: str, name: str) -> Any:
    """Return the JSON values ``path`` selects as a set ``name`` with one column."""
    return (
        func.jsonb_path_query(document, literal_column(f"'{path}'"))
        .table_valued(column("value", JSONB))
        .render_derived(name=name)
    )


class PhenopacketSearch:
    """Builds the statements for one caller role and one set of filters.

    Public callers search the published head only: text, filters and returned
    documents all come from ``phenopacket_revisions``, never from the working
    copy, which may hold unpublished edits. Curators search what they are
    shown elsewhere: the editing revision if there is one, else the working
    copy.
    """

    def __init__(self, filters: PhenopacketSearchFilters, *, is_curator: bool) -> None:
        """Bind the filters to the caller's view of each record."""
        self.filters = filters
        self.is_curator = is_curator
        self.content: Any
        vector: Any
        if is_curator:
            self.content = func.coalesce(
                PhenopacketRevision.content_jsonb, Phenopacket.phenopacket
            )
            vector = func.coalesce(_REVISION_VECTOR, Phenopacket.search_vector)
        else:
            self.content = PhenopacketRevision.content_jsonb
            vector = _REVISION_VECTOR

        self._matches_text: Optional[ColumnElement[bool]] = None
        self.rank: Optional[ColumnElement[float]] = None
        if filters.query:
            tsquery = func.websearch_to_tsquery(
                literal_column("'english'"), filters.query
            )
            self._matches_text = vector.op("@@")(tsquery)
            # Double precision survives the round trip through a cursor exactly.
            self.rank = cast(func.ts_rank(vector, tsquery), Double)

    def _visible(self, stmt: Select) -> Select:
        if self.is_curator:
            return curator_filter(stmt).outerjoin(
                PhenopacketRevision,
                PhenopacketRevision.id == Phenopacket.editing_revision_id,
            )
        # The head is always a published revision; saying so lets PostgreSQL use
        # the partial indexes. Synthetic e2e-* records stay out of discovery.
        return public_head_query(stmt).where(
            PhenopacketRevision.state == literal_column("'published'"),
            Phenopacket.phenopacket_id.not_like("e2e-%"),
        )

    def apply(self, stmt: Select) -> Select:
        """Restrict ``stmt`` (a select from Phenopacket) to matching records."""
        filters = self.filters
        stmt = self._visible(stmt)
        if self._matches_text is not None:
            stmt = stmt.where(self._matches_text)
        if filters.hpo_id:
            # Containment is indexable but also matches excluded features.
            stmt = stmt.where(
                _path(self.content, "phenotypicFeatures").contains(
                    [{"type": {"id": filters.hpo_id}}]
                )
            )
            if not filters.include_excluded:
                stmt = stmt.where(
                    func.jsonb_path_exists(
                        self.content,
                        literal_column(
                            "'$.phenotypicFeatures[*] ? "
                            "(@.type.id == $id && !(@.excluded == true))'"
                        ),
                        cast({"id": filters.hpo_id}, JSONB),
                    )
                )
        if filters.gene:
            descriptor = {"geneContext": {"symbol": filters.gene}}
            interpretation = {
                "variantInterpretation": {"variationDescriptor": descriptor}
            }
            stmt = stmt.where(
                _path(self.content, "interpretations").contains(
                    [{"diagnosis": {"genomicInterpretations": [interpretation]}}]
                )
            )
        if filters.pmid:
            pmid = filters.pmid.strip().upper().removeprefix("PMID:")
            stmt = stmt.where(
                _path(self.content, "metaData", "externalReferences").contains(
                    [{"id": f"PMID:{pmid}"}]
                )
            )
        stmt = add_sex_filter(stmt, filters.sex, content=self.content)
        return add_has_variants_filter(stmt, filters.has_variants, content=self.content)

    def select_rows(self, *, ids_only: bool) -> Select:
        """Return the unordered, unpaged select of matching records."""
        columns: List[Any] = [
            Phenopacket.id,
            Phenopacket.phenopacket_id,
            Phenopacket.created_at,
            (null() if self.rank is None else self.rank).label("search_rank"),
        ]
        if not ids_only:
            columns.append(self.content.label("phenopacket"))
        return self.apply(select(*columns))

    def select_count(self) -> Select:
        """Return the number of matching records."""
        return self.apply(select(func.count()).select_from(Phenopacket))

    @property
    def position(self) -> List[Any]:
        """Return the columns of the default order, most significant first."""
        columns: List[Any] = [Phenopacket.created_at, Phenopacket.id]
        return columns if self.rank is None else [self.rank, *columns]

    def beyond_cursor(
        self, cursor: Dict[str, Any], *, backward: bool
    ) -> ColumnElement[bool]:
        """Return the predicate for records past a decoded cursor.

        Raises:
            ValueError: If the cursor does not hold a position in this order.
        """
        try:
            values = [cursor["created_at"], cursor["id"]]
            if self.rank is not None:
                rank = cursor["rank"]
                if not isinstance(rank, (int, float)) or not math.isfinite(rank):
                    raise ValueError("rank must be a finite number")
                values.insert(0, float(rank))
        except KeyError as exc:
            raise ValueError(f"missing {exc.args[0]}") from exc
        position = tuple_(*self.position)
        bound = tuple_(
            *(
                literal(value, column.type)
                for value, column in zip(values, self.position)
            )
        )
        return position > bound if backward else position < bound

    def select_facets(self) -> Any:
        """Return every facet as ``(facet, value, label, count)`` rows.

        The matching records are found once and shared by all facets. The sex
        facet ignores the sex filter so that the other choices stay visible.
        """
        filters = self.filters
        any_sex = PhenopacketSearch(
            replace(filters, sex=None), is_curator=self.is_curator
        )
        variant_count = func.jsonb_array_length(_path(self.content, "interpretations"))
        matched = (
            any_sex.apply(
                select(
                    Phenopacket.id,
                    self.content.label("content"),
                    _text_at(self.content, "subject,sex").label("sex"),
                    cast(func.coalesce(variant_count, 0) > 0, Text).label(
                        "has_variants"
                    ),
                )
            )
            .cte("matched")
            .prefix_with("MATERIALIZED", dialect="postgresql")
        )
        in_sex = matched.c.sex == filters.sex if filters.sex else true()

        interpretation = _json_values(
            matched.c.content, _GENOMIC_INTERPRETATIONS, "interpretation"
        )
        variants = (
            select(
                matched.c.id,
                literal_column(pathogenicity_sql("interpretation.value"), Text).label(
                    "pathogenicity"
                ),
                _text_at(
                    interpretation.c.value,
                    "variantInterpretation,variationDescriptor,geneContext,symbol",
                ).label("gene"),
            )
            .select_from(matched.join(interpretation, true()))
            .where(in_sex)
            .cte("variants")
        )
        feature = _json_values(
            matched.c.content,
            _ALL_FEATURES if filters.include_excluded else _PRESENT_FEATURES,
            "feature",
        )
        phenotypes = (
            select(
                matched.c.id,
                _text_at(feature.c.value, "type,id").label("term"),
                _text_at(feature.c.value, "type,label").label("term_label"),
            )
            .select_from(matched.join(feature, true()))
            .where(in_sex)
            .cte("phenotypes")
        )

        def facet(name: str, source: Any, value: Any, label: Any = None) -> Select:
            return (
                select(
                    literal_column(f"'{name}'").label("facet"),
                    value.label("value"),
                    (value if label is None else func.min(label)).label("label"),
                    func.count(distinct(source.c.id)).label("count"),
                )
                .select_from(source)
                .group_by(value)
            )

        def top(name: str, source: Any, value: Any, label: Any = None) -> Select:
            ranked = facet(name, source, value, label).where(value.is_not(None))
            return select(
                ranked.order_by(literal_column("count").desc(), value)
                .limit(_FACET_LIMIT)
                .subquery(f"top_{name}")
            )

        return union_all(
            facet("sex", matched, matched.c.sex),
            facet("hasVariants", matched, matched.c.has_variants).where(in_sex),
            top("pathogenicity", variants, variants.c.pathogenicity),
            top("genes", variants, variants.c.gene),
            top("phenotypes", phenotypes, phenotypes.c.term, phenotypes.c.term_label),
        )
