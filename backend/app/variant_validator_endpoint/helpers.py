"""Shared helpers for the variant validator endpoints."""

from __future__ import annotations

import logging
import math
import re

from fastapi import HTTPException, status

from app.phenopackets.validation.variant_validator import format_validators
from app.variants.service.errors import VEPError, VEPRateLimitError

logger = logging.getLogger(__name__)

#: Longest accepted notation; the longest indel in the corpus is far shorter.
MAX_NOTATION_LENGTH = 500

_DEFAULT_RETRY_AFTER = 30.0


def ensembl_unavailable(exc: VEPError) -> HTTPException:
    """Return the 503 response for a request that Ensembl did not answer.

    A 400 would tell the user that a valid variant is malformed.
    """
    logger.warning("Ensembl request failed: %s", exc)
    retry_after = _DEFAULT_RETRY_AFTER
    if isinstance(exc, VEPRateLimitError) and exc.retry_after is not None:
        retry_after = exc.retry_after
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Ensembl is not available at the moment. Please try again later.",
        headers={"Retry-After": str(math.ceil(retry_after))},
    )


def detect_notation_type(notation: str) -> str:
    """Detect the family of a variant notation string.

    Returns one of ``hgvs.c`` / ``hgvs.p`` / ``hgvs.g`` / ``vcf`` /
    ``cnv`` / ``unknown``. The router falls back to ``unknown`` when
    no pattern matches and then runs the full fallback validator.
    """
    if ":c." in notation:
        return "hgvs.c"
    if ":p." in notation:
        return "hgvs.p"
    if ":g." in notation:
        return "hgvs.g"
    if re.match(r"^(chr)?[\dXY]+-\d+-[ATCG]+-[ATCG]+", notation):
        return "vcf"
    if re.match(r"^[\dXY]+:\d+-\d+:(DEL|DUP|INS|INV)", notation):
        return "cnv"
    return "unknown"


_FORMAT_CHECKS = {
    "hgvs.c": format_validators.validate_hgvs_c,
    "hgvs.p": format_validators.validate_hgvs_p,
    "hgvs.g": format_validators.validate_hgvs_g,
    "vcf": format_validators.validate_vcf,
    "cnv": format_validators.is_ga4gh_cnv_notation,
}


def matches_format(notation: str, notation_type: str) -> bool:
    """Check *notation* against the format rules of its type.

    The rules are those of the curation validator. They cover RefSeq accessions
    only, so an Ensembl accession is checked without its prefix.
    """
    check = _FORMAT_CHECKS.get(notation_type, format_validators.fallback_validation)
    return check(re.sub(r"^ENS[TP]\d+(\.\d+)?:", "", notation))
