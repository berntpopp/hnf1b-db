"""Tests for POST /api/v2/phenopackets/import-batch (Issue #554)."""

import asyncio
import json

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

import app.database as app_database
from app.models.user import User
from app.phenopackets.models import Phenopacket
from app.phenopackets.services import batch_import_service
from app.phenopackets.services.phenopacket_service import DomainValidator
from tests.test_curation_observation_api import _curation_document


def _valid_phenopacket(phenopacket_id: str, subject_id: str) -> dict:
    """Return a minimal valid phenopacket payload."""
    return {
        "id": phenopacket_id,
        "subject": {"id": subject_id, "sex": "MALE"},
        "phenotypicFeatures": [{"type": {"id": "HP:0000107", "label": "Renal cyst"}}],
        "metaData": {
            "created": "2026-04-11T00:00:00Z",
            "createdBy": "batch-import-test",
            "phenopacketSchemaVersion": "2.0",
            "resources": [
                {
                    "id": "hp",
                    "name": "Human Phenotype Ontology",
                    "namespacePrefix": "HP",
                    "url": "http://purl.obolibrary.org/obo/hp.owl",
                    "version": "2024-01-01",
                    "iriPrefix": "http://purl.obolibrary.org/obo/HP_",
                }
            ],
        },
    }


@pytest.mark.asyncio
async def test_import_batch_requires_curator_role(async_client, viewer_headers):
    """Anonymous or viewer callers must be rejected."""
    payload = {"phenopackets": [_valid_phenopacket("BATCH-001", "SUB-001")]}

    # Anonymous -> 401
    resp_anon = await async_client.post(
        "/api/v2/phenopackets/import-batch",
        json=payload,
    )
    assert resp_anon.status_code == 401

    # Viewer -> 403
    resp_viewer = await async_client.post(
        "/api/v2/phenopackets/import-batch",
        json=payload,
        headers=viewer_headers,
    )
    assert resp_viewer.status_code == 403


@pytest.mark.asyncio
async def test_import_batch_dry_run_writes_nothing(
    async_client, curator_headers, db_session
):
    """dry_run=True (default) validates rows and writes 0 records to database."""
    p1 = _valid_phenopacket("BATCH-DRY-1", "SUB-DRY-1")
    p2 = _valid_phenopacket("BATCH-DRY-2", "SUB-DRY-2")
    payload = {"phenopackets": [p1, p2]}

    resp = await async_client.post(
        "/api/v2/phenopackets/import-batch?dry_run=true",
        json=payload,
        headers=curator_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["dry_run"] is True
    assert body["total_rows"] == 2
    assert body["valid_rows"] == 2
    assert body["invalid_rows"] == 0
    assert body["committed_rows"] == 0
    assert len(body["results"]) == 2
    assert body["results"][0]["valid"] is True
    assert body["results"][1]["valid"] is True

    # Verify database has not been touched
    count = await db_session.scalar(
        select(func.count())
        .select_from(Phenopacket)
        .where(Phenopacket.phenopacket_id.in_(["BATCH-DRY-1", "BATCH-DRY-2"]))
    )
    assert count == 0


@pytest.mark.asyncio
async def test_import_batch_validation_reporting(async_client, curator_headers):
    """Invalid rows report schema and structural errors in results array."""
    valid_p = _valid_phenopacket("BATCH-REP-1", "SUB-REP-1")
    invalid_p = {
        "id": "BATCH-REP-2",
        # missing subject and metaData
        "phenotypicFeatures": [],
    }
    payload = {"phenopackets": [valid_p, invalid_p]}

    resp = await async_client.post(
        "/api/v2/phenopackets/import-batch",
        json=payload,
        headers=curator_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_rows"] == 2
    assert body["valid_rows"] == 1
    assert body["invalid_rows"] == 1

    r0 = body["results"][0]
    assert r0["phenopacket_id"] == "BATCH-REP-1"
    assert r0["valid"] is True
    assert r0["errors"] == []

    r1 = body["results"][1]
    assert r1["phenopacket_id"] == "BATCH-REP-2"
    assert r1["valid"] is False
    assert len(r1["errors"]) > 0


@pytest.mark.asyncio
async def test_import_batch_commit_and_duplicate_detection(
    async_client, curator_headers, db_session
):
    """dry_run=False commits valid rows and marks existing rows on subsequent run."""
    p1 = _valid_phenopacket("BATCH-LIVE-1", "SUB-LIVE-1")
    payload = {"phenopackets": [p1]}

    # 1. Commit live
    resp1 = await async_client.post(
        "/api/v2/phenopackets/import-batch?dry_run=false",
        json=payload,
        headers=curator_headers,
    )
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["dry_run"] is False
    assert body1["committed_rows"] == 1
    assert body1["valid_rows"] == 1

    # Verify record in DB
    record = (
        await db_session.execute(
            select(Phenopacket).where(Phenopacket.phenopacket_id == "BATCH-LIVE-1")
        )
    ).scalar_one_or_none()
    assert record is not None
    assert record.phenopacket_id == "BATCH-LIVE-1"

    # 2. Subsequent import attempts to re-import the same ID
    resp2 = await async_client.post(
        "/api/v2/phenopackets/import-batch?dry_run=true",
        json=payload,
        headers=curator_headers,
    )
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert body2["valid_rows"] == 0
    assert body2["invalid_rows"] == 1
    assert body2["results"][0]["already_exists"] is True
    assert body2["results"][0]["valid"] is False


async def _stored_ids() -> set[str]:
    """Read committed ids, soft-deleted ones included, on a separate connection."""
    async with app_database.async_session_maker() as session:
        rows = await session.scalars(text("SELECT phenopacket_id FROM phenopackets"))
        return set(rows)


async def _import(async_client, headers, documents: list, *, dry_run: bool) -> dict:
    response = await async_client.post(
        f"/api/v2/phenopackets/import-batch?dry_run={str(dry_run).lower()}",
        json={"phenopackets": documents},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_import_batch_reports_soft_deleted_ids_and_commits_the_rest(
    async_client, curator_headers
):
    """A deleted record keeps its id: both modes say so and lose no other row."""
    old = _valid_phenopacket("BATCH-OLD", "SUB-OLD")
    created = await async_client.post(
        "/api/v2/phenopackets/", json={"phenopacket": old}, headers=curator_headers
    )
    assert created.status_code == 200, created.text
    deleted = await async_client.request(
        "DELETE",
        "/api/v2/phenopackets/BATCH-OLD",
        json={"change_reason": "test", "revision": 1},
        headers=curator_headers,
    )
    assert deleted.status_code == 200, deleted.text
    documents = [
        _valid_phenopacket("BATCH-1", "SUB-1"),
        _valid_phenopacket("BATCH-2", "SUB-2"),
        old,
        _valid_phenopacket("BATCH-3", "SUB-3"),
    ]

    dry = await _import(async_client, curator_headers, documents, dry_run=True)
    assert await _stored_ids() == {"BATCH-OLD"}
    live = await _import(async_client, curator_headers, documents, dry_run=False)

    assert live["results"] == dry["results"]
    assert [row["valid"] for row in live["results"]] == [True, True, False, True]
    assert live["results"][2]["already_exists"] is True
    assert "administrator can restore" in live["results"][2]["errors"][0]
    assert live["committed_rows"] == live["valid_rows"] == 3
    assert await _stored_ids() == {"BATCH-OLD", "BATCH-1", "BATCH-2", "BATCH-3"}


@pytest.mark.asyncio
async def test_import_batch_unique_violation_mid_batch_undoes_only_that_row(
    async_client, curator_headers, monkeypatch
):
    """An id taken after the pre-check fails its own row, before and after it."""
    taken = _valid_phenopacket("BATCH-TAKEN", "SUB-T")
    await _import(async_client, curator_headers, [taken], dry_run=False)

    async def nothing_exists(db, phenopackets):
        return {}

    monkeypatch.setattr(batch_import_service, "_existing_record_ids", nothing_exists)
    documents = [
        _valid_phenopacket("BATCH-1", "SUB-1"),
        taken,
        _valid_phenopacket("BATCH-3", "SUB-3"),
    ]
    live = await _import(async_client, curator_headers, documents, dry_run=False)

    assert [row["valid"] for row in live["results"]] == [True, False, True]
    assert live["committed_rows"] == 2
    row = live["results"][1]
    assert row["already_exists"] is True
    assert "already exists" in row["errors"][0]
    assert "INSERT" not in row["errors"][0]
    assert await _stored_ids() == {"BATCH-1", "BATCH-TAKEN", "BATCH-3"}


@pytest.mark.asyncio
async def test_import_batch_survives_a_concurrent_create(curator_user):
    """Two imports of one id commit it once, and each reports what it stored."""
    shared = _valid_phenopacket("BATCH-RACE", "SUB-RACE")

    async def run(own_id: str):
        async with app_database.async_session_maker() as session:
            actor = await session.get(User, curator_user.id)
            documents = [_valid_phenopacket(own_id, "SUB"), shared]
            return await batch_import_service.run_batch_import(
                session, documents, dry_run=False, actor=actor
            )

    outcomes = await asyncio.gather(run("BATCH-A"), run("BATCH-B"))

    assert [outcome.results[0].valid for outcome in outcomes] == [True, True]
    assert sorted(outcome.results[1].valid for outcome in outcomes) == [False, True]
    assert sum(outcome.committed_rows for outcome in outcomes) == 3
    assert await _stored_ids() == {"BATCH-A", "BATCH-B", "BATCH-RACE"}


@pytest.mark.asyncio
async def test_import_batch_commit_failure_reports_no_committed_rows(
    curator_user, monkeypatch
):
    """If the final commit fails, no row may be reported as saved."""
    async with app_database.async_session_maker() as session:
        actor = await session.get(User, curator_user.id)

        async def broken_commit():
            raise SQLAlchemyError("INSERT INTO secret")

        monkeypatch.setattr(session, "commit", broken_commit)
        outcome = await batch_import_service.run_batch_import(
            session,
            [_valid_phenopacket("BATCH-LOST", "SUB")],
            dry_run=False,
            actor=actor,
        )

    assert outcome.committed_rows == outcome.valid_rows == 0
    assert "secret" not in outcome.results[0].errors[0]
    assert await _stored_ids() == set()


@pytest.mark.asyncio
async def test_import_batch_dry_run_and_live_agree_on_every_row(
    async_client, curator_headers
):
    """Both modes give the same verdict for documents of every kind."""
    ledger = _curation_document()
    unstorable = _valid_phenopacket("BATCH-NUL", "a\x00b")
    surrogate = _valid_phenopacket("BATCH-\ud800", "SUB")
    malformed = {"id": "BATCH-BAD", "subject": ["not", "an", "object"]}
    documents = [
        ledger,
        unstorable,
        surrogate,
        malformed,
        _valid_phenopacket("L" * 101, "SUB"),
        _valid_phenopacket("BATCH-OK", "SUB"),
        _valid_phenopacket("BATCH-OK", "SUB"),
    ]
    body = json.dumps({"phenopackets": documents})
    results = []
    for mode in ("true", "false"):
        response = await async_client.post(
            f"/api/v2/phenopackets/import-batch?dry_run={mode}",
            content=body,
            headers={**curator_headers, "Content-Type": "application/json"},
        )
        assert response.status_code == 200, response.text
        results.append(response.json())

    dry, live = results
    assert dry["results"] == live["results"]
    assert [row["valid"] for row in live["results"]] == [
        *(True, False, False, False, False, True, False)
    ]
    assert live["committed_rows"] == 2
    assert await _stored_ids() == {ledger["id"], "BATCH-OK"}


@pytest.mark.asyncio
async def test_import_batch_schedules_one_search_refresh(
    async_client, curator_headers, monkeypatch
):
    """A live import refreshes the search views once, a dry run never."""
    calls = []

    async def record_call(*args, **kwargs):
        calls.append(1)

    monkeypatch.setattr("app.search.mv_refresh.schedule_refresh_if_stale", record_call)
    documents = [_valid_phenopacket(f"BATCH-R{i}", "SUB") for i in range(3)]
    await _import(async_client, curator_headers, documents, dry_run=True)
    assert calls == []
    await _import(async_client, curator_headers, documents, dry_run=False)
    assert calls == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("dry_run", [True, False])
async def test_ids_differing_only_by_spaces_do_not_become_two_records(
    async_client, curator_headers, dry_run
):
    """A pasted "P1 " would count the person behind "P1" twice."""
    await _import(
        async_client,
        curator_headers,
        [_valid_phenopacket("SPACE-1", "S-1")],
        dry_run=False,
    )
    documents = [
        _valid_phenopacket("SPACE-1 ", "S-1"),
        _valid_phenopacket("SPACE-2", "S-2"),
        _valid_phenopacket("SPACE-2\t", "S-2"),
    ]

    body = await _import(async_client, curator_headers, documents, dry_run=dry_run)

    assert [row["valid"] for row in body["results"]] == [False, True, False]
    assert not {"SPACE-1 ", "SPACE-2\t"} & await _stored_ids()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["text", [1], {"a": "b"}])
async def test_malformed_document_is_a_client_error(
    async_client, curator_headers, value
):
    """A string where a list belongs used to surface as a 500."""
    document = _valid_phenopacket("MALFORMED-1", "S-1") | {"interpretations": value}
    response = await async_client.post(
        "/api/v2/phenopackets/",
        json={"phenopacket": document},
        headers=curator_headers,
    )
    assert response.status_code == 400, response.text
    assert "interpretations" in response.text


@pytest.mark.asyncio
async def test_fault_in_the_reference_checks_is_not_blamed_on_the_client(
    async_client, curator_headers, monkeypatch
):
    """Broken reference data must surface as a server error."""

    async def broken(self, document):
        raise KeyError("snapshot")

    monkeypatch.setattr(DomainValidator, "validate", broken)
    # The test client re-raises what the server turns into a 500.
    with pytest.raises(KeyError):
        await async_client.post(
            "/api/v2/phenopackets/",
            json={"phenopacket": _valid_phenopacket("FAULT-1", "S-1")},
            headers=curator_headers,
        )
