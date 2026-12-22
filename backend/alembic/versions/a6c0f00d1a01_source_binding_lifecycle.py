"""Keep retired subject bindings and superseded source import runs.

Revision ID: a6c0f00d1a01
Revises: a5c0d1e2f302
Create Date: 2026-12-22

A subject missing from a snapshot lost its binding while its record stayed, so
its return broke the import on the record's unique ID. Bindings now carry an
``active`` flag like report bindings already do.

An applied run stayed "applied" after a newer snapshot replaced it, so
re-supplying the older snapshot was skipped as already applied. Replaced runs
are now ``superseded``.
"""

from __future__ import annotations

from alembic import op

revision = "a6c0f00d1a01"
down_revision = "a5c0d1e2f302"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the binding flag and the superseded status, then backfill runs."""
    op.execute(
        "ALTER TABLE phenopacket_subject_bindings "
        "ADD COLUMN active boolean NOT NULL DEFAULT true"
    )
    op.execute(
        "ALTER TABLE source_import_runs DROP CONSTRAINT "
        "ck_source_import_runs_ck_source_import_run_status"
    )
    op.execute(
        "ALTER TABLE source_import_runs ADD CONSTRAINT "
        "ck_source_import_runs_ck_source_import_run_status "
        "CHECK (status IN ('staged', 'validated', 'applying', 'applied', 'failed', "
        "'superseded'))"
    )
    op.execute(
        """
        UPDATE source_import_runs AS run
        SET status = 'superseded'
        FROM (
            SELECT r.id,
                   row_number() OVER (
                       PARTITION BY s.dataset_id
                       ORDER BY r.completed_at DESC NULLS LAST,
                                r.started_at DESC, r.id DESC
                   ) AS recency
            FROM source_import_runs r
            JOIN source_snapshots s ON s.id = r.snapshot_id
            WHERE r.status = 'applied'
        ) AS ranked
        WHERE ranked.id = run.id AND ranked.recency > 1
        """
    )


def downgrade() -> None:
    """Return to the five statuses and drop the binding flag.

    A superseded run becomes ``applied`` again, except where that would break
    the one-applied-run-per-snapshot index; those repeats become ``failed``.
    """
    op.execute(
        """
        UPDATE source_import_runs AS run
        SET status = CASE WHEN ranked.recency = 1 THEN 'applied' ELSE 'failed' END
        FROM (
            SELECT id, status,
                   row_number() OVER (
                       PARTITION BY snapshot_id, transformer_version,
                                    projection_version
                       ORDER BY (status = 'applied') DESC,
                                completed_at DESC NULLS LAST,
                                started_at DESC, id DESC
                   ) AS recency
            FROM source_import_runs
            WHERE status IN ('applied', 'superseded')
        ) AS ranked
        WHERE ranked.id = run.id AND ranked.status = 'superseded'
        """
    )
    op.execute(
        "ALTER TABLE source_import_runs DROP CONSTRAINT "
        "ck_source_import_runs_ck_source_import_run_status"
    )
    op.execute(
        "ALTER TABLE source_import_runs ADD CONSTRAINT "
        "ck_source_import_runs_ck_source_import_run_status "
        "CHECK (status IN ('staged', 'validated', 'applying', 'applied', 'failed'))"
    )
    op.execute("ALTER TABLE phenopacket_subject_bindings DROP COLUMN active")
