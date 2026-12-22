"""Optimistic locking enforcement of the edit route [BUG-04]."""

from __future__ import annotations

import pytest

URL = "/api/v2/phenopackets"
RECORD_ID = "LOCK-1"


def _minimal_packet() -> dict:
    return {
        "id": RECORD_ID,
        "subject": {"id": f"sub-{RECORD_ID}", "sex": "FEMALE"},
        "metaData": {
            "created": "2026-08-09T00:00:00Z",
            "createdBy": "test",
            "resources": [{"id": "hp", "name": "HPO", "namespacePrefix": "HP"}],
        },
    }


@pytest.fixture
async def edit(async_client, curator_headers):
    """Create a record and return a function that sends one edit of it."""
    created = await async_client.post(
        f"{URL}/", json={"phenopacket": _minimal_packet()}, headers=curator_headers
    )
    assert created.status_code == 200, created.text
    assert created.json()["revision"] == 1

    async def _edit(record_id: str = RECORD_ID, headers=None, **body):
        return await async_client.put(
            f"{URL}/{record_id}",
            json={"phenopacket": _minimal_packet(), "change_reason": "edit", **body},
            headers={**curator_headers, **(headers or {})},
        )

    return _edit


async def test_update_requires_revision(edit):
    """An edit without a revision is refused instead of overwriting blindly."""
    response = await edit()
    assert response.status_code == 428
    assert response.json()["detail"]["code"] == "precondition_required"


async def test_update_rejects_a_stale_revision(edit):
    """An edit based on another revision is a conflict and changes nothing."""
    response = await edit(revision=6)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "revision_mismatch"
    assert (await edit(revision=1)).status_code == 200


@pytest.mark.parametrize(
    "precondition", [{"revision": 1}, {"headers": {"If-Match": '"1"'}}]
)
async def test_update_succeeds_with_matching_revision(edit, precondition):
    """Body field and ETag header both satisfy the precondition."""
    response = await edit(**precondition)
    assert response.status_code == 200, response.text
    assert response.json()["revision"] == 2


async def test_update_reports_a_missing_record(edit):
    """An unknown id is 404 whatever revision is sent."""
    assert (await edit("LOCK-NONE", revision=1)).status_code == 404


async def test_update_reports_validation_errors(edit):
    """An invalid document is 400 with the reasons."""
    response = await edit(revision=1, phenopacket={"id": RECORD_ID})
    assert response.status_code == 400
    assert response.json()["detail"]["validation_errors"]
