"""The comparison endpoint on synthetic cohorts, verified against scipy."""

from __future__ import annotations

import pytest
from scipy import stats

from tests.analytics_seed import (
    FRAMESHIFT,
    MISSENSE,
    RENAL_CYSTS,
    cnv,
    feature,
    publish,
    record,
    typed_variant,
    variant,
)

CYSTS = [feature(RENAL_CYSTS)]
NO_CYSTS = [feature(RENAL_CYSTS, excluded=True)]
MODY = "HP:0004904"


async def _compare(client, comparison="truncating_vs_non_truncating", **params):
    response = await client.get(
        "/api/v2/phenopackets/compare/variant-types",
        params={"comparison": comparison, "min_prevalence": 0, **params},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _counts(body, term=RENAL_CYSTS):
    (row,) = [p for p in body["phenotypes"] if p["hpo_id"] == term]
    return (
        row["group1_present"],
        row["group1_absent"],
        row["group2_present"],
        row["group2_absent"],
    )


@pytest.mark.asyncio
async def test_people_with_two_variants_count_once(
    async_client, db_session, admin_user
):
    """Doubling every variant must not halve the p-value's sample size."""
    second_frameshift = variant("c.826C>T|p.(Arg276ThrfsTer9)")
    second_missense = variant("c.494G>A|p.(Arg165His)")
    await publish(
        db_session,
        admin_user,
        [
            record(variant(FRAMESHIFT), second_frameshift, features=CYSTS)
            for _ in range(4)
        ]
        + [
            record(
                variant(MISSENSE),
                second_missense,
                features=CYSTS if i < 1 else NO_CYSTS,
            )
            for i in range(4)
        ],
    )
    body = await _compare(async_client)
    assert (body["group1_count"], body["group2_count"]) == (4, 4)
    assert _counts(body) == (4, 0, 1, 3)
    assert body["phenotypes"][0]["p_value"] == pytest.approx(
        stats.fisher_exact([[4, 0], [1, 3]]).pvalue
    )


@pytest.mark.asyncio
async def test_person_with_both_classes_is_truncating(
    async_client, db_session, admin_user
):
    """Nobody is in both groups."""
    await publish(
        db_session,
        admin_user,
        [
            record(variant(MISSENSE), variant(FRAMESHIFT), features=CYSTS),
            record(variant(MISSENSE), features=CYSTS),
        ],
    )
    body = await _compare(async_client)
    assert _counts(body) == (1, 0, 1, 0)


@pytest.mark.asyncio
async def test_classes_do_not_depend_on_annotations_or_shape(
    async_client, db_session, admin_user
):
    """Annotated, unannotated and typed records of a variant are one group.

    Before, a P/LP missense without annotation, or in the typed shape, could change
    group and hide a real difference.
    """
    truncating = [
        variant(FRAMESHIFT),
        variant(FRAMESHIFT, impact="LOW"),
        typed_variant("NM_000458.4:c.443del p.(Ser148LeufsTer5)"),
    ]
    missense = [
        variant("c.494G>A|p.(Arg165His)"),
        variant("c.494G>A|p.(Arg165His)", impact="LOW"),
        typed_variant("NM_000458.4:c.494G>A p.(Arg165His)"),
    ]
    await publish(
        db_session,
        admin_user,
        [
            record(truncating[i % 3], features=CYSTS if i < 15 else NO_CYSTS)
            for i in range(20)
        ]
        + [
            record(missense[i % 3], features=CYSTS if i < 5 else NO_CYSTS)
            for i in range(20)
        ],
    )
    body = await _compare(async_client)
    assert _counts(body) == (15, 5, 5, 15)
    row = body["phenotypes"][0]
    assert row["p_value"] == pytest.approx(
        stats.fisher_exact([[15, 5], [5, 15]]).pvalue
    )
    assert row["odds_ratio"] == pytest.approx(9.0)
    assert row["significant"] is True


@pytest.mark.asyncio
async def test_present_wins_over_excluded_for_one_person(
    async_client, db_session, admin_user
):
    """Two entries of a term for one person are one observation."""
    await publish(
        db_session,
        admin_user,
        [
            record(variant(FRAMESHIFT), features=NO_CYSTS + CYSTS),
            record(variant(MISSENSE), features=NO_CYSTS + NO_CYSTS),
        ],
    )
    assert _counts(await _compare(async_client)) == (1, 0, 0, 1)


@pytest.mark.asyncio
async def test_reporting_modes(async_client, db_session, admin_user):
    """all_cases takes "not reported" as absent; reported_only leaves it out."""
    await publish(
        db_session,
        admin_user,
        [
            record(variant(FRAMESHIFT), features=CYSTS),
            record(variant(FRAMESHIFT), features=NO_CYSTS),
            record(variant(FRAMESHIFT)),
            record(variant(MISSENSE), features=NO_CYSTS),
            record(variant(MISSENSE), features=[feature(MODY)]),
        ],
    )
    reported = await _compare(async_client, reporting_mode="reported_only")
    assert _counts(reported) == (1, 1, 0, 1)
    # MODY was only ever recorded in one group, so there is nothing to compare.
    assert [p["hpo_id"] for p in reported["phenotypes"]] == [RENAL_CYSTS]

    everyone = await _compare(async_client, reporting_mode="all_cases")
    assert _counts(everyone) == (1, 2, 0, 2)
    assert _counts(everyone, MODY) == (0, 3, 1, 1)

    for body in (reported, everyone):
        assert (body["group1_count"], body["group2_count"]) == (3, 2)
    assert (await _compare(async_client))["metadata"][
        "reporting_mode"
    ] == "reported_only"


@pytest.mark.asyncio
async def test_summary_covers_every_tested_phenotype(
    async_client, db_session, admin_user
):
    """Limit shortens the list, not the group sizes or the significant count."""
    terms = [f"HP:900000{i}" for i in range(4)]
    present = [feature(t) for t in terms]
    absent = [feature(t, excluded=True) for t in terms]
    await publish(
        db_session,
        admin_user,
        [record(variant(FRAMESHIFT), features=present) for _ in range(8)]
        + [record(variant(MISSENSE), features=absent) for _ in range(8)]
        + [record(variant(MISSENSE)) for _ in range(2)],
    )
    body = await _compare(async_client, limit=1)
    assert len(body["phenotypes"]) == 1
    assert body["metadata"]["significant_count"] == 4
    assert body["metadata"]["total_phenotypes_compared"] == 4
    assert (body["group1_count"], body["group2_count"]) == (8, 10)


@pytest.mark.asyncio
async def test_synthetic_records_are_excluded(async_client, db_session, admin_user):
    """Leftover e2e- records are not patients."""
    await publish(
        db_session,
        admin_user,
        [record(variant(FRAMESHIFT), features=CYSTS)],
        prefix="e2e-compare",
    )
    body = await _compare(async_client)
    assert body["group1_count"] == 0
    assert body["phenotypes"] == []


@pytest.mark.asyncio
async def test_group_membership_per_mode(async_client, db_session, admin_user):
    """The four comparisons share one definition of a CNV."""
    await publish(
        db_session,
        admin_user,
        [
            record(cnv()),
            record(cnv(), variant(MISSENSE)),
            record(cnv("DUP")),
            record(cnv(length=3_000)),  # intragenic, not a 17q deletion
            record(variant(FRAMESHIFT)),
            record(variant(MISSENSE)),
            record(variant(MISSENSE, status="UNCERTAIN_SIGNIFICANCE")),
        ],
    )
    sizes = {}
    for comparison in (
        "truncating_vs_non_truncating",
        "truncating_vs_non_truncating_excl_cnv",
        "cnv_vs_point_mutation",
        "cnv_deletion_vs_duplication",
    ):
        body = await _compare(async_client, comparison)
        sizes[comparison] = (body["group1_count"], body["group2_count"])
    assert sizes == {
        "truncating_vs_non_truncating": (5, 1),
        "truncating_vs_non_truncating_excl_cnv": (2, 1),
        "cnv_vs_point_mutation": (3, 3),
        "cnv_deletion_vs_duplication": (2, 1),
    }
