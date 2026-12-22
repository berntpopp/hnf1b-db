"""Survival endpoint on synthetic cohorts, verified against scipy.

Every cohort below reproduces a case in which the curves used to be wrong.
"""

from __future__ import annotations

import random

import pytest
from scipy import stats

from app.phenopackets.survival_analysis import (
    calculate_kaplan_meier,
    calculate_log_rank_test,
)
from tests.analytics_seed import (
    CKD_3,
    CKD_5,
    CKD_ANY,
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

PATH = "/api/v2/phenopackets/aggregate/survival-data"


async def _survival(client, comparison="variant_type", endpoint="ckd_stage_3_plus"):
    response = await client.get(
        PATH, params={"comparison": comparison, "endpoint": endpoint}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return body, {group["name"]: group for group in body["groups"]}


def _final_survival(group: dict) -> float:
    return group["survival_data"][-1]["survival_probability"]


def _no_ckd(**kwargs):
    return record(
        variant(FRAMESHIFT), features=[feature(CKD_ANY, excluded=True)], **kwargs
    )


@pytest.mark.asyncio
async def test_events_without_onset_are_reported_not_dropped(
    async_client, db_session, admin_user
):
    """Four stage-5 patients without an onset must not vanish silently."""
    await publish(
        db_session,
        admin_user,
        [record(variant(FRAMESHIFT), features=[feature(CKD_5)]) for _ in range(4)]
        + [_no_ckd() for _ in range(6)],
    )
    body, groups = await _survival(async_client, endpoint="stage_5_ckd")
    assert groups["Truncating"]["n"] == 6
    assert groups["Truncating"]["events"] == 0
    assert groups["Truncating"]["excluded_unknown_onset"] == 4
    assert body["metadata"]["excluded_by_group"]["Truncating"] == {
        "excluded_unknown_onset": 4,
        "excluded_unknown_age": 0,
    }

    # At the last encounter their status is known, so they do count there.
    _, groups = await _survival(async_client, endpoint="current_age")
    assert (groups["Truncating"]["n"], groups["Truncating"]["events"]) == (10, 4)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "onset",
    [
        "P10Y",
        {"age": "P10Y"},
        {"age": {"iso8601duration": "P10Y"}},
    ],
)
async def test_every_stored_onset_shape_is_read(
    async_client, db_session, admin_user, onset
):
    """Importer, string and curated (nested) onsets give the same curve."""
    await publish(
        db_session,
        admin_user,
        [
            record(variant(FRAMESHIFT), features=[feature(CKD_5, onset=onset)]),
            _no_ckd(age={"age": {"iso8601duration": "P40Y"}}),
            _no_ckd(),
        ],
    )
    _, groups = await _survival(async_client, endpoint="stage_5_ckd")
    assert groups["Truncating"]["n"] == 3
    assert groups["Truncating"]["events"] == 1
    assert _final_survival(groups["Truncating"]) == pytest.approx(0.667, abs=1e-3)


@pytest.mark.asyncio
async def test_onset_with_only_an_ontology_class_is_unknown(
    async_client, db_session, admin_user
):
    """A stage such as "Adult onset" is not an age."""
    onset = {"ontologyClass": {"id": "HP:0003581", "label": "Adult onset"}}
    await publish(
        db_session,
        admin_user,
        [
            record(variant(FRAMESHIFT), features=[feature(CKD_5, onset=onset)]),
            _no_ckd(),
        ],
    )
    _, groups = await _survival(async_client, endpoint="stage_5_ckd")
    assert groups["Truncating"]["n"] == 1
    assert groups["Truncating"]["excluded_unknown_onset"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["stage_5_ckd", "any_ckd", "ckd_stage_3_plus"])
@pytest.mark.parametrize(
    "comparison", ["variant_type", "pathogenicity", "disease_subtype", "protein_domain"]
)
async def test_people_never_assessed_for_ckd_are_not_controls(
    async_client, db_session, admin_user, comparison, endpoint
):
    """Two events and eight people without any CKD statement: n is 2, not 10."""
    await publish(
        db_session,
        admin_user,
        [
            record(variant(MISSENSE), features=[feature(CKD_5, onset="P30Y")])
            for _ in range(2)
        ]
        + [
            record(variant(MISSENSE), features=[feature(RENAL_CYSTS)]) for _ in range(8)
        ],
    )
    body, _ = await _survival(async_client, comparison, endpoint)
    (group,) = body["groups"]
    assert (group["n"], group["events"]) == (2, 2)
    assert _final_survival(group) == 0


@pytest.mark.asyncio
async def test_never_assessed_excluded_at_last_encounter_too(
    async_client, db_session, admin_user
):
    """The disease-subtype comparison used to keep them for this endpoint."""
    await publish(
        db_session,
        admin_user,
        [
            record(variant(MISSENSE), features=[feature(CKD_5)]),
            record(variant(MISSENSE), features=[feature(RENAL_CYSTS)]),
        ],
    )
    for comparison in ("variant_type", "disease_subtype"):
        body, _ = await _survival(async_client, comparison, "current_age")
        assert [group["n"] for group in body["groups"]] == [1]


@pytest.mark.asyncio
async def test_one_event_per_person_at_the_earliest_onset(
    async_client, db_session, admin_user
):
    """Stage 3 at 20 and stage 5 at 30 is one event at 20."""
    await publish(
        db_session,
        admin_user,
        [
            record(
                variant(FRAMESHIFT),
                features=[
                    feature(CKD_5, onset="P30Y"),
                    feature(CKD_3, onset="P20Y"),
                ],
            ),
            _no_ckd(),
            _no_ckd(),
        ],
    )
    _, groups = await _survival(async_client)
    group = groups["Truncating"]
    assert (group["n"], group["events"]) == (3, 1)
    assert _final_survival(group) == pytest.approx(0.667, abs=1e-3)
    assert [p["time"] for p in group["survival_data"] if p["events"]] == [20.0]


@pytest.mark.asyncio
async def test_event_without_age_at_last_encounter_still_counts(
    async_client, db_session, admin_user
):
    """The time of an event is its onset; the current age is not needed for it."""
    await publish(
        db_session,
        admin_user,
        [
            record(
                variant(FRAMESHIFT), features=[feature(CKD_5, onset="P30Y")], age=None
            ),
            _no_ckd(age=None),
            _no_ckd(),
        ],
    )
    _, groups = await _survival(async_client)
    group = groups["Truncating"]
    assert (group["n"], group["events"]) == (2, 1)
    assert group["excluded_unknown_age"] == 1


@pytest.mark.asyncio
async def test_each_person_is_on_one_curve(async_client, db_session, admin_user):
    """Someone with several variants is counted once, in the most severe group."""
    ckd = [feature(CKD_5, onset="P30Y")]
    await publish(
        db_session,
        admin_user,
        [
            record(
                variant(MISSENSE),
                variant("c.700A>G|p.(Lys234Glu)", status="UNCERTAIN_SIGNIFICANCE"),
                features=ckd,
            ),
            record(variant(MISSENSE), variant(FRAMESHIFT), features=ckd),
            record(variant(FRAMESHIFT), cnv(), features=ckd),
            # A CNV plus an uncertain variant is not a "VUS" patient.
            record(
                cnv(),
                variant("c.700A>G|p.(Lys234Glu)", status="UNCERTAIN_SIGNIFICANCE"),
                features=ckd,
            ),
        ],
    )
    body, _ = await _survival(async_client, "pathogenicity")
    assert {g["name"]: g["n"] for g in body["groups"]} == {"P/LP": 2}
    body, _ = await _survival(async_client, "variant_type")
    assert {g["name"]: g["n"] for g in body["groups"]} == {
        "CNV": 2,
        "Truncating": 1,
        "Non-truncating": 1,
    }
    assert "CNV > Truncating > Non-truncating" in body["metadata"]["unit_of_analysis"]


@pytest.mark.asyncio
async def test_two_missense_variants_use_the_first_domain(
    async_client, db_session, admin_user
):
    """POU-S wins over POU-H for a person with a variant in each."""
    await publish(
        db_session,
        admin_user,
        [
            record(
                variant("c.700A>G|p.(Lys234Glu)"),
                variant("c.443C>T|p.(Ser148Leu)"),
                features=[feature(CKD_5, onset="P30Y")],
            )
        ],
    )
    body, _ = await _survival(async_client, "protein_domain")
    assert {g["name"]: g["n"] for g in body["groups"]} == {"POU-S": 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("comparison", ["variant_type", "pathogenicity"])
async def test_typed_curation_records_are_included(
    async_client, db_session, admin_user, comparison
):
    """The verdict of a typed record is in acmgPathogenicityClassification."""
    await publish(
        db_session,
        admin_user,
        [
            record(
                typed_variant("NM_000458.4:c.529C>T p.(Arg177Ter)"),
                features=[
                    feature(CKD_5, onset={"age": {"iso8601duration": f"P{20 + i}Y"}})
                ],
                age={"age": {"iso8601duration": "P40Y"}},
            )
            for i in range(5)
        ],
    )
    body, _ = await _survival(async_client, comparison, "stage_5_ckd")
    (group,) = body["groups"]
    assert (group["n"], group["events"]) == (5, 5)


@pytest.mark.asyncio
async def test_second_interpretation_counts(async_client, db_session, admin_user):
    """The verdict is read from the variant itself, not from the first one."""
    await publish(
        db_session,
        admin_user,
        [
            record(
                variant("c.700A>G|p.(Lys234Glu)", status="BENIGN"),
                variant(FRAMESHIFT),
                features=[feature(CKD_5, onset="P30Y")],
            )
        ],
    )
    for comparison in ("variant_type", "disease_subtype"):
        body, groups = await _survival(async_client, comparison)
        assert sum(g["n"] for g in body["groups"]) == 1
    _, groups = await _survival(async_client, "variant_type")
    assert set(groups) == {"Truncating"}


@pytest.mark.asyncio
async def test_synthetic_records_are_excluded(async_client, db_session, admin_user):
    """e2e- fixtures never reach a curve."""
    await publish(db_session, admin_user, [_no_ckd()], prefix="e2e-surv")
    body, _ = await _survival(async_client)
    assert body["groups"] == []


def _random_group(rng, n, scale):
    return [
        (float(rng.randint(1, scale)), rng.random() < 0.6)  # integer ages give ties
        for _ in range(n)
    ]


@pytest.mark.parametrize("seed", range(8))
def test_kaplan_meier_and_log_rank_match_scipy(seed):
    """Estimator and test agree with scipy on tied, censored data."""
    rng = random.Random(seed)
    first, second = _random_group(rng, 40, 60), _random_group(rng, 25, 40)

    def censored(data):
        return stats.CensoredData(
            uncensored=[t for t, event in data if event],
            right=[t for t, event in data if not event],
        )

    curve = {
        p["time"]: p["survival_probability"]
        for p in calculate_kaplan_meier(first)
        if p["time"] > 0
    }
    expected = stats.ecdf(censored(first)).sf
    for time, probability in zip(
        expected.quantiles, expected.probabilities, strict=True
    ):
        assert curve[time] == pytest.approx(probability, abs=1e-4)

    ours = calculate_log_rank_test(first, second)
    theirs = stats.logrank(censored(first), censored(second))
    assert ours["p_value"] == pytest.approx(theirs.pvalue, rel=1e-9)
    assert ours["statistic"] == pytest.approx(theirs.statistic**2, abs=1e-4)
