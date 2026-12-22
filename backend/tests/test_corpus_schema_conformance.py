"""Shapes the stored corpus uses must stay saveable through the write path.

``PUT /api/v2/phenopackets/{id}`` validates the whole document, so a stored shape
that the validator rejects makes the record uneditable for curators. That
happened twice: 487 of 923 records failed the schema (missing
``interpretations[].id``, bare-string ``onset.age``), and 864 of 923 failed the
variant-format checks (structural VCF with an END field, SPDI with a deleted
length, several HGVS forms). Per ``docs/adr/0003-ga4gh-conformance-debt.md`` the
validators were widened to these shapes; the records were not migrated.

The synthetic tests cover every one of those shapes and always run. The last test
checks a complete corpus. It needs a database that holds one, so it runs only
when ``PHENOPACKET_CORPUS_DATABASE_URL`` names it::

    PHENOPACKET_CORPUS_DATABASE_URL=postgresql+asyncpg://... \
        uv run pytest tests/test_corpus_schema_conformance.py
"""

from __future__ import annotations

import json
import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.phenopackets.models import Phenopacket
from app.phenopackets.validator import PhenopacketValidator

_CORPUS_DATABASE_URL = os.environ.get("PHENOPACKET_CORPUS_DATABASE_URL")

# (HGVS/VCF/SPDI syntax, a value the corpus stores, a broken variation of it)
_VARIANT_EXPRESSIONS = [
    ("vcf", "17-36459258-37832869-C-<DEL>", "17-36459258-37832869-C-DEL"),
    ("spdi", "NC_000017.11:37739585:1:C", "NC_000017.11:37739585:1"),
    ("hgvs.p", "NP_000449.3:p.Pro328LeufsTer48", "NP_000449.3:p.Pro328LeufsTer"),
    ("hgvs.p", "NP_000449.3:p.Arg137_Lys161del", "NP_000449.3:p.Arg137_del"),
    ("hgvs.p", "NP_000449.3:p.Ala373_Gln383delinsGlu", "NP_000449.3:p.Ala373delins"),
    ("hgvs.g", "NC_000017.11:g.37731657del", "NC_000017.11:g.del"),
    ("hgvs.c", "NM_000458.4:c.544+3_544+6del", "NM_000458.4:c.544+3_del"),
    (
        "hgvs.c",
        "NM_000458.4:c.499_504delGCTCTGinsCCCCT",
        "NM_000458.4:c.499_504delGCTCTGins",
    ),
]


def _phenopacket(
    *,
    expression: tuple[str, str] | None = None,
    interpretation_id: str | None = "interpretation-1",
    onset_age: object = None,
) -> dict:
    """Build a complete, valid document with one stored shape changed."""
    descriptor: dict = {"id": "var:synthetic", "moleculeContext": "genomic"}
    if expression:
        syntax, value = expression
        descriptor["expressions"] = [{"syntax": syntax, "value": value}]
    interpretation: dict = {
        "progressStatus": "SOLVED",
        "diagnosis": {
            "disease": {
                "id": "MONDO:0007669",
                "label": "renal cysts and diabetes syndrome",
            },
            "genomicInterpretations": [
                {
                    "subjectOrBiosampleId": "patient-1",
                    "interpretationStatus": "PATHOGENIC",
                    "variantInterpretation": {
                        "acmgPathogenicityClassification": "PATHOGENIC",
                        "therapeuticActionability": "UNKNOWN_ACTIONABILITY",
                        "variationDescriptor": descriptor,
                    },
                }
            ],
        },
    }
    if interpretation_id:
        interpretation["id"] = interpretation_id
    feature: dict = {
        "type": {"id": "HP:0012622", "label": "Chronic kidney disease"},
        "excluded": False,
    }
    if onset_age is not None:
        feature["onset"] = {"age": onset_age}
    return {
        "id": "corpus-shape-1",
        "subject": {"id": "patient-1", "sex": "FEMALE"},
        "phenotypicFeatures": [feature],
        "interpretations": [interpretation],
        "metaData": {
            "created": "2026-01-01T00:00:00Z",
            "createdBy": "corpus-shape-test",
            "phenopacketSchemaVersion": "2.0.0",
            "resources": [
                {
                    "id": "hp",
                    "name": "Human Phenotype Ontology",
                    "url": "http://purl.obolibrary.org/obo/hp.owl",
                    "version": "2025-01-16",
                    "namespacePrefix": "HP",
                    "iriPrefix": "http://purl.obolibrary.org/obo/HP_",
                }
            ],
        },
    }


_STORED_SHAPES = [
    pytest.param(_phenopacket(interpretation_id=None), id="no-interpretation-id"),
    pytest.param(_phenopacket(onset_age="P13Y"), id="onset-age-as-string"),
    pytest.param(
        _phenopacket(onset_age={"iso8601duration": "P13Y"}), id="onset-age-as-object"
    ),
    pytest.param(
        _phenopacket(interpretation_id=None, onset_age="P4Y"), id="both-at-once"
    ),
    *(
        pytest.param(_phenopacket(expression=(syntax, value)), id=value)
        for syntax, value, _ in _VARIANT_EXPRESSIONS
    ),
]


@pytest.mark.parametrize("stored", _STORED_SHAPES)
async def test_stored_shape_round_trips_through_the_write_path(
    async_client, curator_headers, curator_user, db_session, stored
):
    """GET a stored record and PUT it back unchanged, as the console does."""
    db_session.add(
        Phenopacket(
            phenopacket_id=stored["id"],
            phenopacket=stored,
            state="draft",
            revision=1,
            draft_owner_id=curator_user.id,
            created_by_id=curator_user.id,
        )
    )
    await db_session.commit()
    url = f"/api/v2/phenopackets/{stored['id']}"

    fetched = await async_client.get(url, headers=curator_headers)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["phenopacket"] == stored

    saved = await async_client.put(
        url,
        json={
            "phenopacket": fetched.json()["phenopacket"],
            "revision": fetched.json()["revision"],
            "change_reason": "round trip without a content change",
        },
        headers=curator_headers,
    )
    assert saved.status_code == 200, saved.text


@pytest.mark.parametrize(
    ("syntax", "broken"),
    [
        pytest.param(syntax, broken, id=broken)
        for syntax, _, broken in _VARIANT_EXPRESSIONS
    ],
)
def test_broken_variant_expression_is_still_rejected(syntax, broken):
    """The widened formats must not accept anything that merely looks similar."""
    assert PhenopacketValidator().validate(_phenopacket(expression=(syntax, broken)))


@pytest.mark.skipif(
    not _CORPUS_DATABASE_URL,
    reason="opt-in: set PHENOPACKET_CORPUS_DATABASE_URL to a loaded corpus",
)
async def test_every_record_of_a_real_corpus_passes_write_path_validation():
    """Every stored record passes the validator that ``PUT`` runs."""
    engine = create_async_engine(_CORPUS_DATABASE_URL)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text("SELECT phenopacket_id, phenopacket FROM phenopackets")
            )
            rows = result.fetchall()
    finally:
        await engine.dispose()
    assert rows, "the corpus database holds no phenopackets"

    validator = PhenopacketValidator()
    failures = {
        phenopacket_id: errors
        for phenopacket_id, document in rows
        if (
            errors := validator.validate(
                json.loads(document) if isinstance(document, str) else document
            )
        )
    }
    assert not failures, (
        f"{len(failures)} of {len(rows)} stored phenopackets cannot be saved, "
        f"e.g. {next(iter(failures.items()))}"
    )
