"""Make usernames and emails unique regardless of letter case.

If accounts that differ only by case already exist, the index for that column
is skipped instead of failing the deployment, and nothing is merged or changed.
Lookups stay deterministic without the index (an exact match wins).

Revision ID: a4c000000001
Revises: a3c0f1e20004
Create Date: 2026-12-22
"""

from __future__ import annotations

import logging

import sqlalchemy as sa

from alembic import op

revision = "a4c000000001"
down_revision = "a3c0f1e20004"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_INDEXES = {
    "email": "uq_users_email_lower",
    "username": "uq_users_username_lower",
}


def upgrade() -> None:
    """Add a unique index on lower(email) and on lower(username)."""
    bind = op.get_bind()
    # Nobody may add a duplicate between the check and the index.
    op.execute("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE")
    for column, index in _INDEXES.items():
        create = f"CREATE UNIQUE INDEX {index} ON users (lower({column}::text))"
        duplicates = bind.execute(
            sa.text(
                "SELECT array_agg(id ORDER BY id) FROM users "
                f"GROUP BY lower({column}::text) HAVING count(*) > 1"
            )
        ).scalars()
        groups = [list(ids) for ids in duplicates]
        if groups:
            logger.warning(
                "SKIPPED index %s: users with these ids share the same %s apart "
                "from letter case: %s. Change or delete one of each group, then "
                "run: %s;",
                index,
                column,
                groups,
                create,
            )
            continue
        op.execute(create)


def downgrade() -> None:
    """Drop both indexes; either may have been skipped."""
    for index in _INDEXES.values():
        op.execute(f"DROP INDEX IF EXISTS {index}")
