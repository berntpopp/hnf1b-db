"""Correct the seeded GRCh38 coordinates of HNF1B.

Revision ID: a5c0d1e2f302
Revises: a5c0d1e2f301
Create Date: 2026-12-22

The reference import placed the gene, its coding region and its exons at
17:36,098,063-36,112,306. That matches neither GRCh38 nor the size of the gene.
The import skips rows that exist, so correcting its constants does not repair a
database. The values below are those of the MANE Select transcript NM_000458.4
(Ensembl ENST00000617811.5): minus strand, 1-based, inclusive. MANE pairs it
with the protein NP_000449.1.

Only rows of NM_000458.4 and of its gene on GRCh38 change. A gene row that the
Ensembl region sync has already corrected is left alone.
"""

import sqlalchemy as sa

from alembic import op

revision = "a5c0d1e2f302"
down_revision = "a5c0d1e2f301"
branch_labels = None
depends_on = None

_START, _END = 37686431, 37745059
_CDS_START, _CDS_END = 37687372, 37744884
_EXONS = (
    (1, 37744541, 37745059),
    (2, 37739440, 37739639),
    (3, 37733557, 37733821),
    (4, 37731595, 37731830),
    (5, 37710503, 37710663),
    (6, 37704917, 37705049),
    (7, 37700983, 37701177),
    (8, 37699076, 37699194),
    (9, 37686431, 37687392),
)

_TRANSCRIPT = """
    SELECT t.id
    FROM transcripts t
    JOIN genes g ON g.id = t.gene_id
    JOIN reference_genomes r ON r.id = g.genome_id
    WHERE t.transcript_id = 'NM_000458.4'
      AND g.symbol = 'HNF1B'
      AND r.name = 'GRCh38'
"""


def upgrade() -> None:
    """Write the MANE Select coordinates; running it again changes nothing."""
    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            UPDATE genes g
            SET start = :start, "end" = :end, updated_at = now()
            FROM reference_genomes r
            WHERE r.id = g.genome_id
              AND r.name = 'GRCh38'
              AND g.symbol = 'HNF1B'
              AND g."end" < :start
            """
        ),
        {"start": _START, "end": _END},
    )
    bind.execute(
        sa.text(
            f"""
            UPDATE transcripts
            SET cds_start = :start, cds_end = :end,
                protein_id = 'NP_000449.1', updated_at = now()
            WHERE id IN ({_TRANSCRIPT})
              AND (cds_start, cds_end, protein_id)
                  IS DISTINCT FROM (:start, :end, 'NP_000449.1')
            """
        ),
        {"start": _CDS_START, "end": _CDS_END},
    )
    for number, start, end in _EXONS:
        bind.execute(
            sa.text(
                f"""
                UPDATE exons
                SET start = :start, "end" = :end, updated_at = now()
                WHERE transcript_id IN ({_TRANSCRIPT})
                  AND exon_number = :number
                  AND (start, "end") IS DISTINCT FROM (:start, :end)
                """
            ),
            {"number": number, "start": start, "end": end},
        )
    op.execute(
        "COMMENT ON COLUMN transcripts.protein_id IS "
        "'RefSeq protein ID (e.g., ''NP_000449.1'')'"
    )


def downgrade() -> None:
    """Restore the column comment; the wrong coordinates are not brought back."""
    op.execute(
        "COMMENT ON COLUMN transcripts.protein_id IS "
        "'RefSeq protein ID (e.g., ''NP_000449.3'')'"
    )
