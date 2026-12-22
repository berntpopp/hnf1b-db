"""GET /aggregate/ckd-summary counts people, not stage annotations."""

from __future__ import annotations

import pytest

from tests.analytics_seed import (
    CKD_3,
    CKD_5,
    CKD_ANY,
    RENAL_CYSTS,
    feature,
    publish,
    record,
)

PATH = "/api/v2/phenopackets/aggregate/ckd-summary"
STAGE_4 = "HP:0012626"


@pytest.mark.asyncio
async def test_empty_database(async_client):
    """No records, no division, no error."""
    response = await async_client.get(PATH)
    assert response.status_code == 200
    assert response.json() == {
        "present": 0,
        "absent": 0,
        "not_reported": 0,
        "total": 0,
    }


@pytest.mark.asyncio
async def test_each_person_is_in_one_category(async_client, db_session, admin_user):
    """The chart showed 20 present and 40%; the cohort has 43 and 59%."""
    cohort = (
        [record(features=[feature(CKD_3)]) for _ in range(10)]
        + [record(features=[feature(STAGE_4)]) for _ in range(5)]
        + [record(features=[feature(CKD_5)]) for _ in range(20)]
        + [record(features=[feature(CKD_ANY)]) for _ in range(8)]
        + [record(features=[feature(CKD_ANY, excluded=True)]) for _ in range(30)]
        + [record(features=[feature(RENAL_CYSTS)]) for _ in range(27)]
    )
    await publish(db_session, admin_user, cohort)
    await publish(
        db_session, admin_user, [record(features=[feature(CKD_5)])], prefix="e2e-ckd"
    )
    body = (await async_client.get(PATH)).json()
    assert body == {"present": 43, "absent": 30, "not_reported": 27, "total": 100}
    assert round(body["present"] / (body["present"] + body["absent"]), 2) == 0.59


@pytest.mark.asyncio
async def test_several_stages_and_mixed_polarity(async_client, db_session, admin_user):
    """Two stages are one person; a stage ruled out does not cancel another."""
    await publish(
        db_session,
        admin_user,
        [
            record(features=[feature(CKD_3), feature(CKD_5)]),
            record(features=[feature(CKD_3), feature(CKD_5, excluded=True)]),
            record(
                features=[feature(CKD_3, excluded=True), feature(CKD_5, excluded=True)]
            ),
        ],
    )
    body = (await async_client.get(PATH)).json()
    assert body == {"present": 2, "absent": 1, "not_reported": 0, "total": 3}
