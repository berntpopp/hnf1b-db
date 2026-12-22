"""The all-variants listing: aggregation, filters, paging and search."""

from __future__ import annotations

import pytest

from app.core.cache import cache
from app.phenopackets.routers.aggregations import all_variants
from tests.analytics_seed import cnv, publish, record, variant

PATH = "/api/v2/phenopackets/aggregate/all-variants"
VUS = "UNCERTAIN_SIGNIFICANCE"


async def _list(client, *, number=1, size=100, **params):
    cache.clear_fallback()  # the endpoint allows five requests per second
    params |= {"page[number]": number, "page[size]": size}
    response = await client.get(PATH, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    return body["data"], body["meta"]["page"]["totalRecords"]


@pytest.mark.asyncio
async def test_disagreeing_reports_show_the_most_severe_class(
    async_client, db_session, admin_user
):
    """Ten P reports and one VUS: PATHOGENIC, eleven carriers, flagged."""
    disputed = "c.494G>A|p.(Arg165His)"
    await publish(
        db_session,
        admin_user,
        [record(variant(disputed)) for _ in range(10)]
        + [
            record(variant(disputed, status=VUS)),
            record(variant("c.443C>T|p.(Ser148Leu)")),
        ],
    )
    rows, _ = await _list(async_client)
    assert [
        (r["pathogenicity"], r["classification_conflict"], r["phenopacket_count"])
        for r in rows
    ] == [("PATHOGENIC", True, 11), ("PATHOGENIC", False, 1)]

    # The filter agrees with the class shown and does not change the count.
    rows, total = await _list(async_client, classification="PATHOGENIC")
    assert total == 2
    assert rows[0]["phenopacket_count"] == 11
    assert (await _list(async_client, classification=VUS)) == ([], 0)

    response = await async_client.get(
        "/api/v2/phenopackets/aggregate/variant-pathogenicity",
        params={"count_mode": "unique"},
    )
    assert [(r["label"], r["count"]) for r in response.json()] == [("PATHOGENIC", 2)]


@pytest.mark.asyncio
async def test_acmg_class_of_typed_records_is_used(
    async_client, db_session, admin_user
):
    """InterpretationStatus of a typed record is CAUSATIVE, not a class."""
    gi = variant("c.494G>A|p.(Arg165His)", status="CAUSATIVE")
    gi["variantInterpretation"]["acmgPathogenicityClassification"] = "LIKELY_PATHOGENIC"
    await publish(db_session, admin_user, [record(gi)])
    rows, total = await _list(async_client, classification="LIKELY_PATHOGENIC")
    assert (total, rows[0]["pathogenicity"]) == (1, "LIKELY_PATHOGENIC")
    for mode in ("all", "unique"):
        response = await async_client.get(
            "/api/v2/phenopackets/aggregate/variant-pathogenicity",
            params={"count_mode": mode},
        )
        assert [r["label"] for r in response.json()] == ["LIKELY_PATHOGENIC"]


@pytest.mark.asyncio
async def test_domain_filter_uses_the_reference_boundaries(
    async_client, db_session, admin_user
):
    """POU-S is 90-173; Ser36 used to match because the range began at 8."""
    await publish(
        db_session,
        admin_user,
        [
            record(variant(f"|p.({change})"))
            for change in ("Ser36Phe", "Lys89Asn", "Arg90Cys", "Arg173Cys", "Arg174Cys")
        ],
    )
    rows, total = await _list(async_client, domain="POU-Specific Domain")
    assert total == 2
    assert {r["protein"] for r in rows} == {
        "NP_000449.1:p.(Arg90Cys)",
        "NP_000449.1:p.(Arg173Cys)",
    }


@pytest.mark.asyncio
async def test_page_past_the_end_reports_the_true_total(
    async_client, db_session, admin_user
):
    """An empty page is not an empty result."""
    await publish(
        db_session,
        admin_user,
        [record(variant(f"c.{i}A>G|")) for i in range(100, 103)],
    )
    assert await _list(async_client, number=5, size=2) == ([], 3)
    rows, total = await _list(async_client, number=2, size=2)
    assert (len(rows), total) == (1, 3)


@pytest.mark.asyncio
async def test_absurd_page_number_is_rejected(async_client):
    """The offset must not overflow bigint and surface as a 500."""
    response = await async_client.get(PATH, params={"page[number]": 10**18})
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_like_wildcards_are_literal(async_client, db_session, admin_user):
    """The underscore of an HGVS range is not "any character"."""
    await publish(
        db_session,
        admin_user,
        [record(variant("c.544_546del|")), record(variant("c.544T546del|"))],
    )
    rows, total = await _list(async_client, query="544_546")
    assert total == 1
    assert rows[0]["transcript"] == "NM_000458.4:c.544_546del"


@pytest.mark.asyncio
async def test_new_consequences_are_filterable(async_client, db_session, admin_user):
    """Every label the listing shows for an SNV can be used as a filter."""
    expected = {
        "5' UTR Variant": "c.-150C>T|",
        "3' UTR Variant": "c.*12A>G|",
        "Start Lost": "c.1A>G|p.(Met1Val)",
        "Stop Lost": "c.1673A>G|p.(Ter558Trpext*20)",
    }
    await publish(
        db_session, admin_user, [record(variant(n)) for n in expected.values()]
    )
    for consequence in expected:
        rows, total = await _list(async_client, consequence=consequence)
        assert total == 1
        assert rows[0]["molecular_consequence"] == consequence


@pytest.mark.asyncio
async def test_variant_types_share_the_cnv_threshold(
    async_client, db_session, admin_user
):
    """60 kb is a copy-number variant in every view (the chart used 0.1 Mb)."""
    await publish(
        db_session, admin_user, [record(cnv(length=60_000)), record(cnv(length=4_000))]
    )
    for mode in ("all", "unique"):
        response = await async_client.get(
            "/api/v2/phenopackets/aggregate/variant-types", params={"count_mode": mode}
        )
        assert {r["label"]: r["count"] for r in response.json()} == {
            "Copy Number Loss": 1,
            "Deletion": 1,
        }


@pytest.mark.asyncio
async def test_audit_log_names_the_user_by_id(
    async_client, admin_user, admin_headers, monkeypatch
):
    """Logs identify the account without holding its email address."""
    logged: dict = {}
    monkeypatch.setattr(all_variants, "log_variant_search", logged.update)
    cache.clear_fallback()
    response = await async_client.get(PATH, headers=admin_headers)
    assert response.status_code == 200
    assert logged["user_id"] == str(admin_user.id)
