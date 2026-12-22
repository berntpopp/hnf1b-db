"""Build one closed GA4GH variation descriptor from a source row's variant cells.

Coordinates are GRCh38 and restricted to chromosome 17, the only sequence whose
refget accession is pinned here: a digest over a guessed sequence identifier
would look official and name nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ga4gh.core import ga4gh_identify
from ga4gh.vrs import models as vrs_models

from app.phenopackets.curation.models import (
    GeneDescriptor,
    OntologyTerm,
    VariationExpression,
    VrsDescriptor,
    VrsText,
    VrsTextVariation,
)
from app.phenopackets.validation.variant_validator.format_validators import (
    validate_hgvs_c,
    validate_hgvs_p,
)

GENE_CONTEXT = GeneDescriptor(value_id="HGNC:11630", symbol="HNF1B")
_REFSEQ_ACCESSION = "NC_000017.11"
_REFGET_ACCESSION = "SQ.dLZ15tNO1Ur0IcGjwc3Sdi_0A6Yf4zm7"

_VCF = re.compile(
    r"^(?:chr)?(?P<chromosome>[0-9XYM]{1,2})[-:](?P<position>\d+)"
    r"[-:](?P<ref>[ACGTN]+)[-:](?P<alt>[ACGTN]+|<[A-Z]+(?::[A-Z]+)*>)$",
    re.IGNORECASE,
)
_GENOMIC_SUBSTITUTION = re.compile(
    r"^(?P<sequence>chr[0-9XYM]{1,2}|NC_\d+\.\d+):g\."
    r"(?P<position>\d+)(?P<ref>[ACGT])>(?P<alt>[ACGT])$",
    re.IGNORECASE,
)
_INFO_END = re.compile(r"(?:^|;)END=(\d+)(?=;|$)")
_INFO_SVTYPE = re.compile(r"(?:^|;)SVTYPE=([A-Z]+)", re.IGNORECASE)
_TRANSCRIPT = re.compile(r"NM_\d+\.\d+")
_CODING = re.compile(r"\bc\.[^\s,;()\[\]]+")
_PROTEIN = re.compile(r"\bp\.\(?([^\s,;()\[\]]+)\)?")
_REPORTED_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*-?\s*m(?:ega)?b(?:ases?)?\b", re.I)

# Only terms the pinned ontology snapshot can check; others fail closed.
_STRUCTURAL_TYPES = {
    "DEL": OntologyTerm(id="SO:0000159", label="deletion"),
    "DUP": OntologyTerm(id="SO:1000035", label="duplication"),
    "INS": OntologyTerm(id="SO:0000667", label="insertion"),
}


class VariantDescriptorError(ValueError):
    """A stated source variant has no unambiguous normalized identity."""


@dataclass(frozen=True)
class _Notation:
    """Transcript-level notation the source states next to the coordinates."""

    transcript: str | None
    coding: str | None
    protein: str | None

    @property
    def label(self) -> str | None:
        if self.coding is None:
            return None
        suffix = f" ({self.protein})" if self.protein else ""
        return f"HNF1B:{self.coding}{suffix}"

    def expressions(self) -> tuple[VariationExpression, ...]:
        found: list[VariationExpression] = []
        if self.coding:
            # A transcript is only named when the source names it.
            prefix = f"{self.transcript}:" if self.transcript else ""
            found.append(
                VariationExpression(syntax="hgvs.c", value=prefix + self.coding)
            )
        if self.protein:
            found.append(VariationExpression(syntax="hgvs.p", value=self.protein))
        return tuple(found)


def _notation(*sources: str | None) -> _Notation:
    """Take c./p. notation from the first source that states one valid form.

    A cell naming several variants names none of them unambiguously, so it
    contributes nothing here and only survives as the description.
    """
    transcript = coding = protein = None
    for source in sources:
        text = source or ""
        codings = {item for item in _CODING.findall(text) if validate_hgvs_c(item)}
        if coding is None and len(codings) == 1:
            coding = codings.pop()
            transcripts = set(_TRANSCRIPT.findall(text))
            transcript = transcripts.pop() if len(transcripts) == 1 else None
        proteins = {
            item
            for item in (f"p.{match}" for match in _PROTEIN.findall(text))
            if validate_hgvs_p(item)
        }
        if protein is None and len(proteins) == 1:
            protein = proteins.pop()
    return _Notation(transcript=transcript, coding=coding, protein=protein)


def _hgvs_g(position: int, ref: str, alt: str) -> str:
    """Render a VCF allele as genomic HGVS without re-aligning it."""
    if len(ref) == len(alt) == 1:
        return f"{_REFSEQ_ACCESSION}:g.{position}{ref}>{alt}"
    if len(alt) == 1 and ref[0] == alt:
        start, end = position + 1, position + len(ref) - 1
        span = str(start) if start == end else f"{start}_{end}"
        return f"{_REFSEQ_ACCESSION}:g.{span}del"
    if len(ref) == 1 and alt[0] == ref:
        return f"{_REFSEQ_ACCESSION}:g.{position}_{position + 1}ins{alt[1:]}"
    end = position + len(ref) - 1
    span = str(position) if end == position else f"{position}_{end}"
    return f"{_REFSEQ_ACCESSION}:g.{span}delins{alt}"


def _allele_id(start: int, end: int, alt: str) -> str:
    """Return the computed VRS 2 allele identifier for interbase coordinates."""
    allele = vrs_models.Allele(
        location=vrs_models.SequenceLocation(
            sequenceReference=vrs_models.SequenceReference(
                refgetAccession=_REFGET_ACCESSION
            ),
            start=start,
            end=end,
        ),
        state=vrs_models.LiteralSequenceExpression(sequence=alt),
    )
    return str(ga4gh_identify(allele))


def _definition(text: str) -> VrsTextVariation:
    return VrsTextVariation(text=VrsText(definition=text))


def _literal(
    position: int, ref: str, alt: str, *, notation: _Notation, reported: str | None
) -> VrsDescriptor:
    if ref == alt:
        raise VariantDescriptorError("reference and alternate alleles are identical")
    start = position - 1
    # The deleted length, not the bases, keeps this text a function of the
    # identifier: reports quoting the same allele must agree on it.
    spdi = f"{_REFSEQ_ACCESSION}:{start}:{len(ref)}:{alt}"
    genomic = _hgvs_g(position, ref, alt)
    return VrsDescriptor(
        id=_allele_id(start, start + len(ref), alt),
        label=notation.label or f"HNF1B:{genomic.partition(':')[2]}",
        description=reported,
        gene_context=GENE_CONTEXT,
        expressions=(
            VariationExpression(syntax="hgvs.g", value=genomic),
            *notation.expressions(),
            VariationExpression(syntax="vcf", value=f"chr17-{position}-{ref}-{alt}"),
            VariationExpression(syntax="spdi", value=spdi),
        ),
        molecule_context="genomic",
        variation=_definition(spdi),
    )


def _structural_type(alt: str, info: str, variant_type: str) -> str:
    """Resolve the event type from allele, INFO and VariantType; they must agree."""
    stated = {alt.strip("<>").split(":")[0].upper()} & set(_STRUCTURAL_TYPES)
    info_type = _INFO_SVTYPE.search(info)
    if info_type and info_type.group(1).upper() in _STRUCTURAL_TYPES:
        stated.add(info_type.group(1).upper())
    if not stated:
        lowered = variant_type.casefold()
        stated = {
            kind
            for kind, words in (
                ("DEL", ("delet", "loss")),
                ("DUP", ("duplic", "gain")),
                ("INS", ("insert",)),
            )
            if any(word in lowered for word in words)
        }
    if len(stated) != 1:
        raise VariantDescriptorError("structural variant type is not unambiguous")
    return stated.pop()


def _size_label(start: int, end: int, reported: str) -> str:
    named = _REPORTED_SIZE.search(reported)
    if named:
        return f"{named.group(1)}Mb"
    size = end - start + 1
    if size >= 1_000_000:
        return f"{round(size / 1_000_000, 2)}Mb"
    if size >= 1_000:
        return f"{round(size / 1_000, 1)}kb"
    return f"{size}bp"


def _structural(
    position: int,
    ref: str,
    alt: str,
    *,
    info: str,
    variant_type: str,
    reported: str | None,
) -> VrsDescriptor:
    end_match = _INFO_END.search(info)
    if end_match is None:
        raise VariantDescriptorError("symbolic hg38 allele requires END= in hg38_INFO")
    end = int(end_match.group(1))
    if end < position:
        raise VariantDescriptorError("structural variant ends before it starts")
    kind = _structural_type(alt, info, variant_type)
    # POS-END, as the stored corpus writes it, so one event keeps one identity.
    notation = f"17:{position}-{end}:{kind}"
    term = _STRUCTURAL_TYPES[kind]
    return VrsDescriptor(
        id=f"var:HNF1B:{notation}",
        label=f"{_size_label(position, end, reported or '')} {term.label}",
        description=reported,
        gene_context=GENE_CONTEXT,
        expressions=(
            VariationExpression(syntax="ga4gh", value=notation),
            VariationExpression(
                syntax="vcf", value=f"17-{position}-{end}-{ref}-<{kind}>"
            ),
        ),
        structural_type=term,
        molecule_context="genomic",
        variation=_definition(notation),
    )


def build_variant_descriptor(
    *,
    variant_type: str | None,
    reported: str | None,
    hg38: str | None,
    hg38_info: str | None,
    varsome: str | None,
) -> VrsDescriptor:
    """Normalize the stated GRCh38 allele, or the coding notation without one.

    Args:
        variant_type: Source ``VariantType``, used only when the allele and
            INFO name no structural event type.
        reported: Source ``VariantReported``, kept verbatim as description.
        hg38: Source ``hg38`` allele, literal or symbolic.
        hg38_info: Source ``hg38_INFO`` with ``END=``/``SVTYPE=``.
        varsome: Source ``Varsome`` notation.

    Returns:
        The closed descriptor whose id is derived from the variation itself.

    Raises:
        VariantDescriptorError: if the cells do not identify one variant.
    """
    notation = _notation(varsome, reported)
    if not hg38:
        if notation.coding is None:
            raise VariantDescriptorError(
                "no usable hg38 allele or c. notation identifies the variant"
            )
        return VrsDescriptor(
            id=f"var:HNF1B:{notation.coding}",
            label=notation.label,
            description=reported,
            gene_context=GENE_CONTEXT,
            expressions=notation.expressions(),
            # Reports naming and omitting the transcript describe one variant.
            variation=_definition(f"HNF1B:{notation.coding}"),
        )

    allele = "".join(hg38.split())
    match = _VCF.fullmatch(allele)
    if match is not None:
        on_chromosome_17 = match["chromosome"] == "17"
    else:
        match = _GENOMIC_SUBSTITUTION.fullmatch(allele)
        if match is None:
            raise VariantDescriptorError("hg38 allele syntax is not supported")
        on_chromosome_17 = match["sequence"].casefold() in {
            "chr17",
            _REFSEQ_ACCESSION.casefold(),
        }
    if not on_chromosome_17:
        raise VariantDescriptorError("hg38 allele is not on GRCh38 chromosome 17")
    position, ref, alt = int(match["position"]), match["ref"].upper(), match["alt"]
    if position < 1:
        raise VariantDescriptorError("hg38 position must be positive")
    if alt.startswith("<"):
        return _structural(
            position,
            ref,
            alt,
            info=hg38_info or "",
            variant_type=variant_type or "",
            reported=reported,
        )
    return _literal(position, ref, alt.upper(), notation=notation, reported=reported)
