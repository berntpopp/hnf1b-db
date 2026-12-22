"""Truncating / non-truncating rules, checked through the comparison endpoint.

The rules follow the project's R reference analysis: VEP impact HIGH is
truncating, MODERATE is not, LOW is truncating only when pathogenic, and without
an impact the variant type or the HGVS protein change decides. The endpoint compares pathogenic and likely pathogenic variants
only.

Every test seeds its own published people, so none of them can pass on an empty
database.
"""

import pytest
from scipy import stats

from app.phenopackets.models import Phenopacket, PhenopacketRevision

COMPARE_PATH = "/api/v2/phenopackets/compare/variant-types"

CKD = {"id": "HP:0012622", "label": "Chronic kidney disease"}
DIABETES = {"id": "HP:0004904", "label": "Maturity-onset diabetes of the young"}


def _variant(
    variant_id: str,
    classification: str,
    *,
    impact: str | None = None,
    protein: str | None = None,
) -> dict:
    """Build one interpretation in the shape the database stores."""
    extensions = []
    if impact:
        extensions.append({"name": "vep_annotation", "value": {"impact": impact}})
    expressions = [{"syntax": "hgvs.p", "value": protein}] if protein else []
    return {
        "id": f"interpretation-{variant_id}",
        "progressStatus": "SOLVED",
        "diagnosis": {
            "genomicInterpretations": [
                {
                    "interpretationStatus": classification,
                    "variantInterpretation": {
                        "acmgPathogenicityClassification": classification,
                        "variationDescriptor": {
                            "id": variant_id,
                            "extensions": extensions,
                            "expressions": expressions,
                        },
                    },
                }
            ]
        },
    }


async def _publish(db_session, actor, person: str, variant: dict, features: list):
    """Store one published person: draft, revision, then the published head."""
    content = {
        "id": person,
        "subject": {"id": person, "sex": "FEMALE"},
        "phenotypicFeatures": features,
        "interpretations": [variant],
        "metaData": {"created": "2026-01-01T00:00:00Z", "resources": []},
    }
    record = Phenopacket(
        phenopacket_id=person,
        phenopacket=content,
        subject_id=person,
        subject_sex="FEMALE",
        state="draft",
        revision=1,
        created_by_id=actor.id,
    )
    db_session.add(record)
    await db_session.flush()
    revision = PhenopacketRevision(
        record_id=record.id,
        revision_number=1,
        state="published",
        content_jsonb=content,
        change_reason="classification test fixture",
        actor_id=actor.id,
        from_state=None,
        to_state="published",
        event_type="created",
    )
    db_session.add(revision)
    await db_session.flush()
    record.state = "published"
    record.head_published_revision_id = revision.id
    await db_session.commit()


async def _compare(async_client) -> dict:
    response = await async_client.get(
        COMPARE_PATH,
        params={
            "comparison": "truncating_vs_non_truncating",
            "limit": 50,
            "min_prevalence": 0.0,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    ("variant", "expected_group"),
    [
        pytest.param(
            _variant("var:high", "PATHOGENIC", impact="HIGH"),
            "truncating",
            id="high-impact",
        ),
        pytest.param(
            _variant("var:moderate", "PATHOGENIC", impact="MODERATE"),
            "non-truncating",
            id="moderate-impact-stays-non-truncating-even-if-pathogenic",
        ),
        pytest.param(
            _variant("var:low", "LIKELY_PATHOGENIC", impact="LOW"),
            "truncating",
            id="low-impact-but-pathogenic",
        ),
        pytest.param(
            _variant("var:17:36459258-37832869:DEL", "PATHOGENIC"),
            "truncating",
            id="deletion-without-impact",
        ),
        pytest.param(
            _variant("var:fs", "PATHOGENIC", protein="NP_000449.3:p.Pro328LeufsTer48"),
            "truncating",
            id="frameshift-without-impact",
        ),
        pytest.param(
            _variant("var:missense", "PATHOGENIC", protein="NP_000449.3:p.Arg165His"),
            "non-truncating",
            id="missense-without-impact",
        ),
        pytest.param(
            _variant("var:vus", "UNCERTAIN_SIGNIFICANCE", impact="HIGH"),
            "not compared",
            id="uncertain-significance-is-left-out",
        ),
    ],
)
async def test_variant_lands_in_the_expected_group(
    async_client, db_session, admin_user, variant, expected_group
):
    # The endpoint reports only phenotypes seen in both groups, so each group
    # gets one fixed carrier next to the variant under test.
    for person, impact in (("control-t", "HIGH"), ("control-nt", "MODERATE")):
        control = _variant(f"var:{person}", "PATHOGENIC", impact=impact)
        await _publish(db_session, admin_user, person, control, [{"type": CKD}])
    await _publish(db_session, admin_user, "person-1", variant, [{"type": CKD}])

    data = await _compare(async_client)

    assert (data["group1_count"], data["group2_count"]) == {
        "truncating": (2, 1),
        "non-truncating": (1, 2),
        "not compared": (1, 1),
    }[expected_group]


async def test_comparison_counts_and_statistics_match_the_seeded_people(
    async_client, db_session, admin_user
):
    """Ten carriers per group: 9 against 2 with CKD, 5 against 5 with diabetes."""
    for group, impact, with_ckd in (("t", "HIGH", 9), ("nt", "MODERATE", 2)):
        for number in range(10):
            await _publish(
                db_session,
                admin_user,
                f"{group}-{number}",
                _variant(f"var:{group}-{number}", "PATHOGENIC", impact=impact),
                [
                    {"type": CKD, "excluded": number >= with_ckd},
                    {"type": DIABETES, "excluded": number >= 5},
                ],
            )

    data = await _compare(async_client)

    assert (data["group1_count"], data["group2_count"]) == (10, 10)
    by_id = {row["hpo_id"]: row for row in data["phenotypes"]}
    assert set(by_id) == {CKD["id"], DIABETES["id"]}

    ckd = by_id[CKD["id"]]
    assert (ckd["group1_present"], ckd["group1_absent"]) == (9, 1)
    assert (ckd["group2_present"], ckd["group2_absent"]) == (2, 8)
    assert ckd["group1_percentage"] == pytest.approx(90.0)
    assert ckd["group2_percentage"] == pytest.approx(20.0)
    assert ckd["p_value"] == pytest.approx(
        stats.fisher_exact([[9, 1], [2, 8]]).pvalue, rel=1e-3
    )

    diabetes = by_id[DIABETES["id"]]
    assert diabetes["p_value"] == pytest.approx(1.0)
    assert diabetes["effect_size"] == pytest.approx(0.0)
    assert ckd["effect_size"] > diabetes["effect_size"]
