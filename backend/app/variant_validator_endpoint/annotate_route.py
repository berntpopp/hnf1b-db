"""``POST /api/v2/variants/annotate`` endpoint."""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query

from app.middleware.rate_limiter import check_rate_limit
from app.phenopackets.validator import PhenopacketValidator
from app.variants.service import (
    VEPError,
    _extract_gnomad_frequencies,
    _extract_primary_transcript,
)

from .helpers import MAX_NOTATION_LENGTH, ensembl_unavailable

router = APIRouter(tags=["variant-validation"])
validator = PhenopacketValidator()


@router.post(
    "/annotate",
    dependencies=[Depends(check_rate_limit)],
    summary="Annotate variant with VEP",
    description="""
Annotate variant using Ensembl Variant Effect Predictor (VEP).

Returns comprehensive variant annotations including:
- **Consequence predictions** (splice_donor_variant, missense_variant, etc.)
- **Impact severity** (HIGH, MODERATE, LOW, MODIFIER)
- **CADD scores** (deleteriousness prediction, >30 = likely pathogenic)
- **gnomAD frequencies** (population allele frequency)
- **Gene and transcript context** (MANE Select preferred)

**Supported Input Formats:**
- HGVS: `NM_000458.4:c.544+1G>A`, `NC_000017.11:g.37739439C>T`
- VCF: `17-37739439-C-T` or `chr17-37739439-C-T`
- rsID: `rs1568670479`

**Performance:**
- First call: ~500ms (VEP API call)
- Cached calls: ~10ms
- Rate limit: 5 requests/second per client

**Example Use Cases:**
- Clinical interpretation of patient variants
- Research batch annotation of variant lists
- Phenopacket variant validation
    """,
    response_description="Comprehensive variant annotation",
    responses={
        200: {
            "description": "Successful annotation",
            "content": {
                "application/json": {
                    "example": {
                        "input": "NM_000458.4:c.544+1G>A",
                        "assembly": "GRCh38",
                        "chromosome": "17",
                        "position": 37739439,
                        "allele_string": "G/A",
                        "most_severe_consequence": "splice_donor_variant",
                        "impact": "HIGH",
                        "gene_symbol": "HNF1B",
                        "gene_id": "ENSG00000275410",
                        "transcript_id": "ENST00000617811",
                        "hgvsc": "ENST00000617811.5:c.544+1G>A",
                        "hgvsp": None,
                        "cadd_score": 34.0,
                        "gnomad_af": None,
                        "full_annotation": {
                            "transcript_consequences": [
                                {
                                    "gene_symbol": "HNF1B",
                                    "consequence_terms": ["splice_donor_variant"],
                                    "impact": "HIGH",
                                    "mane_select": "NM_000458.4",
                                }
                            ],
                            "colocated_variants": [
                                {"id": "rs1568670479", "allele_string": "C/T"}
                            ],
                        },
                    }
                }
            },
        },
        503: {"description": "Ensembl is not available; the variant may be valid"},
        400: {
            "description": "Invalid variant format or unknown variant",
            "content": {
                "application/json": {
                    "example": {
                        "detail": (
                            "Variant annotation failed. Check format: "
                            "VCF (17-37739439-C-T) or HGVS (NM_000458.4:c.544+1G>A)"
                        )
                    }
                }
            },
        },
    },
)
async def annotate_variant(
    variant: str = Query(
        ...,
        max_length=MAX_NOTATION_LENGTH,
        description="Variant in HGVS, VCF, or rsID format",
        examples=["NM_000458.4:c.544+1G>A"],
    ),
) -> Dict[str, Any]:
    """Annotate variant with VEP including functional predictions."""
    try:
        annotation = await validator.variant_validator.annotate_variant_with_vep(
            variant
        )
    except VEPError as exc:
        raise ensembl_unavailable(exc) from exc

    if not annotation:
        raise HTTPException(
            status_code=400,
            detail=(
                "Variant annotation failed. Check format: "
                "VCF (17-37739439-C-T) or HGVS (NM_000458.4:c.544+1G>A)"
            ),
        )

    primary = _extract_primary_transcript(annotation) or {}
    gnomad_af, _ = _extract_gnomad_frequencies(annotation)

    return {
        "input": variant,
        "assembly": annotation.get("assembly_name", "GRCh38"),
        "chromosome": annotation.get("seq_region_name"),
        "position": annotation.get("start"),
        "allele_string": annotation.get("allele_string"),
        "most_severe_consequence": annotation.get("most_severe_consequence"),
        "impact": primary.get("impact"),
        "gene_symbol": primary.get("gene_symbol"),
        "gene_id": primary.get("gene_id"),
        "transcript_id": primary.get("transcript_id"),
        "hgvsc": primary.get("hgvsc"),
        "hgvsp": primary.get("hgvsp"),
        "cadd_score": primary.get("cadd_phred"),
        "gnomad_af": gnomad_af,
        "full_annotation": annotation,
    }
