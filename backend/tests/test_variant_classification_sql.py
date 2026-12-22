"""The shared CNV / Truncating / Non-truncating classifier, run in PostgreSQL."""

from __future__ import annotations

import json

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.phenopackets.molecular_consequence import compute_molecular_consequence
from app.phenopackets.routers.aggregations.sql_fragments import (
    is_missense_sql,
    variant_class_sql,
    variant_facts_sql,
)
from tests.analytics_seed import cnv, typed_variant, variant

T, NT, CNV = "Truncating", "Non-truncating", "CNV"


async def _classify(db_session, gi: dict) -> tuple[str, bool]:
    row = (
        await db_session.execute(
            text(
                f"SELECT {variant_class_sql('vf')}, {is_missense_sql('vf')} "
                "FROM (SELECT CAST(:gi AS jsonb) AS gi) source CROSS JOIN "
                + variant_facts_sql(
                    "gi->'variantInterpretation'->'variationDescriptor'"
                )
                + " vf"
            ),
            {"gi": json.dumps(gi)},
        )
    ).one()
    return row[0], bool(row[1])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("notation", "expected", "missense"),
    [
        ("c.494G>A|p.(Arg165His)", NT, True),
        ("c.443C>T|p.(Ser148Leu)", NT, True),
        ("c.434T>C|p.(Met145Thr)", NT, True),  # not Met1
        ("|p.R165H", NT, True),
        ("c.529C>T|p.(Arg177Ter)", T, False),
        ("c.529C>T|p.(Arg177*)", T, False),
        ("|p.R177X", T, False),
        ("c.443C>T|p.(Ser148LeufsTer5)", T, False),
        ("c.443delC|p.Ser148fs", T, False),
        ("c.1A>G|p.(Met1Val)", T, False),
        ("c.3G>A|p.(Met1?)", T, False),
        ("c.2T>C|", T, False),
        ("c.2T>C|p.0?", T, False),
        ("c.1673A>G|p.(Ter558Trpext*20)", NT, False),
        ("c.1674G>T|p.(*558Tyrext*?)", NT, False),
        ("c.495C>T|p.(Arg165=)", NT, False),
        ("c.495C>T|p.(Arg165Arg)", NT, False),
        ("c.1674G>A|p.(Ter558=)", NT, False),
        ("c.443_445del|p.(Ser148del)", NT, False),
        # splice window: +1..+6 and -1..-3, whole offsets only
        ("c.544+1G>T|", T, False),
        ("c.544+6G>T|", T, False),
        ("c.544+1G>T|p.?", T, False),
        ("c.545-3C>G|", T, False),
        ("c.544+120A>G|", NT, False),
        ("c.544+66A>G|", NT, False),
        ("c.1046-15C>T|", NT, False),
        ("c.1046-31C>T|", NT, False),
        ("c.540_544+3del|", T, False),
        ("c.545-20_550del|", T, False),
        # untranslated regions
        ("c.-150C>T|", NT, False),
        ("c.-1G>A|", NT, False),
        ("c.*12A>G|", NT, False),
        # exonic indels without protein notation follow the reading frame
        ("c.443del|", T, False),
        ("c.443_445del|", NT, False),
        ("c.443_444insA|", T, False),
        ("c.443_444delinsA|", T, False),
        ("c.443_445dup|", NT, False),
        ("c.443C>T|", NT, False),
    ],
)
async def test_hgvs_classification(db_session, notation, expected, missense):
    """HGVS alone gives the same class whatever VEP says about the variant."""
    assert await _classify(db_session, variant(notation)) == (expected, missense)
    for impact in ("HIGH", "MODERATE", "LOW", "MODIFIER"):
        if notation == "c.443C>T|":
            continue  # a bare substitution is the case VEP does decide, see below
        assert await _classify(db_session, variant(notation, impact=impact)) == (
            expected,
            missense,
        ), impact


@pytest.mark.asyncio
async def test_vep_decides_when_notation_is_silent(db_session):
    """A c. substitution without protein notation can still be a stop gain."""
    assert (await _classify(db_session, variant("c.529C>T|", impact="HIGH")))[0] == T
    assert (await _classify(db_session, variant("c.529C>T|", impact="LOW")))[0] == NT


@pytest.mark.asyncio
async def test_annotation_table_takes_precedence_over_extension(db_session):
    """variant_annotations wins over the extension stored in the document."""
    await db_session.execute(
        text(
            "INSERT INTO variant_annotations "
            "(variant_id, impact, most_severe_consequence, annotation) "
            "VALUES ('17-37739000-C-T', 'HIGH', 'stop_gained', '{}'::jsonb)"
        )
    )
    gi = variant("c.529C>T|", vcf="chr17:37739000:C:T", impact="LOW")
    assert (await _classify(db_session, gi))[0] == T
    await db_session.rollback()


@pytest.mark.asyncio
async def test_structural_variants(db_session):
    """Deletions and duplications are CNVs from 50 kb, truncating below."""
    assert (await _classify(db_session, cnv()))[0] == CNV
    assert (await _classify(db_session, cnv("DUP")))[0] == CNV
    assert (await _classify(db_session, cnv(length=3_000)))[0] == T
    # The stated length wins over the breakpoints in the id.
    gi = cnv(length=1_000_000)
    descriptor = gi["variantInterpretation"]["variationDescriptor"]
    descriptor["extensions"] = [{"name": "coordinates", "value": {"length": 900}}]
    assert (await _classify(db_session, gi))[0] == T


@pytest.mark.asyncio
async def test_typed_projection_shape(db_session):
    """Typed ledger documents carry their notation only as VRS text."""
    assert await _classify(db_session, typed_variant("NM_000458.4:c.494G>A")) == (
        NT,
        False,
    )
    assert await _classify(db_session, typed_variant("NP_000449.1:p.(Arg165His)")) == (
        NT,
        True,
    )
    assert (
        await _classify(
            db_session, typed_variant("NM_000458.4:c.529C>T (p.(Arg177Ter))")
        )
    )[0] == T


@pytest_asyncio.fixture
async def regex_match(db_session):
    """Return a function matching a pattern in PostgreSQL."""

    async def match(value: str, pattern: str) -> bool:
        return bool(
            (
                await db_session.execute(
                    text("SELECT CAST(:v AS text) ~ CAST(:p AS text)"),
                    {"v": value, "p": pattern},
                )
            ).scalar()
        )

    return match


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("transcript", "protein", "expected"),
    [
        ("NM_000458.4:c.544+1G>T", None, "Splice Donor"),
        ("NM_000458.4:c.1654-2A>T", None, "Splice Acceptor"),
        ("NM_000458.4:c.1046-15C>T", None, "Intronic Variant"),
        ("NM_000458.4:c.544+120A>G", None, "Intronic Variant"),
        ("NM_000458.4:c.-150C>T", None, "5' UTR Variant"),
        ("NM_000458.4:c.*12A>G", None, "3' UTR Variant"),
        ("NM_000458.4:c.1A>G", "NP_000449.1:p.(Met1Val)", "Start Lost"),
        ("NM_000458.4:c.434T>C", "NP_000449.1:p.(Met145Thr)", "Missense"),
        ("NM_000458.4:c.1673A>G", "NP_000449.1:p.(Ter558Trpext*20)", "Stop Lost"),
        ("NM_000458.4:c.495C>T", "NP_000449.1:p.(Arg165Arg)", "Synonymous"),
        ("NM_000458.4:c.495C>T", "NP_000449.1:p.(Arg165=)", "Synonymous"),
        ("NM_000458.4:c.443del", "NP_000449.1:p.(Ser148fs)", "Frameshift"),
        ("NM_000458.4:c.529C>T", "NP_000449.1:p.(Arg177Ter)", "Nonsense"),
        ("NM_000458.4:c.443_445del", "NP_000449.1:p.(Ser148del)", "In-frame Deletion"),
        ("NM_000458.4:c.443C>T", None, "Coding Sequence Variant"),
        (None, None, None),
    ],
)
async def test_molecular_consequence_labels(transcript, protein, expected):
    """The consequence shown in tables follows the same notation rules."""
    assert compute_molecular_consequence(transcript, protein) == expected


@pytest.mark.asyncio
async def test_hgvs_patterns_agree_between_python_and_postgres(regex_match):
    """The patterns are written once and must mean the same in both engines."""
    import re

    from app.phenopackets import molecular_consequence as mc

    values = [
        "c.544+1G>T", "c.544+120A>G", "c.1046-15C>T", "c.545-3C>G", "c.-150C>T",
        "c.*12A>G", "c.1A>G", "c.540_544+3del", "c.545-20_550del", "c.10+5_10+9del",
        "p.Arg165Arg", "p.Arg165His", "p.R165R", "p.R165H", "p.Met1Val", "p.Met1?",
        "p.Met145Thr", "p.Ter558Trpext*20", "p.Arg177Ter", "p.R177X", "p.Arg165=",
        "p.Ser148fs", "p.Ser148del", "p.?",
    ]  # fmt: skip
    patterns = {
        name: value for name, value in vars(mc).items() if name.startswith("HGVS_")
    }
    assert len(patterns) >= 14
    for name, pattern in patterns.items():
        for value in values:
            assert await regex_match(value, pattern) == bool(
                re.search(pattern, value)
            ), (name, value)
