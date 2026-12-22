"""Ensembl Variant Recoder client."""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import quote

# See ``vep_annotate`` for why cache + settings are looked up in the package.
from app.phenopackets.validation import variant_validator as _vv_pkg
from app.phenopackets.validation.variant_validator.format_validators import (
    is_safe_notation,
    is_vcf_format,
    vcf_to_spdi,
)
from app.services.rate_limiter import RateLimiter
from app.variants.service.ensembl import request_ensembl
from app.variants.service.errors import VEPAPIError, VEPNotFoundError

logger = logging.getLogger(__name__)

# Maximum batch size for Variant Recoder POST endpoint (per Ensembl docs)
VARIANT_RECODER_BATCH_SIZE = 200

_LIST_FIELDS = ("id", "hgvsg", "hgvsc", "hgvsp", "spdi")
_PARAMS = {"fields": ",".join((*_LIST_FIELDS, "vcf_string")), "gencode_primary": "1"}
_CHROMOSOME_VCF = re.compile(r"(\d{1,2}|X|Y|MT)-\d+-[A-Z]*-[A-Z]*")


def flatten_recoder_result(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Merge one Variant Recoder result into a flat record.

    Ensembl answers ``{"<allele>": {"id": [...], "hgvsg": [...], ...}}``, with
    one entry per alternate allele, and may add ``"warnings"``.

    Returns:
        ``input``, one list per notation over all alleles, ``vcf_string`` (the
        first one on a chromosome) and ``alleles`` with the lists per allele,
        or ``None`` when the result contains no allele.
    """
    alleles = {key: value for key, value in item.items() if isinstance(value, dict)}
    if not alleles:
        return None

    def merged(field: str) -> List[str]:
        return list(
            dict.fromkeys(v for a in alleles.values() for v in a.get(field) or [])
        )

    vcf_strings = merged("vcf_string")
    record: Dict[str, Any] = {field: merged(field) for field in _LIST_FIELDS}
    record["input"] = next(iter(alleles.values())).get("input")
    record["vcf_string"] = next(
        (vcf for vcf in vcf_strings if _CHROMOSOME_VCF.fullmatch(vcf)), None
    )
    record["alleles"] = alleles
    if item.get("warnings"):
        record["warnings"] = item["warnings"]
    return record


def _names_variant(record: Dict[str, Any], recoder_id: str) -> bool:
    """Whether *recoder_id* is one of the notations in *record*."""
    if record["input"] == recoder_id:
        return True
    return any(recoder_id in record[field] for field in _LIST_FIELDS)


class VEPRecoder:
    """Async client for Ensembl Variant Recoder."""

    def __init__(self, rate_limiter: RateLimiter) -> None:
        """Wire the recoder to the shared rate limiter."""
        self._rate_limiter = rate_limiter
        self._max_retries = _vv_pkg.settings.external_apis.vep.max_retries
        self._backoff_factor = _vv_pkg.settings.external_apis.vep.retry_backoff_factor
        self._cache_ttl = _vv_pkg.settings.external_apis.vep.cache_ttl_seconds

    async def recode(self, variant: str) -> Optional[Dict[str, Any]]:
        """Recode one variant (HGVS, rsID, SPDI or VCF-style).

        Returns:
            See :func:`flatten_recoder_result`; ``None`` when Ensembl does not
            know the variant.

        Raises:
            VEPError: When Ensembl gives no answer.
        """
        cached = await self._read_cache(variant)
        if cached:
            return cached
        recoder_id = _to_recoder_id(variant)
        if recoder_id is None:
            return None
        records = await self._request(
            f"/variant_recoder/human/{quote(recoder_id, safe=':')}"
        )
        if not records:
            return None
        await self._write_cache(variant, records[0])
        return records[0]

    async def recode_batch(
        self,
        variants: List[str],
        include_vcf: bool = True,
    ) -> Dict[str, Optional[Dict[str, Any]]]:
        """Recode many variants with as few requests as possible.

        Returns:
            One entry per variant, ``None`` where Ensembl does not know it.

        Raises:
            VEPError: When Ensembl gives no answer.
        """
        results: Dict[str, Optional[Dict[str, Any]]] = dict.fromkeys(variants)
        pending: Dict[str, str] = {}
        for variant in results:
            results[variant] = await self._read_cache(variant)
            recoder_id = _to_recoder_id(variant)
            if results[variant] is None and recoder_id is not None:
                pending[variant] = recoder_id

        # Two names of one variant come back as one entry. Names that are not in
        # that entry, such as a non-normalised indel, get a second request.
        for _ in range(2):
            found = await self._recode_ids(pending.values())
            for variant, recoder_id in list(pending.items()):
                record = found.get(recoder_id)
                if record is not None:
                    del pending[variant]
                    results[variant] = record
                    await self._write_cache(variant, record)
            if not found or not pending:
                break

        if not include_vcf:
            return {
                variant: record and {**record, "vcf_string": None}
                for variant, record in results.items()
            }
        return results

    async def _recode_ids(self, ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        """Send *ids* and return the records of those that Ensembl knows."""
        unique = list(dict.fromkeys(ids))
        found: Dict[str, Dict[str, Any]] = {}
        for start in range(0, len(unique), VARIANT_RECODER_BATCH_SIZE):
            batch = unique[start : start + VARIANT_RECODER_BATCH_SIZE]
            records = await self._request(
                "/variant_recoder/homo_sapiens", json_body={"ids": batch}
            )
            for recoder_id in batch:
                for record in records:
                    if _names_variant(record, recoder_id):
                        found[recoder_id] = {**record, "input": recoder_id}
                        break
        return found

    async def _request(
        self, path: str, json_body: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        """Return the flat records of one recoder request."""
        try:
            items = await request_ensembl(
                path,
                params=_PARAMS,
                json_body=json_body,
                max_attempts=self._max_retries,
                backoff=self._backoff_factor,
                limiter=self._rate_limiter,
            )
        except VEPNotFoundError:
            return []
        if not isinstance(items, list):
            raise VEPAPIError("Variant Recoder response is not a list")
        records = [
            flatten_recoder_result(item) for item in items if isinstance(item, dict)
        ]
        return [record for record in records if record is not None]

    @staticmethod
    def _cache_key(variant: str) -> str:
        # Version 2: flat records. Older entries hold Ensembl's nested shape.
        return f"vep:recode:v2:{variant}"

    async def _read_cache(self, variant: str) -> Optional[Dict[str, Any]]:
        if not _vv_pkg.settings.external_apis.vep.cache_enabled:
            return None
        return await _vv_pkg.cache.get_json(self._cache_key(variant))

    async def _write_cache(self, variant: str, record: Dict[str, Any]) -> None:
        if _vv_pkg.settings.external_apis.vep.cache_enabled:
            await _vv_pkg.cache.set_json(
                self._cache_key(variant), record, ttl=self._cache_ttl
            )


def _to_recoder_id(variant: str) -> Optional[str]:
    """Return the notation to send; the recoder does not read VCF-style ids."""
    if is_vcf_format(variant):
        return vcf_to_spdi(variant)
    return variant if is_safe_notation(variant) else None
