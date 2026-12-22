"""Backfill the subject columns that edits used to leave stale.

``phenopackets.subject_id`` and ``subject_sex`` were written once, when a record
was created. Later corrections changed the document only, so curator search
filtered on outdated values. The ORM now keeps the columns in step; this brings
existing rows, soft-deleted ones included, up to date.

Revision ID: a1c0f3000001
Revises: f2a1c0d9e8b7
Create Date: 2026-12-22
"""

from __future__ import annotations

from alembic import op

revision = "a1c0f3000001"
down_revision = "f2a1c0d9e8b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Copy the subject of each stored document into its columns.

    Rows that already agree are skipped, so a second run changes nothing.
    ``updated_at`` stays as it is: no curator edited these records now.
    """
    op.execute(
        """
        WITH subjects AS (
            SELECT id,
                   phenopacket->'subject'->>'id' AS subject_id,
                   COALESCE(phenopacket->'subject'->>'sex', 'UNKNOWN_SEX')
                       AS subject_sex
              FROM phenopackets
             WHERE jsonb_typeof(phenopacket->'subject') = 'object'
        )
        UPDATE phenopackets AS packet
           SET subject_id = subjects.subject_id,
               subject_sex = subjects.subject_sex
          FROM subjects
         WHERE subjects.id = packet.id
           AND (packet.subject_id, packet.subject_sex)
               IS DISTINCT FROM (subjects.subject_id, subjects.subject_sex)
           -- Column widths; such a document predates today's validation.
           AND COALESCE(length(subjects.subject_id), 0) <= 100
           AND length(subjects.subject_sex) <= 20
        """
    )


def downgrade() -> None:
    """Keep the corrected values; the stale ones are not worth restoring."""
