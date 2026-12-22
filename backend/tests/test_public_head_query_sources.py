"""Public query builders must read immutable published-head JSON."""

from pathlib import Path

from app.phenopackets.routers.comparisons.query import (
    build_phenotype_distribution_query,
)

BACKEND = Path(__file__).resolve().parents[1]


def test_comparison_distribution_uses_head_revision_content():
    """Variant and phenotype comparison JSON comes from the same head alias."""
    sql = build_phenotype_distribution_query("TRUE", "FALSE")
    assert "phenopacket_revisions r ON r.id = p.head_published_revision_id" in sql
    assert "r.content_jsonb->'interpretations'" in sql
    assert "r.content_jsonb->'phenotypicFeatures'" in sql
    assert "p.phenopacket->" not in sql


def test_public_sex_filters_facets_related_and_sorts_read_head_content():
    """Public discovery must not use generated columns from a divergent draft."""
    search = (BACKEND / "app/phenopackets/routers/search.py").read_text()
    related = (BACKEND / "app/phenopackets/routers/crud_related.py").read_text()
    crud = (BACKEND / "app/phenopackets/routers/crud.py").read_text()

    assert '"p.subject_sex = :sex"' not in search
    assert "SELECT p.subject_sex AS value" not in search
    assert '" AND p.subject_sex = :sex"' not in related
    assert "parse_sort_parameter(sort, content=public_json_column)" in crud
