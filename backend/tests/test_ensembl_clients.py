"""Tests for the Ensembl client, VEP parsing and annotation storage.

The payloads are recordings, see ``tests/ensembl_responses.py``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text

from app.phenopackets.validation.variant_validator import VariantValidator
from app.phenopackets.validation.variant_validator.format_validators import (
    vcf_to_spdi,
)
from app.phenopackets.validation.variant_validator.vep_recoder import (
    flatten_recoder_result,
)
from app.variants.service import (
    VEPAPIError,
    VEPRateLimitError,
    _extract_gnomad_frequencies,
    _fetch_from_vep,
    _parse_vep_response,
    get_variant_annotations_batch,
)
from app.variants.service.ensembl import parse_retry_after, request_ensembl
from tests.ensembl_responses import recoder_response, vep_result

SNV = "17-37739439-C-T"
OTHER_SNV = "1-230710048-A-G"
CNV = "17-36459258-37832869-C-<DEL>"


def _response(body=None, status=200, headers=None):
    response = MagicMock(status_code=status, headers=headers or {})
    response.json.return_value = body
    return response


@pytest.fixture
def ensembl():
    """Return (mocked HTTP client, mocked sleep)."""
    with (
        patch("httpx.AsyncClient") as factory,
        patch("asyncio.sleep", new_callable=AsyncMock) as sleep,
    ):
        client = factory.return_value.__aenter__.return_value
        client.sleep = sleep
        yield client


# --- Retry-After ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "seconds"),
    [("40.0", 40), ("3", 3), ("-1", 0), ("soon", 60), ("inf", 60), (None, 60)],
)
def test_parse_retry_after(header, seconds):
    """Ensembl sends floats; ``int("40.0")`` aborted the variant sync."""
    headers = {} if header is None else {"Retry-After": header}
    assert parse_retry_after(headers) == seconds


@pytest.mark.asyncio
async def test_short_retry_after_is_waited_out(ensembl):
    """A pause within the limit is worth waiting for."""
    ensembl.get = AsyncMock(
        side_effect=[
            _response(status=429, headers={"Retry-After": "1.5"}),
            _response([]),
        ]
    )
    assert await request_ensembl("/x") == []
    ensembl.sleep.assert_awaited_once_with(1.5)


@pytest.mark.asyncio
async def test_long_retry_after_is_reported_at_once(ensembl):
    """A request must not hang for as long as the upstream asks."""
    ensembl.get = AsyncMock(
        return_value=_response(status=429, headers={"Retry-After": "3000.0"})
    )
    with pytest.raises(VEPRateLimitError) as caught:
        await request_ensembl("/x")
    assert caught.value.retry_after == 3000
    ensembl.sleep.assert_not_awaited()


# --- Response shapes ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("frequencies", (0.458, 0.4099)),  # HGMD and COSMIC entries come first
        ("hgvs_minus_strand", (0.458, 0.4099)),
        ("insertion", (0.3585, 0.3496)),
        ("splice_donor", (None, None)),
        ("deletion", (None, None)),
        ("deletion_cnv", (None, None)),
    ],
)
def test_gnomad_frequencies_of_recorded_results(name, expected):
    """The code read a flat ``gnomad_af`` that VEP never sends."""
    assert _extract_gnomad_frequencies(vep_result(name)) == expected


def test_gnomad_frequency_zero_and_genome_fallback():
    """Zero is a frequency, and genomes are used when exomes are missing."""
    result = {
        "allele_string": "C/T",
        "colocated_variants": [
            {"id": "rs1", "frequencies": {"T": {"gnomadg": 0, "gnomadg_nfe": 0}}}
        ],
    }
    assert _extract_gnomad_frequencies(result) == (0, 0)


def test_parse_matches_every_variant_kind():
    """Indels are trimmed by VEP, so only the echoed id identifies them."""
    results = [vep_result(n) for n in ("splice_donor", "deletion", "deletion_cnv")]
    parsed = _parse_vep_response(results, [CNV, SNV, "17-37686430-TC-T"])
    assert set(parsed) == {CNV, SNV, "17-37686430-TC-T"}
    assert parsed[SNV]["hgvsc"] == "ENST00000617811.5:c.544+1G>A"
    assert parsed[SNV]["cadd_score"] == 34
    assert parsed[CNV]["most_severe_consequence"] == "transcript_ablation"


def test_parse_uses_input_when_the_id_is_missing():
    """The id is in column 3 of VCF lines and last in structural lines."""
    results = [vep_result("splice_donor"), vep_result("deletion_cnv")]
    for result in results:
        del result["id"]
    assert set(_parse_vep_response(results, [SNV, CNV])) == {SNV, CNV}


def test_parse_ignores_results_nobody_asked_for():
    """An unknown multi-allelic result raised or was stored under a new id."""
    unknown = {
        "seq_region_name": "1",
        "start": 5,
        "allele_string": "A/C/G",
        "most_severe_consequence": "intergenic_variant",
    }
    assert _parse_vep_response([unknown], [SNV]) == {}


def test_recoder_result_with_several_alleles_is_merged():
    """Recorded rs56116432: two alleles, each also on a patch sequence."""
    record = flatten_recoder_result(recoder_response("rs56116432")[0])
    assert record["id"] == ["rs56116432"]
    assert "NC_000009.12:g.133256042C>A" in record["hgvsg"]
    assert "NC_000009.12:g.133256042C>T" in record["hgvsg"]
    assert record["vcf_string"] == "9-133256042-C-A"
    assert set(record["alleles"]) == {"A", "T"}


def test_recoder_result_with_warnings_only_is_unknown():
    """Unknown ids come back as an entry with nothing but warnings."""
    assert flatten_recoder_result({"warnings": ["No variant found"]}) is None


def test_vcf_to_spdi():
    """SPDI counts from 0 and names the RefSeq sequence."""
    assert vcf_to_spdi("chr17-37739439-C-T") == "NC_000017.11:37739438:C:T"
    assert vcf_to_spdi("X-100-CA-C") == "NC_000023.11:99:CA:C"
    assert vcf_to_spdi("17-0-A-G") is None
    assert vcf_to_spdi("55-10-A-G") is None


# --- Single variant client ----------------------------------------------------------


@pytest.mark.asyncio
async def test_rsid_uses_the_id_endpoint(ensembl):
    """The HGVS endpoint answers 400 for the documented rsID input."""
    chromosome, patch_sequence = vep_result("rsid")
    ensembl.get = AsyncMock(return_value=_response([patch_sequence, chromosome]))
    result = await VariantValidator().annotate_variant_with_vep("rs56116432")
    assert ensembl.get.call_args.args[0].endswith("/vep/human/id/rs56116432")
    assert result["seq_region_name"] == "9"


@pytest.mark.asyncio
async def test_empty_vep_answer_means_unknown_variant(ensembl):
    """VEP drops lines that it cannot parse and still answers 200."""
    ensembl.post = AsyncMock(return_value=_response([]))
    assert await VariantValidator().annotate_variant_with_vep(SNV) is None


@pytest.mark.asyncio
async def test_validate_shares_cache_with_annotate(ensembl):
    """Validating used to skip both the cache and the rate limiter."""
    ensembl.get = AsyncMock(return_value=_response([vep_result("splice_donor")]))
    validator = VariantValidator()
    for _ in range(3):
        valid, _, _ = await validator.validate_variant_with_vep(
            "NM_000458.4:c.544+1G>A"
        )
        assert valid
    assert ensembl.get.await_count == 1


@pytest.mark.asyncio
async def test_batch_recode_sends_one_request_for_all_formats(ensembl):
    """VCF ids go along as SPDI; two names of one variant share an entry."""
    names = ["rs1568670479", SNV, "NM_000458.4:c.544+1G>A", "rs9"]
    ensembl.post = AsyncMock(
        side_effect=[_response(recoder_response("rs1568670479")), _response(status=400)]
    )
    results = await VariantValidator().recode_variants_batch(names)
    assert ensembl.post.call_args_list[0].kwargs["json"] == {
        "ids": [
            "rs1568670479",
            "NC_000017.11:37739438:C:T",
            "NM_000458.4:c.544+1G>A",
            "rs9",
        ]
    }
    assert ensembl.post.call_args_list[1].kwargs["json"] == {"ids": ["rs9"]}
    assert results["rs9"] is None
    for name in names[:3]:
        assert results[name]["vcf_string"] == SNV


# --- Batch annotation and storage -----------------------------------------------------


def _vep_server(*results, down_for=()):
    """Return a POST mock that answers like VEP, one input format per request."""
    by_id = {result["id"]: result for result in results}

    async def post(url, *, json, **kwargs):
        ids = [line.split()[2 if line.count(".") else -1] for line in json["variants"]]
        assert len({vid.endswith(">") for vid in ids}) == 1, "mixed input formats"
        if set(ids) & set(down_for):
            return _response(status=503)
        return _response([by_id[vid] for vid in ids if vid in by_id])

    return AsyncMock(side_effect=post)


async def _stored(db):
    rows = await db.execute(text("SELECT * FROM variant_annotations"))
    return {row.variant_id: row for row in rows}


@pytest.mark.asyncio
async def test_sequence_and_structural_variants_go_separately(ensembl):
    """VEP silently drops lines whose format differs from the first line."""
    ensembl.post = _vep_server(vep_result("splice_donor"), vep_result("deletion_cnv"))
    assert set(await _fetch_from_vep([CNV, SNV])) == {CNV, SNV}


@pytest.mark.asyncio
async def test_scores_of_zero_survive_storage(ensembl, db_session):
    """SIFT 0 is the most deleterious score; it came back as None."""
    result = vep_result("splice_donor")
    for consequence in result["transcript_consequences"]:
        consequence.update(sift_score=0, polyphen_score=0, cadd_phred=0)
    result["colocated_variants"] = [
        {"id": "rs1", "frequencies": {"T": {"gnomade": 0, "gnomade_nfe": 0}}}
    ]
    ensembl.post = _vep_server(result)
    await get_variant_annotations_batch([SNV], db_session)
    annotation = (await get_variant_annotations_batch([SNV], db_session))[SNV]
    assert ensembl.post.await_count == 1
    for field in (
        "sift_score",
        "polyphen_score",
        "cadd_score",
        "gnomad_af",
        "gnomad_af_nfe",
    ):
        assert annotation[field] == 0, field


@pytest.mark.asyncio
async def test_row_that_the_database_rejects_does_not_stop_the_others(
    ensembl, db_session
):
    """One failed insert made every later variant of the run fail."""
    bad = vep_result("frequencies")
    bad["transcript_consequences"][-1]["impact"] = "UNHEARD_OF"
    for consequence in bad["transcript_consequences"]:
        consequence["impact"] = "UNHEARD_OF"
    ensembl.post = _vep_server(bad, vep_result("splice_donor"))
    results = await get_variant_annotations_batch([OTHER_SNV, SNV], db_session)
    assert results[OTHER_SNV] is None
    assert results[SNV]["gene_symbol"] == "HNF1B"
    assert set(await _stored(db_session)) == {SNV}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "damage",
    [
        lambda result: "not an object",
        lambda result: result | {"transcript_consequences": [None]},
        lambda result: result | {"colocated_variants": [{"frequencies": ["x"]}]},
        lambda result: {k: result[k] for k in ("id", "input")},
        lambda result: result | {"most_severe_consequence": None},
        lambda result: {
            k: v for k, v in result.items() if k != "transcript_consequences"
        },
    ],
)
async def test_unusable_item_fails_only_itself(ensembl, db_session, damage):
    """It must neither end the batch nor replace the stored annotation."""
    good, other = vep_result("splice_donor"), vep_result("frequencies")
    ensembl.post = _vep_server(good, other)
    await get_variant_annotations_batch([SNV, OTHER_SNV], db_session)

    ensembl.post = AsyncMock(return_value=_response([damage(good), other]))
    results = await get_variant_annotations_batch(
        [SNV, OTHER_SNV], db_session, fetched_by="second", force=True
    )
    assert results[SNV] is None
    assert results[OTHER_SNV] is not None
    stored = await _stored(db_session)
    assert stored[SNV].fetched_by != "second"
    assert stored[SNV].most_severe_consequence == "splice_donor_variant"
    assert stored[OTHER_SNV].fetched_by == "second"


@pytest.mark.asyncio
async def test_interactive_annotation_refuses_an_incomplete_result(ensembl):
    """It would otherwise be cached for a day."""
    ensembl.get = AsyncMock(return_value=_response([{"id": "x"}, "y"]))
    with pytest.raises(VEPAPIError):
        await VariantValidator().annotate_variant_with_vep("NM_000458.4:c.544+1G>A")


@pytest.mark.asyncio
async def test_long_indels_can_be_stored(ensembl, db_session):
    """Ids over 100 characters never fitted into the column."""
    long_id = f"17-37739439-C-C{'A' * 150}"
    result = vep_result("splice_donor") | {"id": long_id}
    ensembl.post = _vep_server(result)
    await get_variant_annotations_batch([long_id], db_session)
    assert set(await _stored(db_session)) == {long_id}


@pytest.mark.asyncio
async def test_outage_for_one_batch_keeps_the_other_and_old_data(ensembl, db_session):
    """Force refetches; what cannot be refetched stays as it was."""
    ensembl.post = _vep_server(vep_result("splice_donor"), vep_result("deletion_cnv"))
    await get_variant_annotations_batch([SNV, CNV], db_session, fetched_by="first")

    ensembl.post = _vep_server(vep_result("splice_donor"), down_for=[CNV])
    results = await get_variant_annotations_batch(
        [SNV, CNV], db_session, fetched_by="second", force=True
    )

    assert results[SNV] is not None
    assert results[CNV] is None
    stored = await _stored(db_session)
    assert stored[SNV].fetched_by == "second"
    assert stored[CNV].fetched_by == "first"
    assert stored[CNV].annotation


@pytest.mark.asyncio
async def test_batch_waits_once_for_the_hourly_quota(ensembl, db_session):
    """A pause beyond the limit is cut short; the rest is left for later."""
    ensembl.post = AsyncMock(
        return_value=_response(status=429, headers={"Retry-After": "2000.0"})
    )
    results = await get_variant_annotations_batch([SNV], db_session)
    assert results == {SNV: None}
    ensembl.sleep.assert_awaited_once_with(60.0)


@pytest.mark.asyncio
async def test_no_transaction_is_open_during_the_vep_call(ensembl, db_session):
    """The connection went to waste for up to minutes per batch."""
    open_transactions = []
    answer = _vep_server(vep_result("splice_donor"))

    async def post(*args, **kwargs):
        open_transactions.append(db_session.in_transaction())
        return await answer(*args, **kwargs)

    ensembl.post = AsyncMock(side_effect=post)
    await get_variant_annotations_batch([SNV], db_session)
    assert open_transactions == [False]


@pytest.mark.asyncio
async def test_error_object_is_an_outage(ensembl):
    """HTTP 200 with an error object is not an empty result."""
    ensembl.post = AsyncMock(return_value=_response({"error": "overloaded"}))
    with pytest.raises(VEPAPIError):
        await _fetch_from_vep([SNV])
