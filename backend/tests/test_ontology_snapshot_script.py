"""The snapshot script must not lose terms when a lookup fails."""

import json

import pytest

from scripts import refresh_ontology_snapshot as script


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    """Store a snapshot of two terms and return its path."""
    path = tmp_path / "snapshot.json"
    entry = {"name": "Old", "synonyms": [], "definition": ""}
    path.write_text(
        json.dumps(
            {
                "_generated_against": {"hp": "2026-06-23"},
                "terms": {"HP:0000001": entry, "MONDO:0000001": entry},
            }
        )
    )
    monkeypatch.setattr(script, "_SNAPSHOT_PATH", path)
    monkeypatch.setattr(script, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(
        script, "build_term_id_list", lambda: ["HP:0000001", "MONDO:0000001"]
    )
    return path


class _Answer:
    status_code = 200

    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        return None

    def json(self):
        return self.body


@pytest.mark.parametrize("body", [{}, {"_embedded": {"terms": []}}, [], None])
def test_empty_answers_keep_the_stored_terms(snapshot, monkeypatch, body):
    """Terms without an answer were dropped, and the script reported success."""
    before = json.loads(snapshot.read_text())
    monkeypatch.setattr(script.requests, "get", lambda *a, **k: _Answer(body))
    assert script.main([]) == 1
    after = json.loads(snapshot.read_text())
    assert after["terms"] == before["terms"]
    assert after["_generated_against"]["hp"] == "2026-06-23"


def test_check_fails_when_it_could_not_check(snapshot, monkeypatch):
    """An outage is not "up to date"."""
    monkeypatch.setattr(script.requests, "get", lambda *a, **k: _Answer({}))
    script.main([])
    assert script.main(["--check"]) == 1


def test_obsolete_term_is_still_dropped(snapshot, monkeypatch):
    """That answer is definite, so the term must not stay endorsed."""
    iri = "http://purl.obolibrary.org/obo/MONDO_0000001"
    term = {"iri": iri, "label": "Gone", "is_obsolete": True}
    body = {"name": "New", "_embedded": {"terms": [term]}, "version": "v"}
    monkeypatch.setattr(script.requests, "get", lambda *a, **k: _Answer(body))
    assert script.main([]) == 0
    assert set(json.loads(snapshot.read_text())["terms"]) == {"HP:0000001"}
