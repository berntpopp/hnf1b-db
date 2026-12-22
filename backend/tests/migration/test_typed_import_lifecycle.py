"""Realistic snapshots imported, curated and re-imported against PostgreSQL."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.phenopackets.curation.import_models import (
    PhenopacketSubjectBinding,
    SourceImportRun,
)
from app.phenopackets.curation.models import Hnf1bCurationProfile, ObservedValue
from app.phenopackets.models import (
    ApprovalAttestation,
    Phenopacket,
    PhenopacketRevision,
)
from app.phenopackets.repositories.visibility import resolve_curator_content
from app.phenopackets.services.state_service import PhenopacketStateService
from app.phenopackets.validation.domain import DomainValidator
from app.phenopackets.validation.variant_validator import VariantValidator
from migration.reimport_merge import ReimportConflict
from migration.typed_import_service import TypedImportApplyError
from tests.migration.source_fixtures import CNV_ROW, SNV_ROW, loaded_importer


@pytest.fixture
def import_rows(monkeypatch, db_session, curator_user):
    """Import one snapshot through the CLI's load, build and apply steps."""

    async def run(*rows, actor=curator_user):
        importer = await loaded_importer(monkeypatch, *rows)
        await importer.apply_typed(db_session, actor=actor)

    return run


async def _record(db_session, subject_id: str) -> Phenopacket:
    # The session does not autoflush; reloading would drop pending changes.
    await db_session.flush()
    return (
        await db_session.execute(
            select(Phenopacket)
            .where(Phenopacket.subject_id == subject_id)
            .options(selectinload(Phenopacket.editing_revision))
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _revisions(db_session, subject_id: str) -> int:
    record = await _record(db_session, subject_id)
    return await db_session.scalar(
        select(func.count())
        .select_from(PhenopacketRevision)
        .where(PhenopacketRevision.record_id == record.id)
    )


@pytest.fixture
def publish(db_session, curator_user, another_curator, admin_user):
    """Take a subject's import draft through review to publication."""

    async def run(subject_id: str) -> Phenopacket:
        service = PhenopacketStateService(db_session)
        record = await _record(db_session, subject_id)
        record, candidate = await service.transition(
            record.id,
            to_state="in_review",
            reason="submit",
            expected_revision=record.revision,
            actor=curator_user,
        )
        record, approved = await service.transition(
            record.id,
            to_state="approved",
            reason="approve",
            expected_revision=record.revision,
            actor=another_curator,
            candidate_revision_id=candidate.id,
            candidate_content_sha256=candidate.content_sha256,
            attestation=ApprovalAttestation(
                independent_review=True, no_unmanaged_conflict=True
            ),
        )
        record, _ = await service.transition(
            record.id,
            to_state="published",
            reason="publish",
            expected_revision=record.revision,
            actor=admin_user,
            approved_revision_id=approved.id,
            approved_content_sha256=approved.content_sha256,
        )
        await db_session.flush()
        return record

    return run


@pytest.fixture
def curate_note(db_session, curator_user):
    """Save a curator's report edit, as the report workspace does."""

    async def run(subject_id: str, note: str) -> None:
        record = await _record(db_session, subject_id)
        document = resolve_curator_content(record)
        profile = Hnf1bCurationProfile.model_validate(document["hnf1bCuration"])
        observation_id, observation = next(iter(profile.observations_by_id.items()))
        comment = observation.notes.comment
        observation = observation.model_copy(
            update={
                "notes": observation.notes.model_copy(
                    update={
                        "comment": ObservedValue(
                            raw=comment.raw,
                            source_status=comment.source_status,
                            value=note,
                        )
                    }
                )
            }
        )
        block = document["hnf1bCuration"]
        await PhenopacketStateService(db_session).edit_record(
            record.id,
            new_content={
                **document,
                "hnf1bCuration": {
                    **block,
                    "observationsById": {
                        **block["observationsById"],
                        observation_id: observation.model_dump(
                            by_alias=True, mode="json"
                        ),
                    },
                },
            },
            change_reason="curate",
            expected_revision=record.revision,
            actor=curator_user,
        )
        await db_session.flush()

    return run


async def _notes(db_session, subject_id: str) -> set[str | None]:
    content = resolve_curator_content(await _record(db_session, subject_id))
    return {
        item["notes"]["comment"]["value"]
        for item in content["hnf1bCuration"]["observationsById"].values()
    }


@pytest.mark.asyncio
async def test_imported_drafts_are_complete_and_curators_can_save_them(
    db_session, import_rows
):
    """The whole path: sheet bytes, typed ledger, projection, stored draft."""
    await import_rows(SNV_ROW, CNV_ROW)

    snv = await _record(db_session, "ind-1")
    cnv = await _record(db_session, "ind-2")
    assert (snv.subject_sex, cnv.subject_sex) == ("FEMALE", "MALE")
    for record in (snv, cnv):
        content = resolve_curator_content(record)
        (interpretation,) = content["interpretations"]
        (genomic,) = interpretation["diagnosis"]["genomicInterpretations"]
        descriptor = genomic["variantInterpretation"]["variationDescriptor"]
        assert VariantValidator().validate_variant_formats(descriptor) == []
        assert await DomainValidator(db_session).validate(content) == []


@pytest.mark.asyncio
async def test_contradicting_reports_import_as_a_draft_that_cannot_be_published(
    db_session, import_rows, publish
):
    await import_rows(SNV_ROW, {**SNV_ROW, "report_id": "rep-1b", "Sex": "male"})

    content = resolve_curator_content(await _record(db_session, "ind-1"))
    (conflict,) = content["hnf1bCuration"]["projection"]["blockingConflicts"]
    assert conflict["conflictKey"] == "subject:sex"
    with pytest.raises(PhenopacketStateService.InvalidTransition):
        await publish("ind-1")


@pytest.mark.asyncio
async def test_reimport_touches_only_individuals_whose_rows_changed(
    db_session, import_rows, publish, curate_note
):
    """One edited cell must not open a draft for every other individual."""
    await import_rows(SNV_ROW, CNV_ROW)
    await publish("ind-1")
    await publish("ind-2")
    before = await _revisions(db_session, "ind-2")

    await import_rows({**SNV_ROW, "Comment": "revised"}, CNV_ROW)

    assert (await _record(db_session, "ind-1")).editing_revision_id is not None
    assert (await _record(db_session, "ind-2")).editing_revision_id is None
    assert await _revisions(db_session, "ind-2") == before
    run = await db_session.scalar(
        select(SourceImportRun).where(SourceImportRun.status == "applied")
    )
    assert run.summary_jsonb["outcomes"] == {"updated": 1, "unchanged": 1}

    # The open draft of ind-1 does not block a snapshot that leaves it alone.
    await import_rows(
        {**SNV_ROW, "Comment": "revised"}, {**CNV_ROW, "Comment": "revised too"}
    )
    assert await _notes(db_session, "ind-2") == {"revised too"}


@pytest.mark.asyncio
async def test_reimport_keeps_a_curator_edit_of_an_unchanged_row(
    db_session, import_rows, publish, curate_note
):
    second = {**SNV_ROW, "report_id": "rep-1b"}
    await import_rows(SNV_ROW)
    await curate_note("ind-1", "curated")
    await publish("ind-1")

    await import_rows(SNV_ROW, second)

    assert await _notes(db_session, "ind-1") == {"curated", "source-only comment"}


@pytest.mark.asyncio
async def test_reimport_names_every_record_changed_on_both_sides_and_writes_nothing(
    db_session, import_rows, publish, curate_note
):
    await import_rows(SNV_ROW, CNV_ROW)
    for subject_id in ("ind-1", "ind-2"):
        await curate_note(subject_id, "curated")
        await publish(subject_id)
    before = [await _revisions(db_session, item) for item in ("ind-1", "ind-2")]

    with pytest.raises(ReimportConflict) as error:
        await import_rows(
            {**SNV_ROW, "Comment": "revised"}, {**CNV_ROW, "Comment": "revised"}
        )

    assert "phenopacket-ind-1" in str(error.value)
    assert "phenopacket-ind-2" in str(error.value)
    after = [await _revisions(db_session, item) for item in ("ind-1", "ind-2")]
    assert after == before
    assert (
        await db_session.scalar(select(func.count()).select_from(SourceImportRun)) == 1
    )


@pytest.mark.asyncio
async def test_individual_that_leaves_the_sheet_and_returns_keeps_its_record(
    db_session, import_rows
):
    async def active():
        return dict(
            (
                await db_session.execute(
                    select(
                        PhenopacketSubjectBinding.source_subject_id,
                        PhenopacketSubjectBinding.active,
                    )
                )
            ).all()
        )

    await import_rows(SNV_ROW, CNV_ROW)
    original = (await _record(db_session, "ind-1")).id
    await import_rows(CNV_ROW)
    assert await active() == {"ind-1": False, "ind-2": True}

    await import_rows(
        SNV_ROW, CNV_ROW, {**SNV_ROW, "individual_id": "ind-3", "report_id": "rep-3"}
    )

    assert await active() == {"ind-1": True, "ind-2": True, "ind-3": True}
    assert (await _record(db_session, "ind-1")).id == original
    assert await _revisions(db_session, "ind-1") == 1


@pytest.mark.asyncio
async def test_going_back_to_an_earlier_snapshot_applies_it_again(
    db_session, import_rows, publish
):
    """An older snapshot is only "already applied" while it is the newest one."""
    await import_rows(SNV_ROW)
    await publish("ind-1")
    await import_rows({**SNV_ROW, "Comment": "mistake"})
    await publish("ind-1")

    await import_rows(SNV_ROW)

    assert await _notes(db_session, "ind-1") == {"source-only comment"}
    statuses = (
        await db_session.scalars(
            select(SourceImportRun.status).order_by(SourceImportRun.started_at)
        )
    ).all()
    assert sorted(statuses) == ["applied", "superseded", "superseded"]


@pytest.mark.asyncio
@pytest.mark.parametrize("deleted", [False, True])
async def test_existing_unbound_record_is_reported_before_anything_is_written(
    db_session, import_rows, deleted
):
    db_session.add(
        Phenopacket(
            deleted_at=func.now() if deleted else None,
            phenopacket_id="phenopacket-ind-1",
            phenopacket={"id": "phenopacket-ind-1", "subject": {"id": "ind-1"}},
            subject_id="ind-1",
        )
    )
    await db_session.flush()

    with pytest.raises(TypedImportApplyError, match="phenopacket-ind-1"):
        await import_rows(SNV_ROW, CNV_ROW)

    assert (
        await db_session.scalar(
            select(func.count())
            .select_from(Phenopacket)
            .execution_options(include_deleted=True)
        )
        == 1
    )


@pytest.mark.asyncio
async def test_changed_row_of_a_deleted_record_does_not_revive_it(
    db_session, import_rows
):
    await import_rows(SNV_ROW)
    record = await _record(db_session, "ind-1")
    record.deleted_at = func.now()
    await db_session.flush()

    with pytest.raises(ReimportConflict, match="retired record"):
        await import_rows({**SNV_ROW, "Comment": "revised"})


@pytest.mark.asyncio
async def test_reimport_keeps_document_parts_the_projection_does_not_own(
    db_session, import_rows, curator_user, publish
):
    """Measurements and files a curator added are not source statements."""
    await import_rows(SNV_ROW)
    record = await _record(db_session, "ind-1")
    await PhenopacketStateService(db_session).edit_record(
        record.id,
        new_content={
            **resolve_curator_content(record),
            "measurements": [
                {
                    "assay": {"id": "LOINC:2160-0", "label": "Creatinine"},
                    "value": {
                        "quantity": {
                            "unit": {"id": "UCUM:mg/dL", "label": "mg/dL"},
                            "value": 1.4,
                        }
                    },
                }
            ],
        },
        change_reason="add measurement",
        expected_revision=record.revision,
        actor=curator_user,
    )
    await publish("ind-1")

    await import_rows({**SNV_ROW, "Comment": "revised"})

    content = resolve_curator_content(await _record(db_session, "ind-1"))
    assert content["measurements"][0]["assay"]["id"] == "LOINC:2160-0"
