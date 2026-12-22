"""Let variant_annotations.variant_id hold ids of long indels.

Revision ID: a5c0d1e2f301
Revises: f2a1c0d9e8b7
Create Date: 2026-12-22

The id contains the full reference and alternate sequence, so an indel can
exceed ``varchar(100)``. Such a variant could never be stored and was fetched
again by every sync. The check constraint still limits the format.
"""

from alembic import op

revision = "a5c0d1e2f301"
down_revision = "f2a1c0d9e8b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Widen the column; this does not rewrite the table."""
    op.execute("ALTER TABLE variant_annotations ALTER COLUMN variant_id TYPE text")


def downgrade() -> None:
    """Restore the limit, dropping cached rows that no longer fit."""
    op.execute("DELETE FROM variant_annotations WHERE length(variant_id) > 100")
    op.execute(
        "ALTER TABLE variant_annotations ALTER COLUMN variant_id TYPE varchar(100)"
    )
