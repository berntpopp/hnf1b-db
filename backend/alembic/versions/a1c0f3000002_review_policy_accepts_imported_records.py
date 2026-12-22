"""Let imported records complete an independent review.

The typed source importer starts a record with a ``source_imported`` event. Two
review functions knew only ``created``, so a blocking issue on a record that was
imported and never published could not be resolved, and the record could never be
approved. The importer also did not count as a content contributor.

``app/phenopackets/review/policy.py`` holds the same two event lists.

Revision ID: a1c0f3000002
Revises: a1c0f3000001
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "a1c0f3000002"
down_revision = "a1c0f3000001"
branch_labels = None
depends_on = None

# function name -> (condition before this revision, condition after it)
_CONDITIONS = {
    "lock_phenopacket_for_resolution_event": (
        "walk_revision.event_type <> 'created'",
        "walk_revision.event_type NOT IN ('created','source_imported')",
    ),
    "require_independent_review_actor": (
        "('created','draft_created','draft_saved')",
        "('created','source_imported','draft_created','draft_saved')",
    ),
}


def _replace_condition(function: str, old: str, new: str) -> None:
    """Change one condition of an installed function and nothing else in it."""
    bind = op.get_bind()
    definition = bind.execute(
        sa.text("SELECT pg_get_functiondef(to_regproc(:name))"), {"name": function}
    ).scalar_one()
    if definition is None or definition.count(old) != 1:
        raise RuntimeError(f"unexpected definition of {function}(); not replaced")
    # The driver-level call keeps ":=" in the body from being read as a parameter.
    bind.exec_driver_sql(definition.replace(old, new))


def upgrade() -> None:
    """Accept ``source_imported`` as a record's first and a content event."""
    for function, (before, after) in _CONDITIONS.items():
        _replace_condition(function, before, after)


def downgrade() -> None:
    """Restore the conditions that knew manually created records only."""
    for function, (before, after) in _CONDITIONS.items():
        _replace_condition(function, after, before)
