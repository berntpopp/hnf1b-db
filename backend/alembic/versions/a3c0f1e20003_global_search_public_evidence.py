"""Rebuild ``global_search_index`` from published content only.

* Publications are listed only when a published individual cites them. The view
  took every ``publication_metadata`` row, so a paper cited by nothing but an
  unpublished draft could be found, by title and PMID, by anyone.
* Variants show the ACMG class from ``acmgPathogenicityClassification`` or else
  ``interpretationStatus``, like every other reader, and the most severe one
  when records disagree. Legacy records only fill the latter and showed nothing;
  values that are no class (``NOT_PROVIDED``, ``CAUSATIVE``) are ignored.
* All text uses the ``english`` configuration. Labels were stemmed on the way
  in but queries were not, so "cysts" could not match "cysts". Author names are
  kept unstemmed as well, because some surnames are English stop words.
* Diseases marked as excluded no longer label or describe an individual, as
  was already the case for excluded phenotypes.
* Text of records that contains "@" is left out, because public responses redact
  strings that hold an email address. A variant identified by such text is
  omitted; a label falls back to the next best value.
* JSON arrays are read with lax jsonpath, so one malformed record cannot make
  every later refresh fail.

Revision ID: a3c0f1e20003
Revises: a3c0f1e20002
Create Date: 2026-12-22
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "a3c0f1e20003"
down_revision = "a3c0f1e20002"
branch_labels = None
depends_on = None

_PREVIOUS_DEFINITION = "f9b2c7e1a4d8_search_mv_descriptive_individual_label.py"

# jsonpath filter for strings that may be shown to the public.
_PUBLIC = '? (!(@ like_regex "@"))'

_CREATE_VIEW = """
CREATE MATERIALIZED VIEW global_search_index AS
WITH public_heads AS MATERIALIZED (
    SELECT p.phenopacket_id, r.content_jsonb AS content
    FROM phenopackets p
    JOIN phenopacket_revisions r ON r.id = p.head_published_revision_id
    WHERE p.deleted_at IS NULL
      AND p.state = 'published'
      AND p.head_published_revision_id IS NOT NULL
      AND r.state = 'published'
      AND p.phenopacket_id NOT LIKE 'e2e-%'
),
variant_records AS (
    SELECT
        gi->'variantInterpretation'->'variationDescriptor' AS descriptor,
        (
            SELECT class
            FROM (VALUES
                (1, gi->'variantInterpretation'->>'acmgPathogenicityClassification'),
                (2, gi->>'interpretationStatus')
            ) AS stated (priority, class)
            WHERE class IN ('PATHOGENIC', 'LIKELY_PATHOGENIC',
                'UNCERTAIN_SIGNIFICANCE', 'LIKELY_BENIGN', 'BENIGN')
            ORDER BY priority
            LIMIT 1
        ) AS pathogenicity
    FROM public_heads h
    CROSS JOIN LATERAL jsonb_path_query(
        h.content,
        '$.interpretations[*].diagnosis.genomicInterpretations[*]'
    ) AS gi
)
SELECT
    'gene_' || id::text AS id,
    symbol AS label,
    'Gene'::text AS type,
    'Symbol'::text AS subtype,
    setweight(to_tsvector('english', symbol), 'A') ||
    setweight(to_tsvector('english', COALESCE(name, '')), 'B') AS search_vector,
    name AS extra_info
FROM genes

UNION ALL
SELECT
    'domain_' || id::text,
    name,
    'Gene Feature'::text,
    'Domain'::text,
    to_tsvector('english', name),
    short_name
FROM protein_domains

UNION ALL
SELECT
    'transcript_' || id::text,
    transcript_id,
    'Gene Feature'::text,
    'Transcript'::text,
    to_tsvector('english', transcript_id),
    NULL::text
FROM transcripts

UNION ALL
SELECT
    'pub_' || pm.pmid,
    pm.title,
    'Publication'::text,
    'Article'::text,
    setweight(to_tsvector('english', pm.title), 'A') ||
    setweight(to_tsvector('english', a.names), 'B') ||
    setweight(to_tsvector('simple', a.names), 'B') ||
    setweight(to_tsvector('english', COALESCE(pm.journal, '')), 'C') ||
    setweight(to_tsvector('english', pm.pmid), 'A'),
    pm.journal
FROM publication_metadata pm
CROSS JOIN LATERAL (
    SELECT COALESCE(string_agg(name #>> '{}', ' '), '') AS names
    FROM jsonb_path_query(pm.authors, '$[*].name') AS name
) AS a
WHERE pm.title IS NOT NULL
  AND pm.pmid IN (
      SELECT ref #>> '{}'
      FROM public_heads h
      CROSS JOIN LATERAL jsonb_path_query(
          h.content, '$.metaData.externalReferences[*].id'
      ) AS ref
  )

UNION ALL
SELECT
    'pp_' || h.phenopacket_id,
    'Individual '
        || COALESCE(subject.id, h.phenopacket_id)
        || COALESCE(': ' || COALESCE(
            jsonb_path_query_first(
                h.content, '$.diseases[*] ? (!(@.excluded == true)).term.label <public>'
            ) #>> '{}',
            jsonb_path_query_first(
                h.content,
                '$.phenotypicFeatures[*] ? (!(@.excluded == true)).type.label <public>'
            ) #>> '{}'
        ), ''),
    'Phenopacket'::text,
    'Individual'::text,
    setweight(to_tsvector(
        'english',
        h.phenopacket_id || ' ' || COALESCE(subject.id, '')
    ), 'A') ||
    setweight(to_tsvector('english', COALESCE((
        SELECT string_agg(DISTINCT label #>> '{}', ' ')
        FROM jsonb_path_query(
            h.content, '$.diseases[*] ? (!(@.excluded == true)).term.label <public>'
        ) AS label
    ), '')), 'B') ||
    setweight(to_tsvector('english', COALESCE((
        SELECT string_agg(DISTINCT label #>> '{}', ' ')
        FROM jsonb_path_query(
            h.content,
            '$.phenotypicFeatures[*] ? (!(@.excluded == true)).type.label <public>'
        ) AS label
    ), '')), 'C'),
    NULL::text
FROM public_heads h
CROSS JOIN LATERAL (
    SELECT jsonb_path_query_first(h.content, '$.subject.id <public>') #>> '{}' AS id
) AS subject

UNION ALL
SELECT * FROM (
    SELECT DISTINCT ON (v.id)
        'var_' || v.id,
        v.label,
        'Variant'::text,
        COALESCE(v.molecule_context, 'genomic'),
        to_tsvector('english', concat_ws(' ', v.stated_label, v.symbol, (
            SELECT string_agg(value #>> '{}', ' ')
            FROM jsonb_path_query(
                v.descriptor, '$.expressions[*].value <public>'
            ) AS value
        ))),
        v.pathogenicity
    FROM (
        SELECT
            texts.*,
            COALESCE(
                stated_label,
                COALESCE(symbol, 'Unknown') || ':' ||
                COALESCE(first_expression, 'unknown')
            ) AS label
        FROM (
            SELECT
                descriptor,
                pathogenicity,
                jsonb_path_query_first(descriptor, '$.id <public>')
                    #>> '{}' AS id,
                jsonb_path_query_first(descriptor, '$.label <public>')
                    #>> '{}' AS stated_label,
                jsonb_path_query_first(descriptor, '$.geneContext.symbol <public>')
                    #>> '{}' AS symbol,
                jsonb_path_query_first(descriptor, '$.moleculeContext <public>')
                    #>> '{}' AS molecule_context,
                jsonb_path_query_first(descriptor, '$.expressions[0].value <public>')
                    #>> '{}' AS first_expression
            FROM variant_records
        ) AS texts
    ) AS v
    WHERE v.id IS NOT NULL
    ORDER BY
        v.id,
        array_position(
            ARRAY['PATHOGENIC', 'LIKELY_PATHOGENIC', 'UNCERTAIN_SIGNIFICANCE',
                  'LIKELY_BENIGN', 'BENIGN'],
            v.pathogenicity
        ),
        v.label
) AS unique_variants
"""

_INDEXES = (
    "CREATE UNIQUE INDEX idx_global_search_id ON global_search_index (id)",
    "CREATE INDEX idx_global_search_vector "
    "ON global_search_index USING gin (search_vector)",
    "CREATE INDEX idx_global_search_label_trgm "
    "ON global_search_index USING gin (label gin_trgm_ops)",
    "CREATE INDEX idx_global_search_type ON global_search_index (type)",
)


def _replace_view(create_statement: str) -> None:
    op.execute("DROP MATERIALIZED VIEW IF EXISTS global_search_index")
    op.execute(create_statement)
    for statement in _INDEXES:
        op.execute(statement)


def upgrade() -> None:
    """Create (and thereby populate) the corrected view."""
    _replace_view(_CREATE_VIEW.replace("<public>", _PUBLIC))


def downgrade() -> None:
    """Restore the view exactly as ``f9b2c7e1a4d8`` defined it."""
    path = Path(__file__).with_name(_PREVIOUS_DEFINITION)
    spec = importlib.util.spec_from_file_location("previous_search_view", path)
    assert spec is not None and spec.loader is not None
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    _replace_view(previous.CREATE_MV_NEW)
