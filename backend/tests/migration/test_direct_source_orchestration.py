"""The import CLI types one pinned snapshot losslessly and fails closed."""

import inspect
import json
from types import SimpleNamespace

import pytest

from app.ontology.conformance import OntologySourceError
from app.phenopackets.curation.models import AssessmentStatus, SourceStatus
from migration.direct_sheets_to_phenopackets import (
    DirectSheetsToPhenopackets,
    source_import_cli_configuration,
    write_dry_run_atomically,
)
from migration.phenopackets.observation_extractor import ObservationExtractionError
from tests.migration.source_fixtures import (
    CNV_ROW,
    REVIEWER,
    SNV_ROW,
    loaded_importer,
)


def test_direct_orchestration_has_no_embedded_sheet_authority_or_user_import():
    source = inspect.getsource(DirectSheetsToPhenopackets)
    assert "1jE4-HmyAh1FUK6Ph7AuHt2UDVW2mTINTWXBtAWqhVSw" not in source
    assert "UserImportService" not in source


@pytest.mark.asyncio
async def test_load_data_versions_laterality_from_modifier_sheet(monkeypatch):
    importer = await loaded_importer(monkeypatch, SNV_ROW)

    assert (
        importer.modifier_vocabulary.version_sha256
        == importer._source_manifest.sheets["Phenotype_modifier"].sha256
    )
    assert importer.publication_mapping["family-study"].pmid == "123456"
    assert importer.publication_mapping["family-study"].doi == "10.1000/family.study"


@pytest.mark.asyncio
async def test_direct_import_requires_a_pinned_snapshot_adapter(monkeypatch):
    monkeypatch.setattr(
        "migration.direct_sheets_to_phenopackets.settings.SOURCE_IMPORT_ENABLED", True
    )

    with pytest.raises(RuntimeError, match="pinned source snapshot"):
        await DirectSheetsToPhenopackets().load_data()


@pytest.mark.asyncio
async def test_source_cells_reach_the_ledger_without_type_guessing(monkeypatch):
    """A guessing CSV reader turns "NA"/"None" into blanks and 317 into 317.0."""
    importer = await loaded_importer(
        monkeypatch,
        {**SNV_ROW, "individual_id": "317", "Gout": "NA", "Seizures": "None"},
        {},
        {**CNV_ROW, "individual_id": "318", "Gout": ""},
    )
    observations = importer._build_typed_observations()

    assert set(observations) == {"317", "318"}
    (first,), (second,) = observations["317"], observations["318"]
    by_column = {item.column: item for item in first.phenotypes}
    assert by_column["Gout"].source_status is SourceStatus.NOT_APPLICABLE
    assert by_column["Seizures"].assessment_status is AssessmentStatus.EXCLUDED
    blank = next(item for item in second.phenotypes if item.column == "Gout")
    assert blank.source_status is SourceStatus.BLANK
    assert [first.source.row_number, second.source.row_number] == [2, 4]


@pytest.mark.asyncio
async def test_vocabulary_sheet_naming_a_wrong_term_stops_the_import(monkeypatch):
    """HP:0033133 is the opposite of the finding its row describes (defect T1)."""
    with pytest.raises(OntologySourceError, match="HP:0033132"):
        await loaded_importer(
            monkeypatch,
            SNV_ROW,
            phenotypes=[
                {
                    "phenotype_category": "Hyperechogenicity",
                    "phenotype_id": "HP:0033133",
                    "phenotype_name": "Renal cortical hyperechogenicity",
                    "phenotype_description": (
                        "Increased echogenecity of the kidney cortex."
                    ),
                }
            ],
        )


@pytest.mark.asyncio
async def test_every_unusable_row_is_reported_without_source_content(monkeypatch):
    importer = await loaded_importer(
        monkeypatch,
        {**SNV_ROW, "AgeReported": "12"},
        CNV_ROW,
        {**CNV_ROW, "report_id": "rep-3", "hg38_INFO": "NR"},
    )
    with pytest.raises(ObservationExtractionError) as error:
        importer._build_typed_observations()

    message = str(error.value)
    assert "2 Individuals rows" in message
    assert "row 2: AgeReported" in message
    assert "row 4: stated variant" in message
    assert "17q12 deletion" not in message


@pytest.mark.asyncio
async def test_repeated_report_id_is_refused(monkeypatch):
    """The report ID is the observation identity; one row would vanish silently."""
    importer = await loaded_importer(
        monkeypatch, SNV_ROW, {**CNV_ROW, "report_id": SNV_ROW["report_id"]}
    )
    with pytest.raises(ObservationExtractionError, match="row 3: repeats .* row 2"):
        importer._build_typed_observations()


@pytest.mark.asyncio
async def test_realistic_rows_project_to_complete_phenopackets(monkeypatch):
    """Sex, variant, verdict and citation of ordinary rows reach the projection."""
    importer = await loaded_importer(monkeypatch, SNV_ROW, CNV_ROW)
    snv, cnv = importer.build_typed_phenopackets()

    assert snv["subject"] == {"id": "ind-1", "sex": "FEMALE"}
    assert cnv["subject"] == {"id": "ind-2", "sex": "MALE"}
    interpretations = [
        item["diagnosis"]["genomicInterpretations"][0]["variantInterpretation"]
        for packet in (snv, cnv)
        for item in packet["interpretations"]
    ]
    assert [item["acmgPathogenicityClassification"] for item in interpretations] == [
        "LIKELY_PATHOGENIC",
        "PATHOGENIC",
    ]
    assert interpretations[0]["variationDescriptor"]["id"].startswith("ga4gh:VA.")
    assert (
        interpretations[1]["variationDescriptor"]["id"]
        == "var:HNF1B:17:36459258-37832869:DEL"
    )
    features = {
        item["type"]["id"]: item["excluded"] for item in snv["phenotypicFeatures"]
    }
    assert features == {"HP:0000107": False, "HP:0002917": True}
    assert snv["metaData"]["externalReferences"] == [
        {"id": "DOI:10.1000/family.study", "reference": "case_series"},
        {"id": "PMID:123456", "reference": "case_series"},
    ]


@pytest.mark.asyncio
async def test_projection_omits_reviewer_and_source_only_comment(monkeypatch):
    importer = await loaded_importer(monkeypatch, SNV_ROW)
    (packet,) = importer.build_typed_phenopackets()

    assert REVIEWER not in str(packet)
    assert "source-only comment" not in str(packet)
    assert "Family A" not in str(packet)
    modifiers = packet["phenotypicFeatures"][0]["modifiers"]
    assert [item["id"] for item in modifiers] == ["HP:0012833", "HP:0012835"]


@pytest.mark.asyncio
async def test_contradicting_reports_leave_only_the_disputed_field_out(monkeypatch):
    """One contradiction must not keep every other individual from importing."""
    importer = await loaded_importer(
        monkeypatch, SNV_ROW, {**SNV_ROW, "report_id": "rep-1b", "Sex": "male"}
    )
    (packet,) = importer.build_typed_phenopackets()
    assert packet["subject"] == {"id": "ind-1"}
    assert len(packet["interpretations"]) == 1


def test_dry_run_publication_is_atomic_when_serialization_fails(tmp_path, monkeypatch):
    destination = tmp_path / "phenopackets.json"

    def fail_dump(*_args, **_kwargs):
        raise OSError("injected serialization failure")

    monkeypatch.setattr(json, "dump", fail_dump)

    with pytest.raises(OSError, match="injected serialization failure"):
        write_dry_run_atomically(destination, [{"id": "fixture"}])

    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_migrate_uses_typed_apply_when_session_and_actor_are_injected(
    monkeypatch,
):
    migration = DirectSheetsToPhenopackets()
    observations = {"fixture-subject": []}
    applied: list[tuple[object, object, object]] = []

    async def load_data():
        migration._source_manifest = object()

    async def apply_typed(db, *, actor, observations_by_subject):
        applied.append((db, actor, observations_by_subject))

    monkeypatch.setattr(
        "migration.direct_sheets_to_phenopackets.settings.SOURCE_IMPORT_ENABLED", True
    )
    monkeypatch.setattr(migration, "load_data", load_data)
    monkeypatch.setattr(
        migration, "_build_typed_observations", lambda **_: observations
    )
    monkeypatch.setattr(migration, "_project_typed_observations", lambda _: [])
    monkeypatch.setattr(migration, "apply_typed", apply_typed)

    session, actor = object(), object()
    await migration.migrate(db=session, actor=actor)

    assert applied == [(session, actor, observations)]


@pytest.mark.asyncio
async def test_limited_import_is_refused_before_loading_unless_dry_run():
    """A partial snapshot would retire every individual it leaves out."""
    with pytest.raises(RuntimeError, match="dry-run"):
        await DirectSheetsToPhenopackets().migrate(limit=20, test_mode=True)


def test_cli_configuration_requires_pinned_local_snapshot_and_safe_identities(tmp_path):
    settings = SimpleNamespace(
        DATABASE_URL="postgresql+asyncpg://hnf1b_user:hnf1b_pass@localhost:5433/hnf1b_test",
        SOURCE_IMPORT_FIXTURE_DIR=str(tmp_path),
        SOURCE_IMPORT_MANIFEST_SHA256="a" * 64,
        SOURCE_IMPORT_ROW_HMAC_KEY="fixture-hmac-key-not-a-real-secret",
        SOURCE_IMPORT_REVIEWER_MAPPING_JSON=json.dumps(
            {"reviewer@example.test": ["reviewer-1", "Reviewer 1"]}
        ),
        SOURCE_IMPORT_ACTOR_ID=7,
    )

    configured = source_import_cli_configuration(settings)

    assert configured.actor_id == 7
    assert configured.adapter.expected_manifest_sha256 == "a" * 64
    assert configured.reviewer_mapping == {
        "reviewer@example.test": ("reviewer-1", "Reviewer 1")
    }

    settings.SOURCE_IMPORT_ROW_HMAC_KEY = ""
    with pytest.raises(RuntimeError, match="HMAC"):
        source_import_cli_configuration(settings)

    settings.SOURCE_IMPORT_ROW_HMAC_KEY = "fixture-hmac-key-not-a-real-secret"
    settings.SOURCE_IMPORT_REVIEWER_MAPPING_JSON = json.dumps(
        {"reviewer@example.test": ["reviewer@example.test", "Reviewer 1"]}
    )
    with pytest.raises(RuntimeError, match="reviewer mapping"):
        source_import_cli_configuration(settings)
