"""Source variant cells become one computed, closed GA4GH descriptor."""

import pytest

from app.ontology.conformance import check_label
from app.phenopackets.validation.variant_validator import VariantValidator
from migration.phenopackets.variant_descriptor import (
    _STRUCTURAL_TYPES,
    VariantDescriptorError,
    build_variant_descriptor,
)

_CELLS = ("variant_type", "reported", "hg38", "hg38_info", "varsome")


def build(**cells):
    """Build a descriptor from the named cells, leaving the others unstated."""
    return build_variant_descriptor(**{name: cells.get(name) for name in _CELLS})


def expressions(descriptor) -> dict[str, str]:
    return {item.syntax: item.value for item in descriptor.expressions}


def test_literal_allele_gets_a_computed_vrs_identity_and_every_notation():
    descriptor = build(
        variant_type="SNV",
        reported="c.406C>G, p.Gln136Glu",
        hg38="chr17-37739640-G-C",
        varsome="HNF1B(NM_000458.4):c.406C>G (p.Gln136Glu)",
    )

    assert descriptor.id.startswith("ga4gh:VA.")
    assert descriptor.label == "HNF1B:c.406C>G (p.Gln136Glu)"
    assert descriptor.description == "c.406C>G, p.Gln136Glu"
    assert descriptor.gene_context.symbol == "HNF1B"
    # HGNC:5024 is HNF4A; HNF1B is HGNC:11630.
    assert descriptor.gene_context.value_id == "HGNC:11630"
    assert expressions(descriptor) == {
        "hgvs.g": "NC_000017.11:g.37739640G>C",
        "hgvs.c": "NM_000458.4:c.406C>G",
        "hgvs.p": "p.Gln136Glu",
        "vcf": "chr17-37739640-G-C",
        "spdi": "NC_000017.11:37739639:1:C",
    }


def test_vrs_identity_matches_a_pinned_digest():
    """The digest is an external contract: a library change must be noticed."""
    assert build(hg38="chr17-37739640-G-C").id == (
        "ga4gh:VA.OKSFYebWuQ2se-AHXLGRvGiQoKcuJ7P8"
    )


def test_equivalent_allele_spellings_share_one_identity():
    expected = build(hg38="chr17-37739640-G-C").id
    for spelling in (
        "17:37739640:G:C",
        "chr17:g.37739640G>C",
        "NC_000017.11:g.37739640G>C",
        "chr17-37739640-g-c",
    ):
        assert build(hg38=spelling).id == expected


@pytest.mark.parametrize(
    ("hg38", "genomic"),
    [
        ("chr17-100-CA-C", "NC_000017.11:g.101del"),
        ("chr17-100-CAG-C", "NC_000017.11:g.101_102del"),
        ("chr17-100-C-CT", "NC_000017.11:g.100_101insT"),
        ("chr17-100-C-GT", "NC_000017.11:g.100delinsGT"),
        ("chr17-100-CAG-TT", "NC_000017.11:g.100_102delinsTT"),
        ("chr17-100-CA-TG", "NC_000017.11:g.100_101delinsTG"),
    ],
)
def test_small_indels_render_as_valid_genomic_hgvs(hg38, genomic):
    assert expressions(build(hg38=hg38))["hgvs.g"] == genomic


@pytest.mark.parametrize(
    ("allele", "kind", "term"),
    [("<DEL>", "DEL", "SO:0000159"), ("<DUP>", "DUP", "SO:1000035")],
)
def test_symbolic_event_keeps_its_end_and_corpus_identity(allele, kind, term):
    descriptor = build(
        variant_type="Deletion" if kind == "DEL" else "Duplication",
        reported="1.5 Mb event including HNF1B",
        hg38=f"chr17-36459258-T-{allele}",
        hg38_info=f"IMPRECISE;SVTYPE={kind};END=37832869;SVLEN=-1373610",
    )

    assert descriptor.id == f"var:HNF1B:17:36459258-37832869:{kind}"
    assert descriptor.structural_type.id == term
    assert descriptor.label.startswith("1.5Mb ")
    assert expressions(descriptor) == {
        "ga4gh": f"17:36459258-37832869:{kind}",
        "vcf": f"17-36459258-37832869-T-<{kind}>",
    }


def test_symbolic_event_without_a_reported_size_is_labelled_by_its_span():
    descriptor = build(
        hg38="chr17-36459258-T-<DEL>", hg38_info="SVTYPE=DEL;END=37832869"
    )
    assert descriptor.label == "1.37Mb deletion"


def test_confidence_interval_is_not_mistaken_for_the_event_end():
    descriptor = build(hg38="chr17-100-T-<DEL>", hg38_info="SVTYPE=DEL;CIEND=5;END=300")
    assert descriptor.id == "var:HNF1B:17:100-300:DEL"


def test_coding_notation_alone_identifies_a_variant_without_inventing_a_transcript():
    named = build(varsome="HNF1B(NM_000458.4):c.544+1G>A")
    bare = build(reported="c.544+1G>A")

    assert named.id == bare.id == "var:HNF1B:c.544+1G>A"
    assert named.variation == bare.variation
    assert expressions(named) == {"hgvs.c": "NM_000458.4:c.544+1G>A"}
    assert expressions(bare) == {"hgvs.c": "c.544+1G>A"}


def test_cell_naming_two_variants_lends_neither_notation_to_the_allele():
    descriptor = build(hg38="chr17-37739640-G-C", reported="c.406C>G and c.544+1G>A")
    assert "hgvs.c" not in expressions(descriptor)
    assert descriptor.description == "c.406C>G and c.544+1G>A"


@pytest.mark.parametrize(
    "cells",
    [
        {"reported": "whole gene deletion"},
        {"reported": "c.406C>G and c.544+1G>A"},
        {"variant_type": "SNV"},
        {"hg38": "somewhere on 17q12", "reported": "c.406C>G"},
        {"hg38": "chr13-37739640-G-C"},
        {"hg38": "NC_000017.10:g.36104121G>C"},
        {"hg38": "chr17-37739640-G-G"},
        {"hg38": "chr17-36459258-T-<DEL>"},
        {"hg38": "chr17-36459258-T-<DEL>", "hg38_info": "SVTYPE=DEL;END=1"},
        {"hg38": "chr17-36459258-T-<DEL>", "hg38_info": "SVTYPE=DUP;END=37832869"},
        {"hg38": "chr17-36459258-T-<CNV>", "hg38_info": "END=37832869"},
        {"hg38": "chr17-36459258-T-<INV>", "hg38_info": "SVTYPE=INV;END=37832869"},
    ],
)
def test_unidentifiable_variants_fail_closed(cells):
    with pytest.raises(VariantDescriptorError):
        build(**cells)


@pytest.mark.parametrize(
    "cells",
    [
        {"hg38": "chr17-37739640-G-C", "varsome": "NM_000458.4:c.406C>G (p.Gln136Glu)"},
        {"hg38": "chr17-100-CAG-TT"},
        {"hg38": "chr17-36459258-T-<DEL>", "hg38_info": "SVTYPE=DEL;END=37832869"},
        {"reported": "c.544+1G>A"},
    ],
)
def test_descriptors_pass_the_curation_variant_validator(cells):
    """An imported variant a curator cannot save again would strand the record."""
    descriptor = build(**cells).model_dump(
        by_alias=True, mode="json", exclude_none=True
    )
    assert VariantValidator().validate_variant_formats(descriptor) == []


def test_structural_terms_conform_to_the_pinned_ontology_snapshot():
    for term in _STRUCTURAL_TYPES.values():
        assert check_label(term.id, term.label) is None
