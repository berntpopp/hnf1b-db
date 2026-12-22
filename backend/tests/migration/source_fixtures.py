"""Synthetic curation-sheet snapshots shaped like the real 60-column source."""

from __future__ import annotations

import csv
from collections.abc import Sequence
from io import StringIO

from app.phenopackets.curation.source_manifest import (
    EXPECTED_HEADERS,
    build_source_manifest,
)
from migration.data_sources.source_adapter import SourceSnapshot
from migration.direct_sheets_to_phenopackets import DirectSheetsToPhenopackets

REVIEWER = "reviewer@example.test"

SNV_ROW = {
    "individual_id": "ind-1",
    "report_id": "rep-1",
    "IndividualIdentifier": "Family A / II-2",
    "Publication": "family-study",
    "PublicationType": "case series",
    "Cohort": "born",
    "Sex": "female",
    "FamilyHistory": "unknown",
    "AgeOnset": "1y9m",
    "AgeReported": "12 years",
    "VariantType": "SNV",
    "VariantReported": "c.406C>G, p.Gln136Glu",
    "hg38": "chr17-37739640-G-C",
    "Varsome": "HNF1B(NM_000458.4):c.406C>G (p.Gln136Glu)",
    "DetecionMethod": "sequencing",
    "Segregation": "de novo",
    "verdict_classification": "Likely pathogenic",
    "criteria_classification": "PM2, PP3",
    "system_classification": "ACMG",
    "date_classification": "2026-08-09",
    "RenalCysts": "unilateral left",
    "Hypomagnesemia": "no",
    "Gout": "NA",
    "Comment": "source-only comment",
}

CNV_ROW = {
    "individual_id": "ind-2",
    "report_id": "rep-2",
    "Publication": "PMID:654321",
    "PublicationType": "case report",
    "Cohort": "fetus",
    "Sex": "m",
    "AgeOnset": "28w3d",
    "VariantType": "Deletion",
    "VariantReported": "17q12 deletion",
    "hg38_INFO": "IMPRECISE;SVTYPE=DEL;END=37832869;SVLEN=-1373610",
    "hg38": "chr17-36459258-T-<DEL>",
    "verdict_classification": "Pathogenic",
    "Hyperechogenicity": "bilateral",
}


def csv_sheet(name: str, rows: Sequence[dict[str, str]]) -> bytes:
    """Render one sheet; an Individuals cell not named by a row is ``NR``.

    An empty row dictionary renders as a blank spreadsheet row.
    """
    headers = EXPECTED_HEADERS[name]
    default = "NR" if name == "Individuals" else ""
    handle = StringIO()
    writer = csv.writer(handle)
    writer.writerow(headers)
    for row in rows:
        filler = default if row else ""
        writer.writerow([row.get(header, filler) for header in headers])
    return handle.getvalue().encode()


def snapshot(
    *rows: dict[str, str], phenotypes: Sequence[dict[str, str]] | None = None
) -> SourceSnapshot:
    """Build a complete snapshot around the given Individuals rows."""
    sheets = {
        "Individuals": csv_sheet(
            "Individuals",
            [
                {"ReviewBy": REVIEWER, "ReviewDate": "2026-08-09", **row} if row else {}
                for row in rows
            ],
        ),
        "Phenotypes": csv_sheet(
            "Phenotypes",
            phenotypes
            or [
                {
                    "phenotype_category": "RenalCysts",
                    "phenotype_id": "HP:0000107",
                    "phenotype_name": "Renal cyst",
                }
            ],
        ),
        "Phenotype_modifier": csv_sheet(
            "Phenotype_modifier",
            [
                {"modifier": label, "modifier_id": term_id}
                for label, term_id in (
                    ("Bilateral", "HP:0012832"),
                    ("Unilateral", "HP:0012833"),
                    ("Left", "HP:0012835"),
                    ("Right", "HP:0012834"),
                )
            ],
        ),
        "Publications": csv_sheet(
            "Publications",
            [
                {
                    "publication_id": "study-2026",
                    "publication_alias": "family-study",
                    "PMID": "123456",
                    "DOI": "10.1000/family.study",
                }
            ],
        ),
    }
    manifest = build_source_manifest(
        source_system="local_fixture", dataset_key="hnf1b-registry", sheets=sheets
    )
    return SourceSnapshot(manifest=manifest, raw_sheets=sheets)


class FixtureAdapter:
    """Serve one prepared snapshot through the source-adapter interface."""

    def __init__(self, source: SourceSnapshot) -> None:
        """Hold the snapshot to return."""
        self._source = source

    async def load(self) -> SourceSnapshot:
        """Return the prepared snapshot."""
        return self._source


async def loaded_importer(
    monkeypatch, *rows: dict[str, str], **sheets
) -> DirectSheetsToPhenopackets:
    """Return an importer that has loaded the rows through the enabled path."""
    monkeypatch.setattr(
        "migration.direct_sheets_to_phenopackets.settings.SOURCE_IMPORT_ENABLED", True
    )
    importer = DirectSheetsToPhenopackets(
        source_adapter=FixtureAdapter(snapshot(*rows, **sheets)),
        reviewer_mapping={REVIEWER: ("reviewer-1", "Reviewer 1")},
        row_hmac_key=b"test-only-key",
    )
    await importer.load_data()
    return importer
