"""Fail-closed, content-addressed source manifest construction.

The migration pipeline never receives a partial collection of dataframes.  It
first receives an immutable manifest of every required raw sheet, validated
without logging source rows.
"""

from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass
from io import StringIO
from typing import Mapping, Sequence

REQUIRED_SHEETS = frozenset(
    {"Individuals", "Phenotypes", "Phenotype_modifier", "Publications"}
)

PHENOTYPE_COLUMNS = (
    "RenalInsufficancy",
    "Hyperechogenicity",
    "RenalCysts",
    "MulticysticDysplasticKidney",
    "KidneyBiopsy",
    "RenalHypoplasia",
    "SolitaryKidney",
    "UrinaryTractMalformation",
    "GenitalTractAbnormality",
    "AntenatalRenalAbnormalities",
    "Hypomagnesemia",
    "Hypokalemia",
    "Hyperuricemia",
    "Gout",
    "MODY",
    "PancreaticHypoplasia",
    "ExocrinePancreaticInsufficiency",
    "Hyperparathyroidism",
    "NeurodevelopmentalDisorder",
    "MentalDisease",
    "Seizures",
    "BrainAbnormality",
    "PrematureBirth",
    "CongenitalCardiacAnomalies",
    "EyeAbnormality",
    "ShortStature",
    "MusculoskeletalFeatures",
    "DysmorphicFeatures",
    "ElevatedHepaticTransaminase",
    "AbnormalLiverPhysiology",
)

INDIVIDUALS_HEADERS = (
    "individual_id",
    "report_id",
    "IndividualIdentifier",
    "Publication",
    "PublicationType",
    "DupCheck",
    "Problematic",
    "Cohort",
    "Sex",
    "FamilyHistory",
    "AgeOnset",
    "AgeReported",
    "VariantType",
    "VariantReported",
    "ID",
    "hg19_INFO",
    "hg19",
    "hg38_INFO",
    "hg38",
    "Varsome",
    "DetecionMethod",
    "Segregation",
    "verdict_classification",
    "criteria_classification",
    "comment_classification",
    "system_classification",
    "date_classification",
    *PHENOTYPE_COLUMNS,
    "Comment",
    "ReviewBy",
    "ReviewDate",
)

EXPECTED_HEADERS: dict[str, tuple[str, ...]] = {
    "Individuals": INDIVIDUALS_HEADERS,
    "Phenotypes": (
        "phenotype_category",
        "phenotype_id",
        "phenotype_name",
        "phenotype_description",
    ),
    "Phenotype_modifier": ("modifier", "modifier_id"),
    "Publications": ("publication_id", "publication_alias", "PMID", "DOI"),
}

_FORBIDDEN_HEADER_PARTS = ("password", "passwd", "secret", "token", "credential")
_SHA256 = re.compile(r"^[a-f0-9]{64}$", re.IGNORECASE)
_OPERATIONAL_IDENTIFIER = re.compile(r"^[a-z0-9][a-z0-9_-]{0,79}$", re.IGNORECASE)


class SourceManifestError(ValueError):
    """A source fails a structural or security precondition."""


@dataclass(frozen=True)
class SheetManifest:
    """Safe structural metadata for one raw source sheet."""

    name: str
    sha256: str
    headers: tuple[str, ...]
    row_count: int


@dataclass(frozen=True)
class SourceManifest:
    """Immutable source set that is safe to persist as operational metadata."""

    source_system: str
    dataset_key: str
    sha256: str
    sheets: Mapping[str, SheetManifest]


@dataclass(frozen=True)
class SourceManifestPayload:
    """Closed structural payload permitted in ``source_snapshots.source_manifest``.

    The payload intentionally contains no source cells. Its textual values are
    restricted to configured operational identities, known sheet/header names,
    and full SHA-256 digests.
    """

    source_system: str
    dataset_key: str
    sha256: str
    sheets: Mapping[str, SheetManifest]

    def __post_init__(self) -> None:
        """Reject any payload shape outside the approved structural schema."""
        if not _OPERATIONAL_IDENTIFIER.fullmatch(self.source_system):
            raise SourceManifestError("invalid source system identifier")
        if not _OPERATIONAL_IDENTIFIER.fullmatch(self.dataset_key):
            raise SourceManifestError("invalid dataset key")
        if not _SHA256.fullmatch(self.sha256):
            raise SourceManifestError("manifest digest must be SHA-256")
        if set(self.sheets) != REQUIRED_SHEETS:
            raise SourceManifestError("manifest payload requires every source sheet")
        for name, sheet in self.sheets.items():
            if name not in REQUIRED_SHEETS or sheet.name != name:
                raise SourceManifestError("invalid manifest sheet identity")
            if not _SHA256.fullmatch(sheet.sha256):
                raise SourceManifestError("sheet digest must be SHA-256")
            if sheet.row_count < 0:
                raise SourceManifestError("sheet row count cannot be negative")
            validate_sheet_headers(
                name, sheet.headers, expected_headers=EXPECTED_HEADERS[name]
            )

    @classmethod
    def from_manifest(cls, manifest: SourceManifest) -> "SourceManifestPayload":
        """Convert a validated manifest into its database-safe representation."""
        return cls(
            source_system=manifest.source_system,
            dataset_key=manifest.dataset_key,
            sha256=manifest.sha256,
            sheets=manifest.sheets,
        )

    def to_storage(self) -> dict[str, object]:
        """Return the exact JSONB shape for immutable snapshot persistence."""
        return {
            "source_system": self.source_system,
            "dataset_key": self.dataset_key,
            "sha256": self.sha256,
            "sheets": {
                name: {
                    "sha256": sheet.sha256,
                    "headers": list(sheet.headers),
                    "row_count": sheet.row_count,
                }
                for name, sheet in sorted(self.sheets.items())
            },
        }


def _normalise_headers(headers: Sequence[str]) -> tuple[str, ...]:
    return tuple(str(header).strip() for header in headers)


def validate_sheet_headers(
    sheet_name: str,
    headers: Sequence[str],
    *,
    expected_headers: Sequence[str] | None = None,
) -> tuple[str, ...]:
    """Validate headers without reading, retaining, or logging source values."""
    normalized = _normalise_headers(headers)
    lower_headers = tuple(header.casefold() for header in normalized)
    forbidden = [
        header
        for header, lowered in zip(normalized, lower_headers)
        if any(part in lowered for part in _FORBIDDEN_HEADER_PARTS)
    ]
    if forbidden:
        raise SourceManifestError(
            f"forbidden credential-like headers in {sheet_name}: {', '.join(forbidden)}"
        )
    if sheet_name.casefold() == "reviewers" and any(
        "email" in header for header in lower_headers
    ):
        raise SourceManifestError(
            "reviewer email headers are forbidden; use an approved pseudonymous mapping"
        )
    if not normalized or any(not header for header in normalized):
        raise SourceManifestError(f"missing header in {sheet_name}")
    duplicates = sorted(
        {header for header in normalized if normalized.count(header) > 1}
    )
    if duplicates:
        raise SourceManifestError(
            f"duplicate headers in {sheet_name}: {', '.join(duplicates)}"
        )
    if expected_headers is not None:
        expected = set(expected_headers)
        actual = set(normalized)
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        if missing:
            raise SourceManifestError(
                f"missing required headers in {sheet_name}: {', '.join(missing)}"
            )
        if unknown:
            raise SourceManifestError(
                f"unknown headers in {sheet_name}: {', '.join(unknown)}"
            )
    return normalized


def _read_csv(name: str, raw: bytes) -> list[list[str]]:
    try:
        decoded = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SourceManifestError(f"{name} is not UTF-8 CSV") from exc
    # newline="" keeps line breaks inside quoted cells exactly as supplied.
    rows = list(csv.reader(StringIO(decoded, newline="")))
    if not rows:
        raise SourceManifestError(f"{name} is empty")
    return rows


def read_sheet_rows(name: str, raw: bytes) -> list[tuple[int, dict[str, str]]]:
    """Return every non-blank data row as verbatim text keyed by its header.

    Cells are never coerced: "NA", "None" and "1.0" are source statements with
    different meanings, and a type-guessing reader loses all three.

    Args:
        name: Sheet name, used only in error messages.
        raw: The immutable sheet bytes the manifest was built from.

    Returns:
        ``(row_number, cells)`` pairs, numbered as a spreadsheet shows them.
    """
    header_row, *data = _read_csv(name, raw)
    headers = _normalise_headers(header_row)
    rows: list[tuple[int, dict[str, str]]] = []
    for row_number, cells in enumerate(data, start=2):
        if not any(cell.strip() for cell in cells):
            continue
        if len(cells) != len(headers):
            raise SourceManifestError(
                f"{name} row {row_number} does not have one cell per header"
            )
        rows.append((row_number, dict(zip(headers, cells, strict=True))))
    return rows


def _read_csv_structure(name: str, raw: bytes) -> tuple[tuple[str, ...], int]:
    rows = _read_csv(name, raw)
    headers = tuple(rows[0])
    row_count = sum(1 for row in rows[1:] if any(cell.strip() for cell in row))
    return headers, row_count


def build_source_manifest(
    *,
    source_system: str,
    dataset_key: str,
    sheets: Mapping[str, bytes],
    header_validation: bool = True,
) -> SourceManifest:
    """Validate and content-address a complete raw source set.

    The caller retains the bytes separately.  This manifest stores only hashes,
    headers, and counts so it is safe for operational tables and logs.
    """
    actual_names = set(sheets)
    missing = sorted(REQUIRED_SHEETS - actual_names)
    unknown = sorted(actual_names - REQUIRED_SHEETS)
    if missing:
        raise SourceManifestError(f"missing required sheets: {', '.join(missing)}")
    if unknown:
        raise SourceManifestError(f"unknown sheets: {', '.join(unknown)}")

    sheet_manifests: dict[str, SheetManifest] = {}
    digest = hashlib.sha256()
    for name in sorted(REQUIRED_SHEETS):
        raw = sheets[name]
        if not isinstance(raw, bytes):
            raise SourceManifestError(f"{name} source must be raw bytes")
        headers, row_count = _read_csv_structure(name, raw)
        normalized = validate_sheet_headers(
            name,
            headers,
            expected_headers=EXPECTED_HEADERS[name] if header_validation else None,
        )
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(raw)
        sheet_manifests[name] = SheetManifest(
            name=name,
            sha256=hashlib.sha256(raw).hexdigest(),
            headers=normalized,
            row_count=row_count,
        )
    return SourceManifest(
        source_system=source_system,
        dataset_key=dataset_key,
        sha256=digest.hexdigest(),
        sheets=sheet_manifests,
    )
