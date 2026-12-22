"""Full HTTP lifecycle of a record: edits, review, discard, delete, restore."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from app.phenopackets.models import Phenopacket, PhenopacketRevision
from app.phenopackets.repositories import resolve_curator_content
from app.phenopackets.services.state_service import PhenopacketStateService
from migration.typed_import_service import TypedObservationImportService
from tests.migration.test_typed_import_transaction import _input
from tests.test_curation_observation_api import _curation_document

BASE = "/api/v2/phenopackets"


def _document(
    record_id: str, *, sex: str = "MALE", subject_id: str = "S-1", **fields: Any
) -> dict[str, Any]:
    """Return a minimal document that passes every write check."""
    return {
        "id": record_id,
        "subject": {"id": subject_id, "sex": sex},
        "phenotypicFeatures": [{"type": {"id": "HP:0000107", "label": "Renal cyst"}}],
        "metaData": {
            "created": "2026-04-11T00:00:00Z",
            "createdBy": "test",
            "phenopacketSchemaVersion": "2.0",
            "resources": [{"id": "hp", "name": "HPO", "namespacePrefix": "HP"}],
        },
        **fields,
    }


class Record:
    """Drive one record over HTTP while tracking its current revision."""

    def __init__(self, client, record_id: str, curator: dict, admin: dict) -> None:
        """Remember the client, the record id, and both authors."""
        self.client = client
        self.id = record_id
        self.curator = curator
        self.admin = admin
        self.revision = 1

    @property
    def url(self) -> str:
        """Return the record URL."""
        return f"{BASE}/{self.id}"

    async def create(self, document: dict) -> None:
        """Create the record as the curator."""
        response = await self.client.post(
            f"{BASE}/", json={"phenopacket": document}, headers=self.curator
        )
        assert response.status_code == 200, response.text
        self.revision = response.json()["revision"]

    async def put(self, document: dict, headers: dict | None = None) -> None:
        """Save a new document, by default as the curator."""
        response = await self.client.put(
            self.url,
            json={
                "phenopacket": document,
                "revision": self.revision,
                "change_reason": "correction",
            },
            headers=headers or self.curator,
        )
        assert response.status_code == 200, response.text
        self.revision = response.json()["revision"]

    async def transition(self, to_state: str, headers: dict, **fields: Any):
        """Request a transition and return the raw response."""
        response = await self.client.post(
            f"{self.url}/transitions",
            json={
                "to_state": to_state,
                "reason": "test",
                "revision": self.revision,
                **fields,
            },
            headers=headers,
        )
        if response.status_code == 200:
            self.revision = response.json()["phenopacket"]["revision"]
        return response

    async def submit(self) -> dict:
        """Submit for review and return the candidate revision."""
        response = await self.transition("in_review", self.curator)
        assert response.status_code == 200, response.text
        return response.json()["revision"]

    async def approve(self, candidate: dict):
        """Approve a candidate as the administrator."""
        return await self.transition(
            "approved",
            self.admin,
            candidate_revision_id=candidate["id"],
            candidate_content_sha256=candidate["content_sha256"],
            attestation={"independent_review": True, "no_unmanaged_conflict": True},
        )

    async def publish(self) -> dict:
        """Take the open draft through review and return the new head."""
        candidate = await self.submit()
        approved = await self.approve(candidate)
        assert approved.status_code == 200, approved.text
        revision = approved.json()["revision"]
        response = await self.transition(
            "published",
            self.admin,
            approved_revision_id=revision["id"],
            approved_content_sha256=revision["content_sha256"],
        )
        assert response.status_code == 200, response.text
        return response.json()["revision"]

    async def discard(self, headers: dict | None = None, **fields: Any):
        """Request a discard, by default as the curator."""
        response = await self.client.post(
            f"{self.url}/discard-draft",
            json={"reason": "obsolete", "revision": self.revision, **fields},
            headers=headers or self.curator,
        )
        if response.status_code == 200:
            self.revision = response.json()["phenopacket"]["revision"]
        return response

    async def raise_issue(self, candidate: dict) -> dict:
        """Open a blocking review issue as the administrator."""
        response = await self.client.post(
            "/api/v2/comments",
            json={
                "record_type": "phenopacket",
                "record_id": candidate["record_id"],
                "body_markdown": "Please check the sex.",
                "mention_user_ids": [],
                "record_revision": self.revision,
                "review_revision_id": candidate["id"],
            },
            headers=self.admin,
        )
        assert response.status_code == 201, response.text
        return response.json()

    async def public(self) -> dict:
        """Return the record as an anonymous reader sees it."""
        response = await self.client.get(self.url)
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
def record(async_client, curator_headers, admin_headers) -> Record:
    """Return a driver for a record that does not exist yet."""
    return Record(async_client, "LIFECYCLE-1", curator_headers, admin_headers)


async def _columns(db_session) -> tuple[str, str]:
    row = (
        await db_session.execute(
            text("SELECT subject_id, subject_sex FROM phenopackets")
        )
    ).one()
    return tuple(row)


# --------------------------------------------------------------- subject columns


@pytest.mark.asyncio
async def test_subject_columns_follow_edits_and_publication(record, db_session):
    """The columns mirror the stored document, and public search reads them."""
    await record.create(_document(record.id, sex="MALE", subject_id="S-1"))
    await record.put(_document(record.id, sex="FEMALE", subject_id="S-2"))
    assert await _columns(db_session) == ("S-2", "FEMALE")

    await record.publish()
    await record.put(_document(record.id, sex="OTHER_SEX", subject_id="S-3"))
    # The draft of a published record must not reach columns the public searches.
    assert await _columns(db_session) == ("S-2", "FEMALE")

    await record.publish()
    assert await _columns(db_session) == ("S-3", "OTHER_SEX")


@pytest.mark.asyncio
async def test_curator_search_finds_the_corrected_sex(record):
    """A corrected record no longer answers to its old sex."""
    await record.create(_document(record.id, sex="MALE"))
    await record.put(_document(record.id, sex="FEMALE"))

    found = {}
    for sex in ("MALE", "FEMALE"):
        response = await record.client.get(
            f"{BASE}/search?sex={sex}", headers=record.curator
        )
        found[sex] = [item["id"] for item in response.json()["data"]]
    assert found == {"MALE": [], "FEMALE": [record.id]}


@pytest.mark.asyncio
async def test_curation_edit_updates_the_subject_columns(
    async_client, db_session, admin_headers
):
    """The report endpoint reaches the columns through the same assignment."""
    created = await async_client.post(
        f"{BASE}/", json={"phenopacket": _curation_document()}, headers=admin_headers
    )
    assert created.status_code == 200, created.text
    record_id = created.json()["phenopacket_id"]
    observation = created.json()["phenopacket"]["hnf1bCuration"]["observationsById"][
        "report-1"
    ]
    before = await _columns(db_session)
    await db_session.execute(
        text("UPDATE phenopackets SET subject_id = 'stale', subject_sex = 'MALE'")
    )
    await db_session.commit()

    observation["notes"] = {"comment": None}
    response = await async_client.patch(
        f"{BASE}/{record_id}/reports/report-1",
        json={"observation": observation, "changeReason": "test", "revision": 1},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    assert await _columns(db_session) == before


def _migration(name: str):
    path = next(Path(__file__).parent.parent.glob(f"alembic/versions/{name}_*.py"))
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_subject_backfill_repairs_stale_rows_once(
    record, db_session, monkeypatch
):
    """The migration fixes stale and deleted rows and leaves timestamps alone."""
    await record.create(_document(record.id, sex="FEMALE", subject_id="S-9"))
    await db_session.execute(
        text(
            "UPDATE phenopackets SET subject_id = 'old', subject_sex = 'MALE',"
            " deleted_at = now()"
        )
    )
    before = await db_session.scalar(text("SELECT updated_at FROM phenopackets"))

    statements: list[str] = []
    migration = _migration("a1c0f3000001")
    monkeypatch.setattr(migration.op, "execute", statements.append)
    migration.upgrade()
    first = await db_session.execute(text(statements[0]))
    assert await _columns(db_session) == ("S-9", "FEMALE")
    second = await db_session.execute(text(statements[0]))

    assert (first.rowcount, second.rowcount) == (1, 0)
    assert (
        await db_session.scalar(text("SELECT updated_at FROM phenopackets")) == before
    )


# ----------------------------------------------------------------- write checks


@pytest.mark.asyncio
async def test_put_refuses_the_id_of_another_record(record):
    """Storing a foreign id would make list entries link to the wrong record."""
    await record.create(_document(record.id))
    response = await record.client.put(
        record.url,
        json={
            "phenopacket": _document("ANOTHER-1"),
            "revision": 1,
            "change_reason": "typo",
        },
        headers=record.curator,
    )
    assert response.status_code == 400, response.text
    assert record.id in response.json()["detail"]["validation_errors"][0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("document", "path"),
    [
        (_document("L" * 101), "id"),
        (_document("X-1", subject_id="S" * 101), "subject.id"),
        (_document("X-1", subject_id="a\x00b"), "subject.id"),
        (_document("X-1", subject_id="a\ud800"), "subject.id"),
        (_document("X-1", extra={"n": [float("nan")]}), "extra.n.0"),
    ],
)
async def test_create_refuses_values_the_database_cannot_store(
    async_client, curator_headers, document, path
):
    """These reached PostgreSQL and came back as a 500 that quoted the SQL."""
    response = await async_client.post(
        f"{BASE}/",
        content=json.dumps({"phenopacket": document}),
        headers={**curator_headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 400, response.text
    [error] = response.json()["detail"]["validation_errors"]
    assert error.startswith(f"{path}: ")


@pytest.mark.asyncio
async def test_create_accepts_a_source_ledger(async_client, curator_headers):
    """The server stamp ``curatedAt`` does not exist in the closed v2 profile."""
    response = await async_client.post(
        f"{BASE}/", json={"phenopacket": _curation_document()}, headers=curator_headers
    )
    assert response.status_code == 200, response.text
    assert "curatedAt" not in response.json()["phenopacket"]["hnf1bCuration"]


@pytest.mark.asyncio
async def test_create_reports_an_invalid_source_ledger_as_bad_request(
    async_client, curator_headers
):
    """A projection error is the caller's mistake, not a server failure."""
    document = _curation_document()
    document["hnf1bCuration"]["observationsById"]["report-1"]["surprise"] = 1
    response = await async_client.post(
        f"{BASE}/", json={"phenopacket": document}, headers=curator_headers
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["validation_errors"]


@pytest.mark.asyncio
async def test_sorting_survives_a_long_numeric_subject_id(record):
    """A date-based id overflowed INTEGER and broke the list for everyone."""
    await record.create(_document(record.id, subject_id="patient-20240115123456"))
    other = Record(record.client, "LIFECYCLE-2", record.curator, record.admin)
    await other.create(_document(other.id, subject_id="patient-7"))

    response = await record.client.get(
        f"{BASE}/?sort=subject_id", headers=record.curator
    )
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["data"]] == [other.id, record.id]


@pytest.mark.asyncio
async def test_edits_name_the_last_editor(record):
    """``updated_by`` was never written after the revision ledger arrived."""
    await record.create(_document(record.id))
    created = await record.client.get(record.url, headers=record.curator)
    assert created.json()["updated_by"] is None
    await record.put(_document(record.id, sex="FEMALE"), headers=record.admin)
    updated = await record.client.get(record.url, headers=record.curator)
    assert updated.json()["updated_by"] == "testadmin"


@pytest.mark.asyncio
async def test_public_metadata_describes_the_published_version(record):
    """Unpublished work and staff names stay invisible to anonymous readers."""
    await record.create(_document(record.id))
    published = await record.publish()
    before = await record.public()
    assert before["revision"] == published["revision_number"]
    assert before["created_by"] is before["updated_by"] is None

    await record.put(_document(record.id, sex="FEMALE"))
    assert await record.public() == before
    assert (await record.discard()).status_code == 200
    assert await record.public() == before


# ---------------------------------------------------------------------- submit


@pytest.mark.asyncio
async def test_submit_survives_a_projector_change(record, monkeypatch):
    """A new canonical form goes into the candidate, not into the draft row."""
    await record.create(_document(record.id))
    await record.publish()
    await record.put(_document(record.id, sex="FEMALE"))
    original = PhenopacketStateService._canonicalize_for_persistence

    def newer_projector(content, *, publish=False):
        return {**original(content, publish=publish), "projector": "v2"}

    monkeypatch.setattr(
        PhenopacketStateService,
        "_canonicalize_for_persistence",
        staticmethod(newer_projector),
    )
    draft_id = (await record.client.get(record.url, headers=record.curator)).json()[
        "editing_revision_id"
    ]
    candidate = await record.submit()

    assert candidate["content_jsonb"]["projector"] == "v2"
    draft = await record.client.get(
        f"{record.url}/revisions/{draft_id}", headers=record.curator
    )
    assert "projector" not in draft.json()["content_jsonb"]


# --------------------------------------------------------------- imported records


@pytest.mark.asyncio
async def test_imported_record_with_a_resolved_issue_can_be_approved(
    async_client, db_session, curator_user, curator_headers, admin_headers
):
    """The importer's root event is as good as ``created`` for the review cycle."""
    manifest, observations = _input()
    await TypedObservationImportService(db_session, actor=curator_user).apply(
        manifest=manifest, observations_by_subject=observations
    )
    await db_session.commit()
    record_id = await db_session.scalar(text("SELECT phenopacket_id FROM phenopackets"))
    record = Record(async_client, record_id, curator_headers, admin_headers)
    candidate = await record.submit()
    issue = await record.raise_issue(candidate)

    context = await async_client.get(
        f"{record.url}/review-context", headers=admin_headers
    )
    contributors = context.json()["audit"]["contributors"]
    assert [person["id"] for person in contributors] == [curator_user.id]

    resolved = await async_client.post(
        f"/api/v2/comments/{issue['id']}/resolve",
        json={
            "record_revision": record.revision,
            "rationale": "checked",
            "disposition": "addressed",
        },
        headers=admin_headers,
    )
    assert resolved.status_code == 200, resolved.text
    approved = await record.approve(candidate)
    assert approved.status_code == 200, approved.text


# --------------------------------------------------------------- discard a draft


@pytest.mark.asyncio
async def test_discard_draft_returns_to_the_published_content(record, db_session):
    """The draft goes, the ledger keeps it, and a new edit starts from the head."""
    await record.create(_document(record.id, sex="MALE"))
    published = await record.publish()
    await record.put(_document(record.id, sex="FEMALE"))
    public_before = await record.public()

    response = await record.discard()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["phenopacket"]["effective_state"] == "published"
    assert body["phenopacket"]["editing_revision_id"] is None
    assert body["phenopacket"]["draft_owner_id"] is None
    assert body["phenopacket"]["phenopacket"]["subject"]["sex"] == "MALE"
    revision = body["revision"]
    assert revision["is_head_published"] is True
    assert (revision["from_state"], revision["to_state"]) == ("draft", "published")
    assert revision["change_reason"] == "obsolete"
    assert revision["content_sha256"] == published["content_sha256"]
    assert revision["decision_metadata"]["published_revision_id"] == published["id"]
    assert await record.public() == public_before

    history = await record.client.get(f"{record.url}/revisions", headers=record.curator)
    assert history.json()["meta"]["total"] == record.revision

    await record.put(_document(record.id, sex="OTHER_SEX"))
    assert (await record.discard()).status_code == 200
    await record.put(_document(record.id, sex="OTHER_SEX"))
    await record.publish()
    assert (await record.public())["phenopacket"]["subject"]["sex"] == "OTHER_SEX"


@pytest.mark.asyncio
async def test_discard_draft_closes_the_cycle_with_its_open_issues(record):
    """A discarded candidate's open issue must not block the next candidate."""
    await record.create(_document(record.id))
    await record.publish()
    await record.put(_document(record.id, sex="FEMALE"))
    candidate = await record.submit()
    await record.raise_issue(candidate)

    blocked = await record.discard()
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["code"] == "invalid_transition"
    withdrawn = await record.transition("draft", record.curator)
    assert withdrawn.status_code == 200, withdrawn.text
    assert (await record.discard()).status_code == 200

    await record.put(_document(record.id, sex="OTHER_SEX"))
    await record.publish()


@pytest.mark.asyncio
async def test_discard_draft_after_requested_changes_and_admin_override(record):
    """Changes-requested drafts qualify, and an admin may discard any draft."""
    await record.create(_document(record.id))
    await record.publish()
    await record.put(_document(record.id, sex="FEMALE"))
    await record.submit()
    requested = await record.transition("changes_requested", record.admin)
    assert requested.status_code == 200, requested.text

    detail = await record.client.get(record.url, headers=record.admin)
    capabilities = {
        item["action"]: item for item in detail.json()["transition_capabilities"]
    }
    assert capabilities["discard_draft"]["allowed"] is True
    response = await record.discard(record.admin)
    assert response.status_code == 200, response.text
    assert response.json()["revision"]["from_state"] == "changes_requested"


@pytest.mark.asyncio
async def test_discard_draft_guards(record, another_curator, viewer_headers):
    """Never-published, foreign, stale, and unexplained discards are refused."""
    await record.create(_document(record.id))
    assert (await record.discard()).status_code == 409
    await record.publish()
    assert (await record.discard()).status_code == 409
    await record.put(_document(record.id, sex="FEMALE"))

    login = await record.client.post(
        "/api/v2/auth/login",
        json={"username": "curator2", "password": "CuratorPass123!"},
    )
    other = {"Authorization": f"Bearer {login.json()['access_token']}"}
    foreign = await record.discard(other)
    assert foreign.status_code == 403
    assert foreign.json()["detail"]["code"] == "forbidden_not_owner"
    detail = await record.client.get(record.url, headers=other)
    assert {
        "action": "discard_draft",
        "allowed": False,
        "blocked_by": ["forbidden_not_owner"],
    } in detail.json()["transition_capabilities"]

    assert (await record.discard(viewer_headers)).status_code == 403
    stale = await record.discard(revision=1)
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "revision_mismatch"
    assert (await record.discard(reason="   ")).status_code == 422
    draft = await record.client.get(record.url, headers=record.curator)
    assert draft.json()["effective_state"] == "draft"


# -------------------------------------------------------------- delete / restore


async def _delete(record: Record) -> dict:
    response = await record.client.request(
        "DELETE",
        record.url,
        json={"change_reason": "mistake", "revision": record.revision},
        headers=record.curator,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _restore(record: Record, headers: dict, revision: int | None = None):
    return await record.client.post(
        f"{record.url}/restore",
        json={
            "change_reason": "deleted by mistake",
            "revision": record.revision if revision is None else revision,
        },
        headers=headers,
    )


@pytest.mark.asyncio
async def test_restore_brings_back_a_published_record_with_its_draft(record):
    """Everything returns: public content, open draft, owner, and history."""
    await record.create(_document(record.id, sex="MALE"))
    await record.publish()
    await record.put(_document(record.id, sex="FEMALE"))
    public_before = await record.public()

    deleted = await _delete(record)
    assert deleted["revision"] == record.revision
    assert (await record.client.get(record.url)).status_code == 404
    history = await record.client.get(f"{record.url}/revisions", headers=record.curator)
    assert history.status_code == 200
    first = history.json()["data"][0]
    assert first["revision_number"] == record.revision
    one = await record.client.get(
        f"{record.url}/revisions/{first['id']}", headers=record.curator
    )
    assert one.status_code == 200
    audit = await record.client.get(f"{record.url}/audit", headers=record.curator)
    assert sum(row["source"] == "revision" for row in audit.json()) == record.revision

    response = await _restore(record, record.admin)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["effective_state"] == "draft"
    assert body["draft_owner_username"] == "testcurator"
    assert body["phenopacket"]["subject"]["sex"] == "FEMALE"
    assert await record.public() == public_before
    audit = await record.client.get(f"{record.url}/audit", headers=record.curator)
    entry = next(row for row in audit.json() if row["action"] == "RESTORE")
    assert entry["changed_by"] == "testadmin"
    assert entry["change_reason"] == "deleted by mistake"

    await record.publish()


@pytest.mark.asyncio
async def test_restore_guards(record):
    """Only an admin restores, only a deleted record, only its last revision."""
    assert (await _restore(record, record.admin)).status_code == 404
    await record.create(_document(record.id))
    live = await _restore(record, record.admin)
    assert live.status_code == 409
    assert live.json()["detail"]["code"] == "not_deleted"

    await _delete(record)
    assert (await _restore(record, record.curator)).status_code == 403
    assert (await _restore(record, record.admin, revision=99)).status_code == 409
    transition = await record.transition("in_review", record.curator)
    assert transition.status_code == 404

    duplicate = await record.client.post(
        f"{BASE}/",
        json={"phenopacket": _document(record.id)},
        headers=record.curator,
    )
    assert duplicate.status_code == 409
    assert "administrator can restore" in duplicate.json()["detail"]
    assert (await _restore(record, record.admin)).status_code == 200


# ------------------------------------------------------------- visibility helper


@pytest.mark.asyncio
async def test_curator_content_refuses_an_unloaded_draft(
    clone_in_progress_record, db_session
):
    """Falling back to the published content would hide the draft."""
    record_id = clone_in_progress_record["record"].id
    await db_session.commit()
    db_session.expunge_all()
    bare = await db_session.get(Phenopacket, record_id)
    with pytest.raises(RuntimeError, match="was not loaded"):
        resolve_curator_content(bare)


# ------------------------------------------------------------- stable pagination


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "skip", "rows"),
    [
        ("by-variant/var-1?limit=7", "offset", lambda body: body),
        ("by-publication/PMID:123?limit=7", "skip", lambda body: body["data"]),
    ],
)
async def test_paging_loses_no_record_created_at_the_same_time(
    async_client, db_session, admin_user, path, skip, rows
):
    """An import gives all its rows one ``created_at``; pages must not overlap."""
    expected = {f"PAGE-{number:02d}" for number in range(40)}
    descriptor = {"variantInterpretation": {"variationDescriptor": {"id": "var-1"}}}
    for record_id in sorted(expected):
        content = _document(
            record_id,
            interpretations=[{"diagnosis": {"genomicInterpretations": [descriptor]}}],
        )
        content["metaData"]["externalReferences"] = [{"id": "PMID:123"}]
        packet = Phenopacket(
            phenopacket_id=record_id, phenopacket=content, state="draft"
        )
        db_session.add(packet)
        await db_session.flush()
        head = PhenopacketRevision(
            record_id=packet.id,
            revision_number=1,
            state="published",
            content_jsonb=content,
            change_reason="seed",
            actor_id=admin_user.id,
            to_state="published",
        )
        db_session.add(head)
        await db_session.flush()
        packet.head_published_revision_id = head.id
        packet.state = "published"
    # One transaction, so ``now()`` gives every row the same timestamp.
    await db_session.commit()
    distinct = text("SELECT count(DISTINCT created_at) FROM phenopackets")
    assert await db_session.scalar(distinct) == 1

    seen: list[str] = []
    for offset in range(0, 42, 7):
        response = await async_client.get(f"{BASE}/{path}&{skip}={offset}")
        assert response.status_code == 200, response.text
        seen += [row["phenopacket_id"] for row in rows(response.json())]
    assert sorted(seen) == sorted(expected)
    if skip == "offset":
        by_id = "SELECT phenopacket_id FROM phenopackets ORDER BY id DESC"
        assert seen == list(await db_session.scalars(text(by_id)))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "?page[number]={}",
        "review-queue?page[number]={}",
        "by-variant/var-1?offset={}",
        "by-publication/PMID:123?skip={}",
        "PAGE-1/revisions?page[number]={}",
        "../publications/?page[number]={}",
        "../comments?filter[record_type]=phenopacket"
        "&filter[record_id]=00000000-0000-0000-0000-000000000000&page[number]={}",
    ],
)
async def test_absurd_page_is_a_client_error(async_client, curator_headers, path):
    """An offset beyond 64 bits used to fail inside PostgreSQL."""
    url = f"{BASE}/{path.format(10**19)}".replace("phenopackets/../", "")
    response = await async_client.get(url, headers=curator_headers)
    assert response.status_code == 422, response.text
