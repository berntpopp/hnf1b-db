"""Ensembl VEP annotation client used by :class:`VariantValidator`.

HGVS input goes to ``/vep/human/hgvs``, rsIDs to ``/vep/human/id`` and
VCF-style input to ``/vep/human/region``.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

# Cache + settings are looked up through the package so that tests can patch
# ``app.phenopackets.validation.variant_validator.cache`` and ``.settings``.
from app.phenopackets.validation import variant_validator as _vv_pkg
from app.phenopackets.validation.variant_validator.format_validators import (
    fallback_validation,
    is_safe_notation,
    is_vcf_format,
    vcf_to_vep_format,
)
from app.phenopackets.validation.variant_validator.suggestions import (
    get_notation_suggestions,
)
from app.services.rate_limiter import RateLimiter
from app.variants.service.ensembl import VEP_PARAMS, request_ensembl
from app.variants.service.errors import VEPAPIError, VEPError, VEPNotFoundError

logger = logging.getLogger(__name__)

_RSID_PATTERN = re.compile(r"rs\d+", re.IGNORECASE)
_CHROMOSOME_PATTERN = re.compile(r"[1-9]|1\d|2[0-2]|X|Y|MT")

#: Shown when a notation could only be checked by its format.
VEP_UNAVAILABLE = "VEP service temporarily unavailable"


class VEPAnnotator:
    """Async client for Ensembl VEP annotation / HGVS validation."""

    def __init__(self, rate_limiter: RateLimiter) -> None:
        """Wire the annotator to a shared rate limiter + config-driven knobs."""
        self._rate_limiter = rate_limiter
        self._max_retries = _vv_pkg.settings.external_apis.vep.max_retries
        self._backoff_factor = _vv_pkg.settings.external_apis.vep.retry_backoff_factor
        self._cache_ttl = _vv_pkg.settings.external_apis.vep.cache_ttl_seconds

    async def validate_with_vep(
        self, hgvs_notation: str
    ) -> Tuple[bool, Optional[Dict], List[str]]:
        """Validate an HGVS notation via Ensembl VEP.

        Returns ``(is_valid, vep_data, suggestions)``. When Ensembl gives no
        answer, only the format is checked and a suggestion says so.
        """
        try:
            vep_data = await self.annotate(hgvs_notation)
        except VEPError as exc:
            logger.warning("VEP validation fell back to the format check: %s", exc)
            return fallback_validation(hgvs_notation), None, [VEP_UNAVAILABLE]
        if vep_data is None:
            return False, None, get_notation_suggestions(hgvs_notation)
        return True, vep_data, []

    async def annotate(
        self,
        variant: str,
        include_annotations: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Annotate one variant, using the cache.

        Returns:
            The VEP result, or ``None`` when Ensembl does not accept the variant.

        Raises:
            VEPError: When Ensembl gives no answer.
        """
        if not is_safe_notation(variant):
            return None

        cache_key = f"vep:annotate:{variant}:{include_annotations}"
        if _vv_pkg.settings.external_apis.vep.cache_enabled:
            cached = await _vv_pkg.cache.get_json(cache_key)
            if cached:
                return cached

        json_body: Optional[Dict[str, Any]] = None
        if is_vcf_format(variant):
            vep_input = vcf_to_vep_format(variant)
            if not vep_input:
                return None
            path = "/vep/human/region"
            json_body = {"variants": [vep_input]}
        elif _RSID_PATTERN.fullmatch(variant):
            path = f"/vep/human/id/{quote(variant, safe='')}"
        else:
            path = f"/vep/human/hgvs/{quote(variant, safe=':')}"

        try:
            results = await request_ensembl(
                path,
                params=VEP_PARAMS if include_annotations else None,
                json_body=json_body,
                max_attempts=self._max_retries,
                backoff=self._backoff_factor,
                limiter=self._rate_limiter,
            )
        except VEPNotFoundError:
            logger.info("VEP rejected variant %s", variant)
            return None
        if not isinstance(results, list):
            raise VEPAPIError("VEP response is not a list")
        if not results:
            # VEP drops lines that it cannot parse and still answers 200.
            return None

        usable = [
            result
            for result in results
            if isinstance(result, dict) and result.get("most_severe_consequence")
        ]
        if not usable:
            raise VEPAPIError("VEP sent an incomplete result")

        annotation = _prefer_chromosome(usable)
        if _vv_pkg.settings.external_apis.vep.cache_enabled:
            await _vv_pkg.cache.set_json(cache_key, annotation, ttl=self._cache_ttl)
        return annotation


def _prefer_chromosome(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Return the result on a chromosome; rsIDs also map to patch sequences."""
    for result in results:
        if _CHROMOSOME_PATTERN.fullmatch(str(result.get("seq_region_name"))):
            return result
    return results[0]
