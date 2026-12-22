"""``POST /api/v2/variants/validate`` endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.middleware.rate_limiter import check_rate_limit
from app.phenopackets.validation.variant_validator.suggestions import (
    get_notation_suggestions,
)
from app.phenopackets.validation.variant_validator.vep_annotate import (
    VEP_UNAVAILABLE,
)
from app.phenopackets.validator import PhenopacketValidator
from app.variants.service import _extract_primary_transcript

from .helpers import detect_notation_type, matches_format
from .schemas import VariantValidationRequest, VariantValidationResponse

router = APIRouter(tags=["variant-validation"])
validator = PhenopacketValidator()

_FORMAT_ERRORS = {
    "hgvs.c": "Invalid HGVS c. notation",
    "hgvs.p": "Invalid HGVS p. notation",
    "hgvs.g": "Invalid HGVS g. notation",
    "vcf": "Invalid VCF format",
    "cnv": "Invalid CNV notation",
}
_UNKNOWN = "Could not recognize variant format"


@router.post(
    "/validate",
    dependencies=[Depends(check_rate_limit)],
    response_model=VariantValidationResponse,
    summary="Validate variant notation",
    description="""
Validate variant notation and provide suggestions for corrections.

This endpoint validates variant formats and optionally queries Ensembl VEP
for additional validation.

**Supported Formats:**
- HGVS coding: `NM_000458.4:c.544+1G>A`
- HGVS protein: `NP_000449.1:p.Arg181Ter`
- HGVS genomic: `NC_000017.11:g.37739439C>T`
- VCF: `17-37739439-C-T` or `chr17-37739439-C-T`
- CNV: `17:36459258-37832869:DEL`

**Features:**
1. Format validation (HGVS, VCF, CNV)
2. VEP validation for HGVS notations
3. Helpful suggestions for invalid formats
4. Standardized format conversion when possible
    """,
    response_description="Validation result with suggestions and standardized formats",
    responses={
        200: {
            "description": "Successful validation",
            "content": {
                "application/json": {
                    "examples": {
                        "valid_hgvs": {
                            "summary": "Valid HGVS notation",
                            "value": {
                                "is_valid": True,
                                "notation": "NM_000458.4:c.544+1G>A",
                                "notation_type": "hgvs.c",
                                "errors": [],
                                "suggestions": [],
                                "vep_annotation": {
                                    "most_severe_consequence": "splice_donor_variant",
                                },
                                "standardized_formats": {
                                    "hgvs_c": "ENST00000617811.5:c.544+1G>A",
                                    "hgvs_p": None,
                                    "consequence": "splice_donor_variant",
                                    "gene": "HNF1B",
                                    "transcript": "ENST00000617811",
                                },
                            },
                        },
                        "invalid_notation": {
                            "summary": "Invalid notation with suggestions",
                            "value": {
                                "is_valid": False,
                                "notation": "NM_000458.4c.544+1G>A",
                                "notation_type": "unknown",
                                "errors": [
                                    "Could not recognize variant format: "
                                    "NM_000458.4c.544+1G>A"
                                ],
                                "suggestions": [
                                    "Similar valid formats: "
                                    "NM_000458.4:c.544+1G>A, "
                                    "NM_000458.4:c.1234A>T, NM_000458.4:c.123del",
                                ],
                                "vep_annotation": None,
                                "standardized_formats": None,
                            },
                        },
                    }
                }
            },
        }
    },
)
async def validate_variant(request: VariantValidationRequest):
    """Validate variant notation and provide suggestions."""
    notation = request.notation.strip()

    vep_note = None

    # Try VEP validation first for HGVS notations
    if ":" in notation and any(x in notation for x in ["c.", "p.", "g."]):
        is_valid, vep_data, vep_suggestions = await validator.validate_variant_with_vep(
            notation
        )

        if VEP_UNAVAILABLE in vep_suggestions:
            vep_note = f"{VEP_UNAVAILABLE}: only the format was checked"
        elif not is_valid:
            vep_note = (
                "Ensembl VEP does not accept this notation. "
                "Check the transcript and the reference base."
            )

        if is_valid and vep_data:
            primary = _extract_primary_transcript(vep_data) or {}
            standardized = {
                "hgvs_c": primary.get("hgvsc"),
                "hgvs_p": primary.get("hgvsp"),
                "consequence": vep_data.get("most_severe_consequence"),
                "gene": primary.get("gene_symbol"),
                "transcript": primary.get("transcript_id"),
            }

            return VariantValidationResponse(
                is_valid=True,
                notation=notation,
                notation_type=request.notation_type or detect_notation_type(notation),
                errors=[],
                suggestions=[],
                vep_annotation=vep_data,
                standardized_formats=standardized,
            )

    # Fallback to regex validation
    notation_type = request.notation_type or detect_notation_type(notation)
    is_valid = matches_format(notation, notation_type)
    errors: list[str] = []
    suggestions: list[str] = []
    if not is_valid:
        errors.append(f"{_FORMAT_ERRORS.get(notation_type, _UNKNOWN)}: {notation}")
        suggestions.extend(get_notation_suggestions(notation))
        if notation_type == "cnv":
            suggestions.append("Use format: 17:start-end:DEL or 17:start-end:DUP")
    if vep_note:
        suggestions.append(vep_note)

    return VariantValidationResponse(
        is_valid=is_valid,
        notation=notation,
        notation_type=notation_type,
        errors=errors,
        suggestions=suggestions,
        vep_annotation=None,
        standardized_formats=None,
    )
