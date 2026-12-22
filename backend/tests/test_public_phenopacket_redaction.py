"""Public representation must be recursive default-deny and head-authoritative."""

import random
import re
import time

import pytest

from app.phenopackets.privacy import (
    PublicRepresentationError,
    _contains_email,
    redact_public_document,
    sanitize_profile_document,
)
from app.phenopackets.services.representation_service import (
    RepresentationValidationError,
    ga4gh_representation,
    profile_representation,
)
from tests.test_curation_observation_api import _curation_document


def test_public_redaction_removes_nested_private_curation_and_reviewer_values():
    """No private curation or reviewer/source identifiers survive recursive shaping."""
    document = {
        "id": "pp-1",
        "subject": {"id": "1", "sex": "FEMALE", "email": "patient@example.org"},
        "metaData": {"created": "2026-08-09T00:00:00Z", "createdBy": "system"},
        "hnf1bCuration": {"reviewer": "curator@example.org", "comments": "secret"},
        "interpretations": [
            {
                "diagnosis": {
                    "genomicInterpretations": [],
                    "sourceReportId": "report-17",
                }
            }
        ],
    }

    public = redact_public_document(document)

    assert "hnf1bCuration" not in public
    assert "email" not in public["subject"]
    assert "sourceReportId" not in public["interpretations"][0]["diagnosis"]


def test_public_redaction_preserves_unknown_parser_valid_fields():
    """The common serializer is non-lossy except for targeted local secrets."""
    assert redact_public_document({"id": "pp-1", "unrecognizedPublicField": {}}) == {
        "id": "pp-1",
        "unrecognizedPublicField": {},
    }


def test_ga4gh_representation_preserves_official_resource_source_fields():
    """A valid GA4GH resource ``url``/``iriPrefix`` is not mistaken for source PII."""
    document = {
        "id": "pp-1",
        "subject": {"id": "1"},
        "metaData": {
            "created": "2026-08-09T00:00:00Z",
            "createdBy": "system",
            "resources": [
                {
                    "id": "hp",
                    "name": "HPO",
                    "namespacePrefix": "HP",
                    "url": "https://hpo.jax.org",
                    "iriPrefix": "http://purl.obolibrary.org/obo/HP_",
                }
            ],
        },
    }

    rendered = ga4gh_representation(document)

    assert rendered["metaData"]["resources"][0]["url"] == "https://hpo.jax.org"


def test_profile_rejects_nested_credential_and_raw_source_values():
    """Curator profile export rejects restricted nested provenance, not only email."""
    with pytest.raises(PublicRepresentationError, match="restricted"):
        sanitize_profile_document(
            {"hnf1bCuration": {"observationsById": {"x": {"raw": "secret"}}}}
        )


def test_profile_permits_sanitized_curation_but_rejects_token_variants():
    """Local curation is profile-safe after sanitization; credentials never are."""
    document = {"hnf1bCuration": {"projection": {"algorithmVersion": "1"}}}
    assert sanitize_profile_document(document) == document
    for key in ("apiKey", "api_key", "accessToken", "access_token", "clientSecret"):
        with pytest.raises(PublicRepresentationError, match="restricted"):
            sanitize_profile_document({"hnf1bCuration": {key: "secret"}})


def test_ga4gh_representation_preserves_medical_actions():
    """Parser-valid GA4GH fields are retained rather than allowlist-truncated."""
    document = {
        "id": "pp-1",
        "subject": {"id": "1"},
        "medicalActions": [{"procedure": {"code": {"id": "NCIT:C25218"}}}],
        "metaData": {"created": "2026-08-09T00:00:00Z", "createdBy": "system"},
    }
    assert "medicalActions" in ga4gh_representation(document)


def test_public_redaction_removes_date_of_birth():
    """DateOfBirth must be redacted from public document representations."""
    document = {
        "id": "pp-1",
        "subject": {
            "id": "patient-1",
            "dateOfBirth": "1990-01-01T00:00:00Z",
            "sex": "FEMALE",
        },
    }
    public = redact_public_document(document)
    assert "dateOfBirth" not in public["subject"]
    assert public["subject"]["id"] == "patient-1"
    assert public["subject"]["sex"] == "FEMALE"


def test_email_detection_matches_the_reference_expression():
    """The linear scan accepts exactly the strings the documented regex accepts."""
    reference = re.compile(r"\b[^\s@]+@[^\s@]+\.[^\s@]+\b")
    rnd = random.Random(20261222)
    alphabet = ["a", "é", "_", "1", ".", ".", "@", "@", " ", "\u00a0", "-", "\x1c"]
    hits = 0
    for _ in range(60_000):
        text = "".join(rnd.choices(alphabet, k=rnd.randint(3, 12)))
        expected = reference.search(text) is not None
        hits += expected
        assert _contains_email(text) is expected, repr(text)
    assert hits > 500


def test_redaction_of_long_unbroken_text_is_not_quadratic():
    """A long token once took the event loop hostage (8 KB: 0.3 s, growing n²)."""
    document = {"id": "pp-1", "note": "a-" * 100_000 + "@"}
    started = time.perf_counter()
    assert redact_public_document(document) == document
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize(
    "key", ["API-Key", "e_mail", "raw_Value", "Date Of Birth", "hnf1b_curation"]
)
def test_redaction_ignores_case_and_separators_in_restricted_keys(key):
    """Every spelling of a restricted key is dropped, at any depth."""
    assert redact_public_document({"id": "x", "a": [{key: "s", "b": 1}]}) == {
        "id": "x",
        "a": [{"b": 1}],
    }


def test_profile_export_keeps_declared_v2_provenance():
    """Raw source cells are part of the v2 ledger, so it must stay exportable."""
    document = _curation_document()
    observation = document["hnf1bCuration"]["observationsById"]["report-1"]
    observation["notes"] = {
        "comment": {"raw": "seen twice", "sourceStatus": "stated", "value": "seen"}
    }
    assert profile_representation(document) == document


@pytest.mark.parametrize(
    "leak",
    [
        {"apiKey": "secret"},
        {"raw": "undeclared"},
        {"notes": {"comment": {"raw": "a@b.org", "sourceStatus": "stated"}}},
    ],
)
def test_profile_export_still_refuses_undeclared_or_email_values(leak):
    """Accepting ``raw`` where the model declares it opens no other door."""
    document = _curation_document()
    document["hnf1bCuration"]["observationsById"]["report-1"].update(leak)
    with pytest.raises(RepresentationValidationError, match="restricted"):
        profile_representation(document)


def test_profile_export_refuses_restricted_keys_outside_the_curation_block():
    """The v2 exception is scoped to ``hnf1bCuration``."""
    document = _curation_document()
    document["subject"]["comment"] = "private"
    with pytest.raises(RepresentationValidationError, match="restricted"):
        profile_representation(document)
