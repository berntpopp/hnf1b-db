"""``POST /api/v2/variants/recode`` and ``/recode/batch`` endpoints."""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query

from app.middleware.rate_limiter import check_rate_limit
from app.phenopackets.validator import PhenopacketValidator
from app.variants.service import VEPError

from .helpers import MAX_NOTATION_LENGTH, ensembl_unavailable
from .schemas import BatchRecodeRequest, BatchRecodeResponse

router = APIRouter(tags=["variant-validation"])
validator = PhenopacketValidator()


@router.post(
    "/recode",
    dependencies=[Depends(check_rate_limit)],
    summary="Recode variant between formats",
    description="""
Convert variant between different notation formats.

This endpoint uses Ensembl VEP's variant_recoder API to convert between:
- **HGVS notations** (coding, protein, genomic)
- **VCF format** (chromosome-position-ref-alt)
- **SPDI notation** (sequence position deletion insertion)
- **Variant IDs** (rsIDs, ClinVar IDs)

**Common Workflows:**
- `rsID → HGVS`: Literature reference to clinical notation
- `HGVS → VCF`: Clinical notation to database query format
- `VCF → HGVS`: Sequencing data to clinical report format

**Input Formats:**
- HGVS: `NM_000458.4:c.544+1G>A`, `NC_000017.11:g.37739439C>T`
- VCF: `17-37739439-C-T` or `chr17-37739439-C-T`
- rsID: `rs1568670479`

**Performance:**
- Cached responses: ~10ms
- First call: ~600ms (VEP API)
- Rate limit: 5 requests/second per client
    """,
    response_description="All available variant representations",
    responses={
        200: {
            "description": "Successful recoding",
            "content": {
                "application/json": {
                    "example": {
                        "input": "rs1568670479",
                        "hgvsg": ["NC_000017.11:g.37739439C>T"],
                        "hgvsc": [
                            "ENST00000617811.5:c.544+1G>A",
                            "NM_000458.4:c.544+1G>A",
                        ],
                        "hgvsp": [],
                        "spdi": ["NC_000017.11:37739438:C:T"],
                        "vcf_string": "17-37739439-C-T",
                        "id": ["rs1568670479"],
                        "full_response": {"input": "rs1568670479"},
                    }
                }
            },
        },
        503: {"description": "Ensembl is not available; the variant may be valid"},
        400: {
            "description": "Recoding failed (invalid format or variant not found)",
            "content": {
                "application/json": {
                    "example": {
                        "detail": (
                            "Variant recoding failed. Supported formats: "
                            "HGVS (NM_000458.4:c.544+1G>A), VCF (17-37739439-C-T), "
                            "rsID (rs1568670479)"
                        )
                    }
                }
            },
        },
    },
)
async def recode_variant(
    variant: str = Query(
        ...,
        max_length=MAX_NOTATION_LENGTH,
        description="Variant in any supported format",
        examples=["rs1568670479"],
    ),
) -> Dict[str, Any]:
    """Recode variant to all possible representations."""
    try:
        recoded = await validator.variant_validator.recode_variant_with_vep(variant)
    except VEPError as exc:
        raise ensembl_unavailable(exc) from exc

    if not recoded:
        raise HTTPException(
            status_code=400,
            detail=(
                "Variant recoding failed. Supported formats: "
                "HGVS (NM_000458.4:c.544+1G>A), VCF (17-37739439-C-T), "
                "rsID (rs1568670479)"
            ),
        )

    return {
        "input": variant,
        "hgvsg": recoded.get("hgvsg", []),
        "hgvsc": recoded.get("hgvsc", []),
        "hgvsp": recoded.get("hgvsp", []),
        "spdi": recoded.get("spdi", []),
        "vcf_string": recoded.get("vcf_string"),
        "id": recoded.get("id", []),
        "full_response": recoded,
    }


@router.post(
    "/recode/batch",
    dependencies=[Depends(check_rate_limit)],
    response_model=BatchRecodeResponse,
    summary="Batch recode variants",
    description="""
Recode multiple variants in batch to all possible representations.

This endpoint efficiently processes up to 200 variants per batch using the
Ensembl Variant Recoder POST API.

**Input Formats:**
- HGVS: `NM_000458.4:c.544+1G>A`, `NC_000017.11:g.37739439C>T`
- rsID: `rs1568670479`
- SPDI: `NC_000017.11:37739438:C:T`

**Output Includes:**
- hgvsg: Genomic HGVS notations
- hgvsc: Coding HGVS notations
- hgvsp: Protein HGVS notations
- spdi: SPDI notation
- vcf_string: VCF format representation
- id: Variant IDs (rsIDs)

**Performance:**
- Batch size: Up to 200 variants per request
- Cached responses: ~10ms per variant
- First call: ~500ms per batch
    """,
    response_description="Batch recoding results",
    responses={
        200: {
            "description": "Successful batch recoding",
            "content": {
                "application/json": {
                    "example": {
                        "results": {
                            "rs1568670479": {
                                "input": "rs1568670479",
                                "hgvsg": ["NC_000017.11:g.37739439C>T"],
                                "hgvsc": ["NM_000458.4:c.544+1G>A"],
                                "vcf_string": "17-37739439-C-T",
                            },
                            "invalid_variant": None,
                        },
                        "success_count": 1,
                        "failed_count": 1,
                    }
                }
            },
        },
        503: {"description": "Ensembl is not available"},
    },
)
async def batch_recode_variants(request: BatchRecodeRequest) -> BatchRecodeResponse:
    """Recode multiple variants in one VEP round-trip."""
    if len(request.variants) > 200:
        raise HTTPException(
            status_code=400,
            detail="Maximum 200 variants per batch request",
        )

    try:
        results = await validator.variant_validator.recode_variants_batch(
            request.variants,
            include_vcf=request.include_vcf,
        )
    except VEPError as exc:
        raise ensembl_unavailable(exc) from exc

    success_count = sum(1 for r in results.values() if r is not None)
    failed_count = len(results) - success_count

    return BatchRecodeResponse(
        results=results,
        success_count=success_count,
        failed_count=failed_count,
    )
