"""HNF1B reference coordinates, the gene sync, and the region endpoint."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select, text

from app.reference.models import Exon, Gene, Transcript
from app.reference.service import (
    HNF1B_EXONS,
    constants,
    ensembl_sync,
    get_gene_by_symbol,
    get_or_create_grch38_genome,
    initialize_reference_data,
    sync_chr17q12_genes,
)

_MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "alembic/versions/a5c0d1e2f302_correct_hnf1b_grch38_coordinates.py"
)
# What the importer used to seed.
_OLD_EXONS = [
    (36098063, 36098372),
    (36099035, 36099371),
    (36102283, 36102437),
    (36103407, 36103619),
    (36104458, 36104588),
    (36105361, 36105505),
    (36106626, 36106784),
    (36108060, 36108311),
    (36111731, 36112306),
]


@pytest.fixture(autouse=True)
async def clean_reference_tables(db_session):
    """Start and end without reference rows; conftest does not clear them."""

    async def clear():
        await db_session.rollback()
        await db_session.execute(text("TRUNCATE reference_genomes CASCADE"))
        await db_session.commit()

    await clear()
    yield
    await clear()


def _coding_length() -> int:
    return sum(
        max(
            0,
            min(e["end"], constants.HNF1B_CDS_END)
            - max(e["start"], constants.HNF1B_CDS_START)
            + 1,
        )
        for e in HNF1B_EXONS
    )


def test_exons_describe_the_known_protein():
    """The exons must code for 557 amino acids and a stop codon."""
    assert _coding_length() == (557 + 1) * 3
    starts = [e["start"] for e in HNF1B_EXONS]
    assert starts == sorted(starts, reverse=True), "minus strand: exon 1 is highest"
    assert HNF1B_EXONS[0]["end"] == constants.HNF1B_END
    assert HNF1B_EXONS[-1]["start"] == constants.HNF1B_START


def test_migration_and_importer_agree():
    """A migrated and a freshly seeded database hold the same coordinates."""
    migration = _load_migration()
    assert list(migration._EXONS) == [
        (e["number"], e["start"], e["end"]) for e in HNF1B_EXONS
    ]
    assert (migration._START, migration._END) == (
        constants.HNF1B_START,
        constants.HNF1B_END,
    )
    assert (migration._CDS_START, migration._CDS_END) == (
        constants.HNF1B_CDS_START,
        constants.HNF1B_CDS_END,
    )


def _load_migration():
    spec = importlib.util.spec_from_file_location("hnf1b_coordinates", _MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run_upgrade(db):
    def run(session):
        context = MigrationContext.configure(session.connection())
        with Operations.context(context):
            _load_migration().upgrade()

    await db.run_sync(run)


async def _seed(db) -> tuple[Gene, Transcript]:
    result = await initialize_reference_data(db)
    assert result.errors == 0
    genome, _ = await get_or_create_grch38_genome(db)
    gene = await get_gene_by_symbol(db, "HNF1B", genome.id)
    transcript = (
        await db.execute(
            select(Transcript).where(Transcript.transcript_id == "NM_000458.4")
        )
    ).scalar_one()
    return gene, transcript


async def _exons(db, transcript_id):
    rows = await db.execute(
        select(Exon.exon_number, Exon.start, Exon.end)
        .where(Exon.transcript_id == transcript_id)
        .order_by(Exon.exon_number)
    )
    return [tuple(row) for row in rows]


@pytest.mark.asyncio
async def test_migration_repairs_seeded_rows_and_nothing_else(db_session):
    """Old rows get the right values; another transcript keeps its own."""
    gene, transcript = await _seed(db_session)
    gene.start, gene.end = 36098063, 36112306
    transcript.cds_start, transcript.cds_end = 36098301, 36111805
    transcript.protein_id = "NP_000449.3"
    other = Transcript(
        transcript_id="NM_TEST.1",
        protein_id="NP_TEST.1",
        cds_start=36098301,
        cds_end=36111805,
        exon_count=1,
        gene_id=gene.id,
        source="RefSeq",
    )
    db_session.add(other)
    await db_session.flush()
    for number, (start, end) in enumerate(_OLD_EXONS, 1):
        await db_session.execute(
            text(
                'UPDATE exons SET start = :s, "end" = :e '
                "WHERE transcript_id = :t AND exon_number = :n"
            ),
            {"s": start, "e": end, "t": transcript.id, "n": number},
        )
    db_session.add(
        Exon(
            exon_number=1,
            chromosome="17",
            start=36098063,
            end=36098372,
            strand="-",
            transcript_id=other.id,
            source="NCBI RefSeq",
        )
    )
    await db_session.commit()

    await _run_upgrade(db_session)
    await _run_upgrade(db_session)

    for row in (gene, transcript, other):
        await db_session.refresh(row)
    assert (gene.start, gene.end) == (37686431, 37745059)
    assert (transcript.cds_start, transcript.cds_end) == (37687372, 37744884)
    assert transcript.protein_id == "NP_000449.1"
    assert await _exons(db_session, transcript.id) == [
        (e["number"], e["start"], e["end"]) for e in HNF1B_EXONS
    ]
    assert (other.cds_start, other.protein_id) == (36098301, "NP_TEST.1")
    assert await _exons(db_session, other.id) == [(1, 36098063, 36098372)]


def _features():
    return [
        {
            "id": "ENSG00000275410",
            "external_name": "HNF1B",
            "description": "HNF1 homeobox B",
            "biotype": "protein_coding",
            "start": 37686431,
            "end": 37745059,
            "strand": -1,
            "version": 6,
        },
        {
            "id": "ENSG00000999999",
            "external_name": None,
            "description": None,
            "biotype": "lncRNA",
            "start": 37000000,
            "end": 37000100,
            "strand": 1,
            "version": 1,
        },
    ]


@pytest.mark.asyncio
async def test_gene_sync_fetches_outside_a_transaction(db_session, monkeypatch):
    """The network call holds no connection, and curated gene data survives."""
    await _seed(db_session)
    await db_session.commit()

    async def fetch(region):
        assert not db_session.in_transaction()
        return _features()

    monkeypatch.setattr(ensembl_sync, "fetch_genes_from_ensembl", fetch)
    result = await sync_chr17q12_genes(db_session)
    assert (result.imported, result.updated, result.errors) == (1, 1, 0)
    genome, _ = await get_or_create_grch38_genome(db_session)
    gene = await get_gene_by_symbol(db_session, "HNF1B", genome.id)
    assert gene.extra_data["aliases"] == ["TCF2", "MODY5"]
    assert gene.extra_data["biotype"] == "protein_coding"
    unnamed = await get_gene_by_symbol(db_session, "ENSG00000999999", genome.id)
    assert unnamed.name == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [httpx.ConnectError("down"), []])
async def test_gene_sync_reports_an_outage(db_session, monkeypatch, answer):
    """No or an empty answer is an error, and stored genes stay."""
    await _seed(db_session)

    async def fetch(region):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(ensembl_sync, "fetch_genes_from_ensembl", fetch)
    result = await sync_chr17q12_genes(db_session)
    assert result.errors == 1
    genome, _ = await get_or_create_grch38_genome(db_session)
    assert await get_gene_by_symbol(db_session, "HNF1B", genome.id) is not None


def _gene(number, **changes):
    return {
        "id": f"ENSG{number:011}",
        "external_name": f"GENE{number}",
        "description": f"Gene {number}",
        "biotype": "protein_coding",
        "start": 37000000 + number,
        "end": 37000100 + number,
        "strand": 1,
        "version": 1,
    } | changes


async def _sync_genes(db, monkeypatch, features):
    async def fetch(region):
        return features

    monkeypatch.setattr(ensembl_sync, "fetch_genes_from_ensembl", fetch)
    return await sync_chr17q12_genes(db)


@pytest.mark.asyncio
async def test_bad_gene_fails_only_itself(db_session, monkeypatch):
    """Null coordinates or a rejected value once undid the whole sync."""
    await _sync_genes(db_session, monkeypatch, [_gene(1), _gene(2), _gene(3)])
    result = await _sync_genes(
        db_session,
        monkeypatch,
        [
            _gene(1, start=None),
            "not an object",
            _gene(2, external_name="X" * 60),
            _gene(3, description=None, version=2),
        ],
    )
    assert (result.updated, result.skipped, result.errors) == (1, 1, 2)
    rows = await db_session.execute(select(Gene.symbol, Gene.start, Gene.name))
    assert sorted(tuple(row) for row in rows) == [
        ("GENE1", 37000001, "Gene 1"),
        ("GENE2", 37000002, "Gene 2"),
        ("GENE3", 37000003, "Gene 3"),
    ]


@pytest.mark.asyncio
async def test_much_shorter_gene_list_is_refused(db_session, monkeypatch):
    """A truncated answer is reported instead of counted as a complete sync."""
    await _sync_genes(db_session, monkeypatch, [_gene(n) for n in range(10)])
    result = await _sync_genes(
        db_session, monkeypatch, [_gene(n, description="New") for n in range(4)]
    )
    assert (result.updated, result.errors) == (0, 1)
    names = (await db_session.scalars(select(Gene.name))).all()
    assert len(names) == 10 and "New" not in names


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "region",
    [
        "17:0-99999999999",
        "17:0-100",
        "17:-5-100",
        "17:200-100",
        "17:1-1_000",
        "99999999999999999999:1-2",
        "17",
        "a:b:c",
    ],
)
async def test_region_rejects_invalid_ranges(async_client, region):
    """An impossible region is a client error, not a database error."""
    response = await async_client.get(f"/api/v2/reference/regions/{region}")
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_only_answers_with_data_are_cached(async_client, db_session):
    """An empty answer must not hide the data for a day once it is imported."""
    await _seed(db_session)
    empty = "no-cache"
    cached = "public, max-age=86400"
    for path, expected in (
        ("regions/21:1-2", empty),
        ("genes/UNKNOWN/domains", empty),
        ("genes?symbol=UNKNOWN", empty),
        ("regions/17:37700000-37710000", cached),
        ("genes/HNF1B/domains", cached),
        ("genes?symbol=HNF1B", cached),
    ):
        response = await async_client.get(f"/api/v2/reference/{path}")
        assert response.status_code == 200
        assert response.headers["cache-control"] == expected, path


@pytest.mark.asyncio
async def test_region_accepts_a_chr_prefix(async_client, db_session):
    """Users copy regions from genome browsers with the prefix."""
    await _seed(db_session)
    response = await async_client.get(
        "/api/v2/reference/regions/chr17:37700000-37710000"
    )
    assert "HNF1B" in [gene["symbol"] for gene in response.json()["genes"]]
