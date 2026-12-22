"""Drop write-only and duplicate indexes on ``phenopackets``.

Public queries read ``phenopacket_revisions`` and curator queries read
``COALESCE(<editing revision>, <working copy>)``, so no application query can
use a GIN index on the working-copy JSON, on its search vector, or on the
snake-cased and jsonpath expressions of earlier schemas. Each save still paid
for all of them. ``idx_phenopacket_jsonb`` stays: the admin statistics query and
the VEP enrichment script filter with ``phenopacket @> ...``. ``uq_phenopackets_phenopacket_id`` repeats the unique index
``ix_phenopackets_phenopacket_id``.

Revision ID: a3c0f1e20004
Revises: a3c0f1e20003
Create Date: 2026-12-22
"""

from __future__ import annotations

from alembic import op

revision = "a3c0f1e20004"
down_revision = "a3c0f1e20003"
branch_labels = None
depends_on = None

_GENOMIC_INTERPRETATION = (
    "$.interpretations[*].diagnosis.genomicInterpretations[*].variantInterpretation"
)


def _variant_path(path: str) -> str:
    return f"(jsonb_path_query_array(phenopacket, '{_GENOMIC_INTERPRETATION}.{path}'))"


# Index name -> indexed GIN expression.
_UNUSED_GIN_INDEXES = {
    "idx_phenopacket_text_search": "to_tsvector('english', phenopacket::text)",
    "idx_phenopacket_subject": "(phenopacket -> 'subject')",
    "idx_phenopacket_measurements": "(phenopacket -> 'measurements')",
    "idx_phenopacket_features_gin": "(phenopacket -> 'phenotypicFeatures')",
    "idx_phenopacket_interpretations_gin": "(phenopacket -> 'interpretations')",
    "idx_phenopacket_diseases_gin": "(phenopacket -> 'diseases')",
    "idx_phenopackets_external_references": (
        "(phenopacket -> 'metaData' -> 'externalReferences')"
    ),
    "idx_phenopackets_fulltext_search": "search_vector",
    "idx_variant_descriptor_id": _variant_path("variationDescriptor.id"),
    "idx_variant_expressions": _variant_path(
        "variationDescriptor.expressions[*].value"
    ),
    "idx_variant_structural_type": _variant_path(
        "variationDescriptor.structuralType.label"
    ),
    "idx_variant_classification": _variant_path("acmgPathogenicityClassification"),
}


def upgrade() -> None:
    """Drop the indexes."""
    for name in _UNUSED_GIN_INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
    op.execute(
        "ALTER TABLE phenopackets "
        "DROP CONSTRAINT IF EXISTS uq_phenopackets_phenopacket_id"
    )


def downgrade() -> None:
    """Recreate the indexes."""
    op.execute(
        "ALTER TABLE phenopackets "
        "ADD CONSTRAINT uq_phenopackets_phenopacket_id UNIQUE (phenopacket_id)"
    )
    for name, expression in _UNUSED_GIN_INDEXES.items():
        op.execute(f"CREATE INDEX {name} ON phenopackets USING gin ({expression})")
