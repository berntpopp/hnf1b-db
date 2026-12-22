"""Batch annotation with Ensembl VEP: request and response parsing."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .ensembl import BACKGROUND_MAX_WAIT, VEP_PARAMS, request_ensembl
from .errors import VEPAPIError
from .validators import _format_variant_for_vep, is_cnv_variant

logger = logging.getLogger(__name__)

#: Consequences that VEP reports without any transcript consequence.
_WITHOUT_TRANSCRIPT = frozenset(
    {
        "intergenic_variant",
        "regulatory_region_variant",
        "regulatory_region_ablation",
        "regulatory_region_amplification",
        "TF_binding_site_variant",
        "TFBS_ablation",
        "TFBS_amplification",
    }
)


async def _fetch_from_vep(variant_ids: List[str]) -> Dict[str, dict]:
    """Fetch annotations with ``POST /vep/homo_sapiens/region``.

    VEP detects the input format from the first line of a request and silently
    drops lines in another format. Sequence variants (VCF lines) and structural
    variants (``CHROM START END TYPE``) therefore go into separate requests.

    Returns:
        The annotations by variant id. Variants that VEP does not know, or for
        which it sent an unusable result, are missing.

    Raises:
        VEPError: When Ensembl gives no answer or rejects the whole request.
    """
    lines: Dict[bool, List[str]] = {False: [], True: []}
    for variant_id in variant_ids:
        line = _format_variant_for_vep(variant_id)
        if line:
            lines[is_cnv_variant(variant_id)].append(line)
        else:
            logger.warning("Skipping unrecognized variant format: %s", variant_id)

    annotations: Dict[str, dict] = {}
    for batch in lines.values():
        if not batch:
            continue
        results = await request_ensembl(
            "/vep/homo_sapiens/region",
            params=VEP_PARAMS,
            json_body={"variants": batch},
            max_wait=BACKGROUND_MAX_WAIT,
        )
        if not isinstance(results, list):
            raise VEPAPIError("VEP response is not a list")
        annotations.update(_parse_vep_response(results, variant_ids))
    return annotations


def _match_variant_id(
    result: Dict[str, Any], ids_by_upper: Dict[str, str]
) -> Optional[str]:
    """Return which of the requested variants a VEP result belongs to.

    VEP echoes the id that was sent with the variant. Coordinates are only a
    last resort: VEP trims shared bases of indels, so they often differ.
    """
    echoed = [result.get("id") or ""]
    fields = (result.get("input") or "").split()
    if len(fields) >= 5:
        # VCF lines carry the id in column 3, structural variants in column 6.
        echoed += [fields[2], fields[-1]]
    ref, _, alts = (result.get("allele_string") or "").partition("/")
    place = f"{result.get('seq_region_name')}-{result.get('start')}"
    echoed += [f"{place}-{ref}-{alt}" for alt in alts.split("/")]
    for candidate in echoed:
        if candidate.upper() in ids_by_upper:
            return ids_by_upper[candidate.upper()]
    return None


def _parse_vep_response(
    results: List[Dict[str, Any]], original_ids: List[str]
) -> Dict[str, dict]:
    """Convert VEP results to annotation rows, keyed by the requested id."""
    ids_by_upper = {vid.upper(): vid for vid in original_ids}
    parsed: Dict[str, dict] = {}

    for result in results:
        try:
            row = _parse_vep_result(result, ids_by_upper)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            # One malformed item must not cost the rest of the batch.
            logger.exception("Skipping malformed VEP result")
            continue
        if row is not None:
            parsed[row["variant_id"]] = row

    return parsed


def _parse_vep_result(
    result: Dict[str, Any], ids_by_upper: Dict[str, str]
) -> Optional[dict]:
    """Convert one VEP result, or return ``None`` when it cannot be used."""
    variant_id = _match_variant_id(result, ids_by_upper)
    if variant_id is None:
        logger.warning(
            "Could not match VEP result to a requested variant: %s",
            result.get("input", "unknown"),
        )
        return None

    primary = _extract_primary_transcript(result) or {}
    consequence = result.get("most_severe_consequence")
    if not consequence or (not primary and consequence not in _WITHOUT_TRANSCRIPT):
        # VEP names a consequence for every variant that it knows. Storing the
        # item would replace a good annotation, or hide the gap from later syncs.
        logger.warning("VEP result for %s is incomplete, not stored", variant_id)
        return None

    gnomad_af, gnomad_af_nfe = _extract_gnomad_frequencies(result)
    return {
        "variant_id": variant_id,
        "annotation": result,  # Full VEP response
        "most_severe_consequence": consequence,
        "impact": primary.get("impact"),
        "gene_symbol": primary.get("gene_symbol"),
        "gene_id": primary.get("gene_id"),
        "transcript_id": primary.get("transcript_id"),
        "cadd_score": primary.get("cadd_phred"),
        "gnomad_af": gnomad_af,
        "gnomad_af_nfe": gnomad_af_nfe,
        "polyphen_prediction": primary.get("polyphen_prediction"),
        "polyphen_score": primary.get("polyphen_score"),
        "sift_prediction": primary.get("sift_prediction"),
        "sift_score": primary.get("sift_score"),
        "hgvsc": primary.get("hgvsc"),
        "hgvsp": primary.get("hgvsp"),
        "assembly": result.get("assembly_name", "GRCh38"),
        "data_source": "Ensembl VEP",
        "vep_version": "114",  # Current Ensembl release
        "fetched_at": datetime.now(timezone.utc),
    }


def _extract_primary_transcript(result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extract the primary transcript consequence (MANE select preferred)."""
    transcript_consequences = result.get("transcript_consequences") or []
    for marker in ("mane_select", "canonical"):
        for consequence in transcript_consequences:
            if consequence.get(marker):
                return consequence
    return transcript_consequences[0] if transcript_consequences else None


def _extract_gnomad_frequencies(
    result: Dict[str, Any],
) -> tuple[Optional[float], Optional[float]]:
    """Return the gnomAD frequency overall and for non-Finnish Europeans.

    VEP nests frequencies as ``colocated_variants[].frequencies[allele]`` and
    often lists entries without frequencies (HGMD, COSMIC) first. Both values
    come from the exomes if VEP has them, otherwise from the genomes.
    """
    primary = _extract_primary_transcript(result) or {}
    # The allele is given in the orientation of the input, as are the keys.
    allele = primary.get("variant_allele")
    if allele is None:
        alleles = (result.get("allele_string") or "").split("/")
        if len(alleles) != 2:
            return None, None
        allele = alleles[1]

    for colocated in result.get("colocated_variants") or []:
        frequencies = (colocated.get("frequencies") or {}).get(allele) or {}
        for source in ("gnomade", "gnomadg"):
            if frequencies.get(source) is not None:
                return frequencies[source], frequencies.get(f"{source}_nfe")
    return None, None
