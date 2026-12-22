"""The sync scripts work on the same data as the admin syncs."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app import database
from app.api.admin.sync_service import fetch_variants_to_sync
from app.phenopackets.models import Phenopacket, PhenopacketRevision
from app.publications.sync import SyncCounts
from app.reference.service import initialize_reference_data
from scripts import (
    backfill_publications,
    entrypoint_helpers,
    sync_publication_metadata,
    sync_variant_annotations,
)

SNV = "17-37739455-G-A"
CNV = "17-36459258-37832869-DEL"


@pytest.fixture
def script_env(monkeypatch):
    """Give the scripts the test database and record their index refreshes."""
    refreshes = []

    async def refresh(*args, **kwargs):
        refreshes.append(kwargs)
        return True

    for script in (
        backfill_publications,
        entrypoint_helpers,
        sync_publication_metadata,
        sync_variant_annotations,
    ):
        monkeypatch.setattr(script, "async_session_maker", database.async_session_maker)
        if hasattr(script, "schedule_refresh_if_stale"):
            monkeypatch.setattr(script, "schedule_refresh_if_stale", refresh)
    return refreshes


async def _store_record(db, actor):
    """Publish one record with an SNV, a CNV and two publications."""
    interpretations = [
        {
            "diagnosis": {
                "genomicInterpretations": [
                    {
                        "variantInterpretation": {
                            "variationDescriptor": {
                                "id": f"var-{value}",
                                "expressions": [{"syntax": "vcf", "value": value}],
                            }
                        }
                    }
                ]
            }
        }
        for value in (SNV, CNV)
    ]
    content = {
        "id": "REC-1",
        "interpretations": interpretations,
        "metaData": {"externalReferences": [{"id": "PMID:1"}, {"id": "PMID:2"}]},
    }
    row = Phenopacket(
        phenopacket_id="REC-1",
        phenopacket=content,
        subject_id="REC-1",
        subject_sex="UNKNOWN_SEX",
        state="published",
        revision=1,
    )
    db.add(row)
    await db.flush()
    revision = PhenopacketRevision(
        record_id=row.id,
        revision_number=1,
        state="published",
        content_jsonb=content,
        change_reason="init",
        actor_id=actor.id,
        to_state="published",
        is_head_published=True,
    )
    db.add(revision)
    await db.flush()
    row.head_published_revision_id = revision.id
    await db.commit()


@pytest.mark.asyncio
async def test_variant_script_annotates_cnvs(
    db_session, admin_user, script_env, monkeypatch
):
    """The script used to skip every variant with a start and an end."""
    await _store_record(db_session, admin_user)
    seen = []

    async def annotate(variant_ids, db, **kwargs):
        seen.extend(variant_ids)
        return {vid: {"variant_id": vid} for vid in variant_ids if vid != SNV}

    monkeypatch.setattr(
        sync_variant_annotations, "get_variant_annotations_batch", annotate
    )
    assert await sync_variant_annotations.main(dry_run=True) == 0
    assert seen == [] and script_env == []

    errors = await sync_variant_annotations.main(batch_size=1)
    assert sorted(seen) == sorted([SNV, CNV])
    assert seen == await fetch_variants_to_sync(db_session, force=True)
    assert errors == 1, "a variant without annotation is an error"
    assert len(script_env) == 1


@pytest.mark.asyncio
async def test_publication_scripts_plan_what_they_document(
    db_session, admin_user, script_env, monkeypatch
):
    """The startup sync takes citations only; the backfill takes everything."""
    await _store_record(db_session, admin_user)
    await db_session.execute(
        text(
            "INSERT INTO publication_metadata (pmid, title, authors, "
            "fulltext_fetched_at) VALUES ('PMID:1', 'Stored', '[]'::jsonb, now())"
        )
    )
    await db_session.commit()
    plans = []

    async def run(db, plan, *, fetched_by):
        plans.append((sorted(plan.citations), sorted(plan.fulltexts)))
        return SyncCounts(processed=len(plan.pmids) - 1, errors=1)

    for script in (sync_publication_metadata, backfill_publications):
        monkeypatch.setattr(script, "run_publication_sync", run)

    assert await sync_publication_metadata.main(dry_run=True) == 0
    assert plans == [] and script_env == []

    assert await sync_publication_metadata.main() == 1
    await sync_publication_metadata.main(force=True, limit=1)
    await backfill_publications.main()
    await backfill_publications.main(force=True)
    assert plans == [
        (["PMID:2"], []),
        (["PMID:1"], []),
        (["PMID:2"], ["PMID:2"]),
        (["PMID:2"], ["PMID:1", "PMID:2"]),
    ]
    assert len(script_env) == 4


@pytest.mark.asyncio
async def test_entrypoint_counts_match_the_syncs(db_session, admin_user, script_env):
    """Counting anything else starts a sync on every container start."""
    await _store_record(db_session, admin_user)
    await initialize_reference_data(db_session)
    counts = {
        name: await count() for name, count in entrypoint_helpers.COMMANDS.items()
    }
    assert (counts["publication_metadata"], counts["pmids"]) == (0, 2)
    assert (counts["variant_annotations"], counts["variants"]) == (0, 2)
    assert counts["chr17q12_genes"] >= 1
    assert counts["genomes"] == 1

    await db_session.execute(
        text(
            "INSERT INTO publication_metadata (pmid, title, authors) VALUES "
            "('PMID:1', 'Stored', '[]'::jsonb), "
            "('PMID:2', 'Title unavailable', '[]'::jsonb), "
            "('PMID:3', 'Not cited', '[]'::jsonb)"
        )
    )
    await db_session.execute(
        text(
            "INSERT INTO variant_annotations (variant_id, annotation) "
            "VALUES (:id, '{}'::jsonb)"
        ),
        {"id": CNV},
    )
    await db_session.commit()
    assert await entrypoint_helpers.count_publication_metadata() == 1
    assert await entrypoint_helpers.count_variant_annotations() == 1
