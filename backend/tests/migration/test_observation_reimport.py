"""Three-way re-import policy for source rows and curator-owned edits."""

from datetime import datetime, timezone

import pytest

from app.phenopackets.curation.laterality import modifier_vocabulary_from_rows
from app.phenopackets.curation.models import (
    CurationCorrection,
    Hnf1bCurationProfile,
    NotesObservation,
    ObservedValue,
    ReportObservation,
    SourceManifestRef,
    SubjectObservation,
)
from migration.phenopackets.observation_extractor import extract_observation
from migration.phenopackets.source_column_map import SOURCE_COLUMNS
from migration.reimport_merge import (
    ReimportConflict,
    ReimportDisposition,
    classify_reimport,
    merge_reimport,
)

_VOCABULARY = modifier_vocabulary_from_rows(
    [
        {"modifier": "Bilateral", "modifier_id": "HP:0012832"},
        {"modifier": "Unilateral", "modifier_id": "HP:0012833"},
        {"modifier": "Left", "modifier_id": "HP:0012835"},
        {"modifier": "Right", "modifier_id": "HP:0012834"},
    ],
    version_sha256="a" * 64,
)


def imported(*, report_id: str = "rep-1", row_number: int = 2, **cells):
    """Return the importer's own reading of one source row."""
    row = {entry.header: "NR" for entry in SOURCE_COLUMNS}
    row.update(
        individual_id="ind-1",
        report_id=report_id,
        ReviewBy="reviewer@example.test",
        ReviewDate="2026-08-09",
        **cells,
    )
    return extract_observation(
        row,
        row_number=row_number,
        source_system="fixture",
        dataset_key="hnf1b-registry",
        manifest_sha256="a" * 64,
        row_hmac_key=b"test-only-key",
        reviewer_mapping={"reviewer@example.test": ("reviewer-1", "Reviewer 1")},
        modifier_vocabulary=_VOCABULARY,
    )


def edited(observation: ReportObservation, note: str = "curated") -> ReportObservation:
    """Return the observation as a curator's report edit would leave it."""
    comment = ObservedValue(raw="NR", source_status="not_reported", value=note)
    return observation.model_copy(update={"notes": NotesObservation(comment=comment)})


def classify(baseline, current, incoming, *, has_correction=False):
    return classify_reimport(
        baseline=baseline,
        current=current,
        incoming=incoming,
        has_correction=has_correction,
    )


def test_unchanged_row_is_a_noop_even_when_it_moved_in_the_sheet():
    row = imported()
    assert classify(row, row, imported(row_number=99)) is ReimportDisposition.NOOP


def test_unchanged_row_keeps_a_curator_edit():
    row = imported()
    assert classify(row, edited(row), imported()) is ReimportDisposition.NOOP


def test_changed_row_replaces_an_unedited_observation():
    row = imported()
    assert (
        classify(row, row, imported(Comment="new"))
        is ReimportDisposition.REPLACE_IMPORTED_OBSERVATION
    )


def test_changed_row_conflicts_with_a_curator_edit():
    row = imported()
    with pytest.raises(ReimportConflict):
        classify(row, edited(row), imported(Comment="new"))


def test_changed_row_conflicts_with_a_correction():
    row = imported()
    with pytest.raises(ReimportConflict):
        classify(row, row, imported(Comment="new"), has_correction=True)


def test_changed_row_without_a_known_baseline_conflicts():
    """Without the importer's original there is no proof that nobody edited it."""
    row = imported()
    with pytest.raises(ReimportConflict):
        classify(None, row, imported(Comment="new"))


def test_new_importer_reading_of_the_same_row_updates_only_unedited_records():
    """A better parser may improve its own output, never undo a curator's."""
    incoming = imported()
    old_reading = edited(incoming, note=None).model_copy(
        update={"identifiers": incoming.identifiers.model_copy(update={"sex": None})}
    )
    # model_copy skips the imported-contract check, as an older profile would.
    assert (
        classify(old_reading, old_reading, incoming)
        is ReimportDisposition.REPLACE_IMPORTED_OBSERVATION
    )
    assert (
        classify(old_reading, edited(old_reading), incoming) is ReimportDisposition.NOOP
    )


def merge(current, baselines, incoming, *, corrections=()):
    profile = Hnf1bCurationProfile(
        source_subject_id="ind-1",
        observations_by_id={item.observation_id: item for item in current},
        corrections_by_id={item.correction_id: item for item in corrections},
    )
    return merge_reimport(
        profile=profile,
        baselines={item.observation_id: item for item in baselines},
        incoming=incoming,
        provider="fixture",
        dataset_id="hnf1b-registry",
    )


def test_merge_reports_no_change_when_every_row_is_unchanged():
    rows = [imported(), imported(report_id="rep-2")]
    assert merge([edited(rows[0]), rows[1]], rows, reversed(rows)) is None


def test_merge_adds_new_and_drops_withdrawn_reports():
    kept, withdrawn = imported(), imported(report_id="rep-2")
    added = imported(report_id="rep-3")
    merged = merge([kept, withdrawn], [kept, withdrawn], [kept, added])
    assert set(merged) == {kept.observation_id, added.observation_id}


def test_merge_never_touches_manual_observations():
    row = imported()
    manual = ReportObservation(
        observation_id="manual-1",
        origin="manual",
        source=SourceManifestRef(
            provider="fixture",
            dataset_id="hnf1b-registry",
            sheet="manual",
            manifest_sha256="sha256:m",
        ),
        identifiers=SubjectObservation(
            individual_id="ind-1", source_subject_id="ind-1", report_id="manual-1"
        ),
    )
    assert merge([row, manual], [row], [imported()]) is None
    merged = merge([row, manual], [row], [imported(Comment="new")])
    assert merged["manual-1"] == manual


@pytest.mark.parametrize("protection", ["edit", "correction"])
def test_withdrawn_report_with_curator_work_conflicts(protection):
    kept, withdrawn = imported(), imported(report_id="rep-2")
    correction = CurationCorrection(
        correction_id="c-1",
        json_pointer=(
            f"/observationsById/{withdrawn.observation_id}/case/duplicateCheck/value"
        ),
        preimage=None,
        postimage="no",
        source_manifest_sha256="a" * 64,
        reason="Checked.",
        actor_id=1,
        created_at=datetime(2026, 8, 9, tzinfo=timezone.utc),
    )
    current = edited(withdrawn) if protection == "edit" else withdrawn
    with pytest.raises(ReimportConflict, match="withdrawn"):
        merge(
            [kept, current],
            [kept, withdrawn],
            [kept],
            corrections=[correction] if protection == "correction" else [],
        )
