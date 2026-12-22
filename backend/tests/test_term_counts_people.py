"""by-feature, by-disease and kidney-stages count people, one status per term."""

from __future__ import annotations

import pytest_asyncio
from sqlalchemy import text

from app.core.mv_cache import mv_cache
from tests.analytics_seed import (
    CKD_3,
    CKD_5,
    RENAL_CYSTS,
    cnv,
    feature,
    publish,
    record,
)

URL = "/api/v2/phenopackets/aggregate"
MODY5, RCAD = "MONDO:0010953", "MONDO:0007669"


def _disease(term: str, label: str, *, excluded: bool = False) -> dict:
    return {"term": {"id": term, "label": label}, "excluded": excluded}


@pytest_asyncio.fixture(params=["live", "view"])
async def cohort(request, db_session, admin_user, monkeypatch):
    """Five people and an e2e record, read live or from the materialized views."""
    people = [
        # the same stage at two visits, and a term both present and excluded
        record(
            features=[
                feature(CKD_3),
                feature(CKD_3, onset="P20Y"),
                feature(RENAL_CYSTS),
                feature(RENAL_CYSTS, excluded=True),
            ]
        ),
        # two stages: counts once in each
        record(features=[feature(CKD_3), feature(CKD_5)]),
        record(features=[feature(RENAL_CYSTS, excluded=True)] * 2),
        record(features=[feature(CKD_5)]),
        record(),
    ]
    people[0]["diseases"] = [_disease(MODY5, "MODY 5"), _disease(MODY5, "RCAD/MODY5")]
    people[1]["diseases"] = [_disease(RCAD, "RCAD")]
    people[2]["diseases"] = [_disease(RCAD, "RCAD", excluded=True)]
    await publish(db_session, admin_user, people)
    await publish(
        db_session, admin_user, [record(features=[feature(CKD_3)])], prefix="e2e-x"
    )
    if request.param == "view":
        await db_session.execute(text("SELECT refresh_all_aggregation_views()"))
        await db_session.commit()
        available = {"mv_feature_aggregation", "mv_disease_aggregation"}
    else:
        available = set()
    monkeypatch.setattr(mv_cache, "_available_views", available)


async def test_by_feature_gives_each_person_one_status(cohort, async_client):
    """Present wins, counts add up to the cohort, and ties sort by term id."""
    rows = (await async_client.get(f"{URL}/by-feature")).json()
    counts = [
        (
            row["hpo_id"],
            row["details"]["present_count"],
            row["details"]["absent_count"],
            row["details"]["not_reported_count"],
        )
        for row in rows
    ]
    assert counts == [
        (CKD_5, 2, 0, 3),
        (CKD_3, 2, 0, 3),
        (RENAL_CYSTS, 1, 1, 3),
    ]
    assert [row["count"] for row in rows] == [2, 2, 1]


async def test_kidney_stages_agree_with_by_feature(cohort, async_client):
    """Repeated visits do not inflate a stage."""
    rows = (await async_client.get(f"{URL}/kidney-stages")).json()
    assert {row["hpo_id"]: row["count"] for row in rows} == {CKD_3: 2, CKD_5: 2}


async def test_by_disease_counts_people_with_the_disease(cohort, async_client):
    """Label spellings share one row and excluded diseases do not count."""
    rows = (await async_client.get(f"{URL}/by-disease")).json()
    assert [(row["details"]["disease_id"], row["count"]) for row in rows] == [
        (RCAD, 1),
        (MODY5, 1),
    ]


async def test_record_lookups_leave_out_synthetic_records(
    db_session, admin_user, async_client
):
    """by-variant and by-publication return the same people as the listings."""
    content = record(cnv())
    content["metaData"] = {"externalReferences": [{"id": "PMID:12345678"}]}
    await publish(db_session, admin_user, [content], prefix="real")
    await publish(db_session, admin_user, [content], prefix="e2e-x")
    variant_id = content["interpretations"][0]["diagnosis"]["genomicInterpretations"][
        0
    ]["variantInterpretation"]["variationDescriptor"]["id"]

    carriers = await async_client.get(f"/api/v2/phenopackets/by-variant/{variant_id}")
    assert [row["phenopacket_id"] for row in carriers.json()] == ["real-0"]

    cited = (
        await async_client.get("/api/v2/phenopackets/by-publication/12345678")
    ).json()
    assert [row["phenopacket_id"] for row in cited["data"]] == ["real-0"]
    assert cited["total"] == 1
