"""Index curated search text of phenopacket revisions, not their raw JSON.

Public full-text search computed ``to_tsvector(content_jsonb::text)`` per row at
query time. That matched JSON keys and explicitly excluded phenotypes, and cost
seconds. Curators searched ``phenopackets.search_vector``, built from a
different (and also exclusion-blind) set of fields.

``phenopacket_search_vector(jsonb)`` is now the only definition of the
searchable text: the curated values that a record's page shows, for features and
diseases that are present. Not searchable, because they are the same on nearly
every record or are no statement about it: JSON keys, evidence-code labels,
taxonomy, ontology versions, and placeholders such as ``NOT_PROVIDED``. A stored generated column applies it to every revision, which
suits the append-only table: adding the column fires no row trigger and changes
no recorded value. The existing trigger applies it to the working copy.

Revision ID: a3c0f1e20001
Revises: a2c0d1e2f301
Create Date: 2026-12-22
"""

from __future__ import annotations

from alembic import op

revision = "a3c0f1e20001"
down_revision = "a2c0d1e2f301"
branch_labels = None
depends_on = None

_FEATURE = "$.phenotypicFeatures[*] ? (!(@.excluded == true))"
_DISEASE = "$.diseases[*] ? (!(@.excluded == true))"
_GENOMIC = "$.interpretations[*].diagnosis.genomicInterpretations[*]"
_VARIANT = f"{_GENOMIC}.variantInterpretation"
_DESCRIPTOR = f"{_VARIANT}.variationDescriptor"
_NO_CLASS = '? (!(@ like_regex "^(NOT_PROVIDED|UNKNOWN|UNKNOWN_STATUS)$"))'

# Searchable values as jsonpath, by tsvector weight. ``.*`` selects the id and
# label of an ontology term.
_SEARCHABLE_PATHS = {
    "A": (
        "$.id",
        "$.subject.id",
        "$.subject.alternateIds[*]",
        f"{_FEATURE}.type.id",
        f"{_DESCRIPTOR}.id",
        f"{_DESCRIPTOR}.label",
        f"{_DESCRIPTOR}.alternateLabels[*]",
        f"{_DESCRIPTOR}.geneContext.*",
        f"{_DESCRIPTOR}.expressions[*].value",
    ),
    "B": (
        f"{_FEATURE}.type.label",
        f"{_DISEASE}.term.*",
        # Variants as reported ("exon 5 deletion") and their kind and effect.
        f"{_DESCRIPTOR}.description",
        f"{_DESCRIPTOR}.structuralType.*",
        f"{_DESCRIPTOR}.molecularConsequences[*].*",
        f"{_DESCRIPTOR}.molecularAttributes.ontologyClass.*",
        f'{_DESCRIPTOR}.extensions[*] ? (@.name == "vep_annotation")'
        ".value.most_severe_consequence",
        f"{_VARIANT}.acmgPathogenicityClassification {_NO_CLASS}",
        f"{_GENOMIC}.interpretationStatus {_NO_CLASS}",
    ),
    "C": (
        '$.subject.sex ? (!(@ like_regex "^UNKNOWN"))',
        '$.subject.karyotypicSex ? (!(@ like_regex "^UNKNOWN"))',
        f"{_FEATURE}.description",
        f"{_FEATURE}.modifiers[*].*",
        f"{_FEATURE}.severity.*",
        f"{_FEATURE}.onset.ontologyClass.*",
        f"{_FEATURE}.onset.age.ontologyClass.*",
        f"{_FEATURE}.evidence[*].reference.id",
        f"{_DISEASE}.onset.ontologyClass.*",
        f"{_DISEASE}.diseaseStage[*].*",
        f"{_DISEASE}.clinicalTnmFinding[*].*",
        "$.interpretations[*].diagnosis.disease.*",
        f"{_DESCRIPTOR}.allelicState.*",
        f'{_DESCRIPTOR}.extensions[*] ? (@.name == "zygosity").value',
        f'{_VARIANT}.extensions[*] ? (@.name == "classification_criteria")'
        ".value.criteria",
        "$.measurements[*].assay.*",
        "$.measurements[*].procedure.*",
        "$.measurements[*].value.ontologyClass.*",
        "$.metaData.externalReferences[*].id",
        "$.metaData.externalReferences[*].reference",
        "$.metaData.externalReferences[*].description",
    ),
}
_SOURCES = ",\n            ".join(
    f"('{weight}', {position}, '{path}'::jsonpath)"
    for weight, paths in _SEARCHABLE_PATHS.items()
    for position, path in enumerate(paths, start=1)
)

# A generated column is evaluated on every insert, so this must never raise:
# lax jsonpath yields nothing for missing or oddly typed members, and left()
# keeps the result under the 1 MB tsvector limit. Text containing "@" is skipped
# because public responses redact strings that hold an email address; a match on
# such text would confirm what the response hides. One configuration is used
# throughout so that queries parsed with 'english' see the same lexemes.
_SEARCH_VECTOR_FUNCTION = f"""
CREATE FUNCTION phenopacket_search_vector(doc jsonb)
RETURNS tsvector
LANGUAGE sql IMMUTABLE PARALLEL SAFE
SET search_path = pg_catalog
AS $$
    WITH texts AS (
        SELECT
            weight,
            left(string_agg(value #>> '{{}}', ' ' ORDER BY position, nth), 50000)
                AS content
        FROM (VALUES
            {_SOURCES}
        ) AS source (weight, position, path)
        CROSS JOIN LATERAL jsonb_path_query(doc, path)
            WITH ORDINALITY AS found (value, nth)
        WHERE jsonb_typeof(value) IN ('string', 'number')
          AND value #>> '{{}}' NOT LIKE '%@%'
        GROUP BY weight
    )
    SELECT
        setweight(to_tsvector('english', COALESCE(
            (SELECT content FROM texts WHERE weight = 'A'), '')), 'A') ||
        setweight(to_tsvector('english', COALESCE(
            (SELECT content FROM texts WHERE weight = 'B'), '')), 'B') ||
        setweight(to_tsvector('english', COALESCE(
            (SELECT content FROM texts WHERE weight = 'C'), '')), 'C')
$$
"""

_TRIGGER_FUNCTION = """
CREATE OR REPLACE FUNCTION phenopackets_search_vector_update()
RETURNS TRIGGER AS $$
BEGIN
    NEW.search_vector := phenopacket_search_vector(NEW.phenopacket);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

# Trigger body as installed by a1b2c3d4e5f6, for downgrade.
_PREVIOUS_TRIGGER_FUNCTION = """
CREATE OR REPLACE FUNCTION phenopackets_search_vector_update()
RETURNS TRIGGER AS $$
DECLARE
    phenotype_labels text;
    phenotype_ids text;
    phenotype_comments text;
    disease_labels text;
    gene_symbols text;
    variant_labels text;
    variant_expressions text;
BEGIN
    SELECT string_agg(value->'type'->>'label', ' '),
           string_agg(value->'type'->>'id', ' '),
           string_agg(value->>'description', ' ')
    INTO phenotype_labels, phenotype_ids, phenotype_comments
    FROM jsonb_array_elements(
        COALESCE(NEW.phenopacket->'phenotypicFeatures', '[]'::jsonb)
    );

    SELECT string_agg(value->'term'->>'label', ' ')
    INTO disease_labels
    FROM jsonb_array_elements(
        COALESCE(NEW.phenopacket->'diseases', '[]'::jsonb)
    );

    SELECT
        string_agg(DISTINCT gi.value->'variantInterpretation'
            ->'variationDescriptor'->'geneContext'->>'symbol', ' '),
        string_agg(DISTINCT gi.value->'variantInterpretation'
            ->'variationDescriptor'->>'label', ' ')
    INTO gene_symbols, variant_labels
    FROM jsonb_array_elements(
        COALESCE(NEW.phenopacket->'interpretations', '[]'::jsonb)
    ) AS interp,
    LATERAL jsonb_array_elements(
        COALESCE(interp.value->'diagnosis'->'genomicInterpretations', '[]'::jsonb)
    ) AS gi;

    SELECT string_agg(expr.value->>'value', ' ')
    INTO variant_expressions
    FROM jsonb_array_elements(
        COALESCE(NEW.phenopacket->'interpretations', '[]'::jsonb)
    ) AS interp,
    LATERAL jsonb_array_elements(
        COALESCE(interp.value->'diagnosis'->'genomicInterpretations', '[]'::jsonb)
    ) AS gi,
    LATERAL jsonb_array_elements(
        COALESCE(gi.value->'variantInterpretation'->'variationDescriptor'
            ->'expressions', '[]'::jsonb)
    ) AS expr;

    NEW.search_vector :=
        setweight(to_tsvector('simple',
            COALESCE(NEW.phenopacket->'subject'->>'id', '')), 'A') ||
        setweight(to_tsvector('simple', COALESCE(phenotype_ids, '')), 'A') ||
        setweight(to_tsvector('english', COALESCE(phenotype_labels, '')), 'B') ||
        setweight(to_tsvector('english', COALESCE(phenotype_comments, '')), 'C') ||
        setweight(to_tsvector('english', COALESCE(disease_labels, '')), 'B') ||
        setweight(to_tsvector('simple', COALESCE(gene_symbols, '')), 'A') ||
        setweight(to_tsvector('simple', COALESCE(variant_labels, '')), 'A') ||
        setweight(to_tsvector('simple', COALESCE(variant_expressions, '')), 'A');

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

# Self-assignment only fires the search-vector trigger; no value changes.
_REBUILD_WORKING_COPY_VECTORS = "UPDATE phenopackets SET phenopacket = phenopacket"


def upgrade() -> None:
    """Build the search text once and index it for published revisions."""
    # ALTER TABLE refuses to run while an earlier migration of the same
    # transaction has queued deferred pointer checks; run those checks now.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
    op.execute(_SEARCH_VECTOR_FUNCTION)
    op.execute(
        """
        ALTER TABLE phenopacket_revisions
        ADD COLUMN search_vector tsvector
        GENERATED ALWAYS AS (phenopacket_search_vector(content_jsonb)) STORED
        """
    )
    op.execute(
        """
        CREATE INDEX idx_phenopacket_revisions_search_vector
        ON phenopacket_revisions USING gin (search_vector)
        WHERE state = 'published'
        """
    )
    op.execute(_TRIGGER_FUNCTION)
    op.execute(_REBUILD_WORKING_COPY_VECTORS)
    op.execute("ANALYZE phenopacket_revisions")


def downgrade() -> None:
    """Return to query-time vectors for the public and the older trigger."""
    op.execute(_PREVIOUS_TRIGGER_FUNCTION)
    op.execute(_REBUILD_WORKING_COPY_VECTORS)
    op.execute("DROP INDEX idx_phenopacket_revisions_search_vector")
    op.execute("ALTER TABLE phenopacket_revisions DROP COLUMN search_vector")
    op.execute("DROP FUNCTION phenopacket_search_vector(jsonb)")
