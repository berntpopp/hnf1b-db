"""Query builder for the all-variants listing.

Usage::

    builder = VariantQueryBuilder()
    builder.with_text_search("c.826").with_classification("PATHOGENIC")
    sql, params = builder.build(limit=20)
"""
# ruff: noqa: E501 - SQL queries are more readable when not line-wrapped

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .sql_fragments import (
    GI_VARIATION_DESCRIPTOR,
    PUBLIC_FILTER_FRAGMENT,
    STRUCTURAL_TYPE_CASE,
    classification_conflict_sql,
    get_amino_acid_position_sql,
    most_severe_classification_sql,
    pathogenicity_sql,
)

_PUBLIC_NUMBER = re.compile(r"var\s*(\d{1,9})", re.IGNORECASE)

# chrom:pos:ref:alt, or an empty string when the descriptor has no VCF record.
_VCF_RECORD = """COALESCE(NULLIF(CONCAT(
                    vd->'vcfRecord'->>'chrom', ':',
                    vd->'vcfRecord'->>'pos', ':',
                    vd->'vcfRecord'->>'ref', ':',
                    vd->'vcfRecord'->>'alt'
                ), ':::'), '')"""


def escape_like(value: str) -> str:
    r"""Escape LIKE wildcards so that user input matches literally.

    ``_`` is common in HGVS ranges (``c.544_546del``) and would otherwise match any
    character. ``\`` is PostgreSQL's default escape character.
    """
    return re.sub(r"([\\%_])", r"\\\1", value)


def _expression(syntaxes: str) -> str:
    return f"""(
                    SELECT elem->>'value'
                    FROM jsonb_array_elements(vd->'expressions') elem
                    WHERE elem->>'syntax' IN ({syntaxes})
                    LIMIT 1
                )"""


@dataclass
class VariantQueryBuilder:
    """Builder for the all-variants aggregation query.

    All carriers of a variant are aggregated first and the filters are applied to the
    aggregated variant. The displayed values, including the carrier count, therefore
    never depend on which filters are active, and a filter always agrees with the
    value shown.

    Attributes:
        _variant_filters: Conditions on the aggregated variant.
        _params: Query parameters.
        _text_match: Text-search condition on one descriptor (alias ``vd``). A
            variant matches when any of its occurrences does.
    """

    _variant_filters: List[str] = field(default_factory=list)
    _params: Dict[str, Any] = field(default_factory=dict)
    _text_match: str = "TRUE"

    def with_text_search(self, query: str) -> "VariantQueryBuilder":
        """Match text in ids, labels, HGVS notations and genomic coordinates.

        ``Var12`` additionally matches the variant with exactly that number.
        """
        self._text_match = f"""(
                vd->>'id' ILIKE :query
                OR vd->>'label' ILIKE :query
                OR vd->>'description' ILIKE :query
                OR EXISTS (
                    SELECT 1
                    FROM jsonb_array_elements(vd->'expressions') AS expr
                    WHERE expr->>'value' ILIKE :query
                )
                OR {_VCF_RECORD} ILIKE :query
            )"""
        self._params["query"] = f"%{escape_like(query)}%"

        number = _PUBLIC_NUMBER.fullmatch(query.strip())
        if number:
            self._variant_filters.append("(text_match OR simple_id = :public_number)")
            self._params["public_number"] = int(number.group(1))
        else:
            self._variant_filters.append("text_match")
        return self

    def with_variant_type(self, variant_type: str) -> "VariantQueryBuilder":
        """Keep variants displayed with this structural type."""
        self._variant_filters.append("structural_type = :variant_type")
        self._params["variant_type"] = variant_type
        return self

    def with_classification(self, classification: str) -> "VariantQueryBuilder":
        """Keep variants displayed with this ACMG class (the most severe reported)."""
        self._variant_filters.append("pathogenicity = :classification")
        self._params["classification"] = classification
        return self

    def with_gene_filter(self, gene: str) -> "VariantQueryBuilder":
        """Keep variants of this gene symbol."""
        self._variant_filters.append("gene_symbol = :gene")
        self._params["gene"] = gene
        return self

    def with_domain_filter(
        self, domain_start: int, domain_end: int
    ) -> "VariantQueryBuilder":
        """Keep variants whose (first) affected residue lies in this range."""
        self._variant_filters.append(
            f"{get_amino_acid_position_sql('protein')} "
            "BETWEEN :domain_start AND :domain_end"
        )
        self._params["domain_start"] = domain_start
        self._params["domain_end"] = domain_end
        return self

    def _ctes(self) -> str:
        """Return the WITH clause ending in ``filtered``."""
        where = " AND ".join(self._variant_filters) or "TRUE"
        return f"""
        WITH occurrences AS (
            SELECT
                p.id AS phenopacket_id,
                gi,
                {GI_VARIATION_DESCRIPTOR} AS vd
            FROM phenopackets p
            JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
            CROSS JOIN LATERAL jsonb_array_elements(r.content_jsonb->'interpretations') interp
            CROSS JOIN LATERAL jsonb_array_elements(interp->'diagnosis'->'genomicInterpretations') gi
            WHERE {PUBLIC_FILTER_FRAGMENT}
                AND {GI_VARIATION_DESCRIPTOR}->>'id' IS NOT NULL
        ),
        described AS (
            SELECT
                phenopacket_id,
                vd->>'id' AS variant_id,
                vd->>'label' AS label,
                vd->'geneContext'->>'symbol' AS gene_symbol,
                vd->'geneContext'->>'valueId' AS gene_id,
                {STRUCTURAL_TYPE_CASE} AS structural_type,
                {pathogenicity_sql("gi")} AS pathogenicity,
                COALESCE(
                    NULLIF({_VCF_RECORD}, ''),
                    {_expression("'vcf', 'ga4gh', 'text'")},
                    vd->>'description'
                ) AS hg38,
                {_expression("'hgvs.c'")} AS transcript,
                {_expression("'hgvs.p'")} AS protein,
                vd->'extensions' AS extensions,
                {self._text_match} AS text_match
            FROM occurrences
        ),
        aggregated AS (
            SELECT
                variant_id,
                MAX(label) AS label,
                MAX(gene_symbol) AS gene_symbol,
                MAX(gene_id) AS gene_id,
                MAX(structural_type) AS structural_type,
                {most_severe_classification_sql("pathogenicity")} AS pathogenicity,
                {classification_conflict_sql("pathogenicity")} AS classification_conflict,
                MAX(hg38) AS hg38,
                MAX(transcript) AS transcript,
                MAX(protein) AS protein,
                -- Any annotated copy will do; the id only makes the choice repeatable.
                (ARRAY_AGG(
                    extensions ORDER BY
                        (extensions @> '[{{"name": "vep_annotation"}}]') DESC NULLS LAST,
                        phenopacket_id
                ))[1] AS vep_extensions,
                COUNT(DISTINCT phenopacket_id) AS phenopacket_count,
                COALESCE(BOOL_OR(text_match), FALSE) AS text_match
            FROM described
            GROUP BY variant_id
        ),
        numbered AS (
            -- Numbers are assigned when a record is published (trigger
            -- assign_variant_public_numbers). The fallback only covers rows written
            -- around that trigger; it never collides with an assigned number.
            SELECT
                aggregated.*,
                COALESCE(
                    numbers.variant_number,
                    (SELECT COALESCE(MAX(variant_number), 0) FROM variant_public_numbers)
                        + ROW_NUMBER() OVER (
                            PARTITION BY numbers.variant_number IS NULL ORDER BY variant_id
                        )
                ) AS simple_id
            FROM aggregated
            LEFT JOIN variant_public_numbers numbers USING (variant_id)
        ),
        filtered AS (
            SELECT * FROM numbered WHERE {where}
        )
        """

    def build(
        self,
        order_by: str = "phenopacket_count DESC, variant_id ASC",
        limit: Optional[int] = 20,
        offset: int = 0,
    ) -> Tuple[str, Dict[str, Any]]:
        """Build the page query.

        Args:
            order_by: ORDER BY clause (trusted SQL, never user input)
            limit: Maximum rows to return, or None for all
            offset: Number of rows to skip

        Returns:
            Tuple of (SQL query string, parameters dict). Every row carries
            ``total_count``; a page past the end has no rows, so use
            :meth:`build_count` there.
        """
        sql = f"""{self._ctes()}
        SELECT *, COUNT(*) OVER() AS total_count
        FROM filtered
        ORDER BY {order_by}
        LIMIT :limit
        OFFSET :offset
        """
        return sql, {**self._params, "limit": limit, "offset": offset}

    def build_count(self) -> Tuple[str, Dict[str, Any]]:
        """Build the query counting all matching variants."""
        return f"{self._ctes()} SELECT COUNT(*) FROM filtered", dict(self._params)
