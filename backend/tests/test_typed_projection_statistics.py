"""Statistics read documents written by the typed curation projection.

The fixture is verbatim ``project_individual`` output for importer descriptors: no
``coordinates`` extension, and ``acmgPathogenicityClassification`` always present,
``NOT_PROVIDED`` when no class was stated.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from app.phenopackets.routers.aggregations.sql_fragments import (
    pathogenicity_sql,
    variant_class_sql,
    variant_facts_sql,
)
from tests.analytics_seed import publish, record

INTERPRETATIONS: dict[str, Any] = json.loads(
    (
        Path(__file__).parent / "fixtures/typed_projection_interpretations.json"
    ).read_text()
)
URL = "/api/v2/phenopackets/aggregate"


def _genomic(name: str) -> dict[str, Any]:
    (interpretation,) = copy.deepcopy(INTERPRETATIONS[name])
    (genomic,) = interpretation["diagnosis"]["genomicInterpretations"]
    return genomic


def _only_ga4gh(genomic: dict[str, Any]) -> dict[str, Any]:
    """Leave the ``ga4gh`` expression as the only carrier of the breakpoints."""
    descriptor = genomic["variantInterpretation"]["variationDescriptor"]
    descriptor["id"] = "ga4gh:VA.structural"
    descriptor["label"] = "17q12 deletion"
    descriptor["expressions"] = [
        item for item in descriptor["expressions"] if item["syntax"] == "ga4gh"
    ]
    return genomic


async def _facts(db_session, genomic: dict[str, Any]):
    result = await db_session.execute(
        text(f"""
            SELECT vf.length_bp, vf.sv_type, {variant_class_sql("vf")} AS class
            FROM (SELECT CAST(:gi AS jsonb)
                    ->'variantInterpretation'->'variationDescriptor' AS vd) d
            CROSS JOIN {variant_facts_sql("d.vd")} vf
        """),
        {"gi": json.dumps(genomic)},
    )
    return tuple(result.one())


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("large_deletion", (1_373_612, "DEL", "CNV")),
        ("large_duplication", (1_373_612, "DUP", "CNV")),
        ("intragenic_deletion", (2_001, "DEL", "Truncating")),
        ("missense", (None, None, "Non-truncating")),
        ("frameshift_without_coordinates", (None, None, "Truncating")),
    ],
)
async def test_projected_variants_are_classified(db_session, name, expected):
    """Projected documents land in the same classes as imported ones."""
    assert await _facts(db_session, _genomic(name)) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("large_deletion", (1_373_612, "DEL", "CNV")),
        ("large_duplication", (1_373_612, "DUP", "CNV")),
        ("intragenic_deletion", (2_001, "DEL", "Truncating")),
    ],
)
async def test_size_is_read_from_the_ga4gh_expression(db_session, name, expected):
    """The breakpoints count even when neither the id nor a VCF repeats them."""
    assert await _facts(db_session, _only_ga4gh(_genomic(name))) == expected


@pytest.mark.parametrize(
    ("acmg", "status", "expected"),
    [
        ("NOT_PROVIDED", "CAUSATIVE", None),
        ("NOT_PROVIDED", "UNKNOWN_STATUS", None),
        ("", "CONTRIBUTORY", None),
        (None, "CAUSATIVE", None),
        ("LIKELY_PATHOGENIC", "CAUSATIVE", "LIKELY_PATHOGENIC"),
        ("BENIGN", "PATHOGENIC", "BENIGN"),
        ("NOT_PROVIDED", "PATHOGENIC", "PATHOGENIC"),
        ("", "PATHOGENIC", "PATHOGENIC"),
        (None, "UNCERTAIN_SIGNIFICANCE", "UNCERTAIN_SIGNIFICANCE"),
    ],
)
async def test_only_acmg_classes_are_classifications(
    db_session, acmg, status, expected
):
    """A GA4GH contribution or a "not provided" marker is not an ACMG class."""
    genomic: dict[str, Any] = {
        "interpretationStatus": status,
        "variantInterpretation": {"acmgPathogenicityClassification": acmg},
    }
    value = await db_session.scalar(
        text(
            f"SELECT {pathogenicity_sql('gi')} FROM (SELECT CAST(:gi AS jsonb)) x(gi)"
        ),
        {"gi": json.dumps(genomic)},
    )
    assert value == expected


async def test_an_unstated_class_does_not_hide_or_contradict_a_stated_one(
    db_session, admin_user, async_client
):
    """NOT_PROVIDED neither wins, nor conflicts, nor shows as CAUSATIVE."""
    unstated = _genomic("large_deletion")
    unstated["interpretationStatus"] = "CAUSATIVE"
    stated = _genomic("large_deletion")
    stated["variantInterpretation"]["acmgPathogenicityClassification"] = (
        "LIKELY_PATHOGENIC"
    )
    other = _genomic("missense")
    other["interpretationStatus"] = "CAUSATIVE"
    await publish(
        db_session, admin_user, [record(unstated), record(stated), record(other)]
    )

    listing = (await async_client.get(f"{URL}/all-variants")).json()["data"]
    shown = {
        row["structural_type"]: (row["pathogenicity"], row["classification_conflict"])
        for row in listing
    }
    assert shown == {"deletion": ("LIKELY_PATHOGENIC", False), "SNV": (None, False)}

    chart = (
        await async_client.get(
            f"{URL}/variant-pathogenicity", params={"count_mode": "unique"}
        )
    ).json()
    assert {row["label"]: row["count"] for row in chart} == {
        "LIKELY_PATHOGENIC": 1,
        "NOT_PROVIDED": 1,
    }

    types = (await async_client.get(f"{URL}/variant-types")).json()
    assert {row["label"]: row["count"] for row in types} == {
        "Copy Number Loss": 2,
        "SNV": 1,
    }
