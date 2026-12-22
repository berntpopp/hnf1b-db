"""Reference-data service: gene context from /reference/genes/{symbol}."""

from __future__ import annotations

from typing import Any, Literal

from ..client.api_client import ApiClient
from ..client.paths import build_path
from ..config import char_budget
from ..contract._generated_paths import (
    REFERENCE_GENES_BY_SYMBOL,
    REFERENCE_GENES_BY_SYMBOL_DOMAINS,
    REFERENCE_GENES_BY_SYMBOL_TRANSCRIPTS,
)
from .errors import McpToolError
from .shaping import apply_budget

_HARD_CAP = 80_000

#: Genome assemblies the gene-context tool advertises. Constrains the param to a
#: schema-visible enum and — unlike before — rejects an unknown build at
#: validation time instead of silently forwarding it to the backend (which
#: defaults to GRCh38 for any value, masking the typo). Kept in lockstep with
#: :data:`GENOME_BUILDS` by a drift-guard test.
GENOME_BUILDS = ("GRCh38", "GRCh37")
GenomeBuild = Literal["GRCh38", "GRCh37"]

# Internal DB artifacts an LLM never needs. Stripped from every mode EXCEPT
# ``full`` (full = complete provenance record). A row ``id`` is a server-internal
# UUID with zero research value; the stable, citable handle is the ``uri`` plus
# the biological accessions (ensembl_id, transcript_id, pfam_id, …) which are
# always kept. ``created_at``/``updated_at`` are seeding timestamps.
_NOISE_FIELDS = ("id", "created_at", "updated_at")


def _strip_noise(record: dict[str, Any]) -> dict[str, Any]:
    """Return *record* without internal UUID/timestamp keys (non-mutating)."""
    return {k: v for k, v in record.items() if k not in _NOISE_FIELDS}


def _dedupe_transcripts(transcripts: list[Any]) -> list[dict[str, Any]]:
    """Collapse the transcript list to one entry per stable ``transcript_id``.

    The reference API can return the same transcript more than once (the gene
    record embeds a transcripts block AND the standalone /transcripts endpoint
    repeats it). Dedupe by ``transcript_id`` — the stable accession — keeping
    first-seen order. Rows without a ``transcript_id`` are kept as-is (no stable
    key to dedupe on).
    """
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for tx in transcripts:
        if not isinstance(tx, dict):
            continue
        key = tx.get("transcript_id")
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        deduped.append(tx)
    return deduped


async def get_gene_context(
    client: ApiClient,
    gene_symbol: str = "HNF1B",
    genome_build: str = "GRCh38",
    include_transcripts: bool = True,
    include_domains: bool = True,
    include_exons: bool = False,
    response_mode: str = "compact",
) -> dict[str, Any]:
    """Fetch gene context from the HNF1B-db reference API.

    Args:
        client: The shared :class:`ApiClient` instance.
        gene_symbol: HGNC gene symbol to look up.  Defaults to ``"HNF1B"``.
        genome_build: Genome assembly to request (e.g. ``"GRCh38"``).
        include_transcripts: When *True*, fetch and include the transcripts
            list from ``/reference/genes/{gene_symbol}/transcripts``.
        include_domains: When *True*, fetch and include the protein-domain
            list from ``/reference/genes/{gene_symbol}/domains``.
        include_exons: When *False* (default), each transcript's full ``exons``
            array is dropped but the cheap ``exon_count`` scalar is kept. When
            *True*, the per-transcript ``exons`` arrays are returned in full.
        response_mode: One of ``minimal``, ``compact``, ``standard``, ``full``;
            controls the char budget used to trim transcripts/domains, and
            whether internal provenance (UUIDs/timestamps) is retained. Internal
            ``id``/``created_at``/``updated_at`` fields are stripped from every
            mode except ``full``; the gene's nested duplicate transcript block is
            always removed (the standalone ``transcripts`` list is canonical).

    Returns:
        A plain dict with the following keys:

        - ``gene`` – the GeneDetailSchema dict (internal id/timestamps stripped
          outside ``full`` mode; its redundant nested ``transcripts`` block is
          always removed).
        - ``transcripts`` – de-duplicated list of transcript dicts (only when
          *include_transcripts* is ``True``). Each carries ``exon_count``; the
          full ``exons`` array is present only when *include_exons* is ``True``.
        - ``domains`` – list of protein-domain dicts (only when
          *include_domains* is ``True``).
        - ``uri`` – a stable ``hnf1b://gene/{gene_symbol}`` identifier.

    Raises:
        McpToolError: ``invalid_input`` when *genome_build* is not one of
            :data:`GENOME_BUILDS`; ``not_found`` when the gene is absent.
    """
    if genome_build not in GENOME_BUILDS:
        raise McpToolError(
            "invalid_input",
            f"genome_build must be one of {list(GENOME_BUILDS)}",
            argument="genome_build",
            choices=list(GENOME_BUILDS),
        )
    params: dict[str, Any] = {"genome_build": genome_build}

    try:
        gene: dict[str, Any] = await client.get(
            build_path(REFERENCE_GENES_BY_SYMBOL, symbol=gene_symbol), params=params
        )
    except McpToolError as exc:
        # The shared client raises a generic, value-less not_found on 404. Re-raise
        # the rich form (field + offending symbol) to match get_variant, so callers
        # learn WHICH gene was missing. Any other error propagates unchanged.
        if exc.code == "not_found":
            raise McpToolError(
                "not_found",
                f"gene '{gene_symbol}' not found",
                field="gene_symbol",
            ) from exc
        raise

    is_full = response_mode == "full"

    # The gene record embeds a redundant nested transcripts block that the
    # standalone /transcripts endpoint already returns in full — always drop it
    # so the same data is not shipped twice. Outside full mode also strip the
    # internal id/timestamp noise.
    gene_shaped = dict(gene)
    gene_shaped.pop("transcripts", None)
    if not is_full:
        gene_shaped = _strip_noise(gene_shaped)

    result: dict[str, Any] = {
        "gene": gene_shaped,
        "uri": f"hnf1b://gene/{gene_symbol}",
    }

    if include_transcripts:
        raw_transcripts: list[Any] = await client.get(
            build_path(REFERENCE_GENES_BY_SYMBOL_TRANSCRIPTS, symbol=gene_symbol),
            params=params,
        )
        transcripts: list[dict[str, Any]] = []
        for tx in _dedupe_transcripts(raw_transcripts):
            shaped_tx = tx if is_full else _strip_noise(tx)
            if not include_exons:
                # Drop the (verbose, UUID-heavy) exon array but keep the cheap
                # exon_count scalar so the count stays available without the cost.
                shaped_tx = {k: v for k, v in shaped_tx.items() if k != "exons"}
            elif not is_full and isinstance(shaped_tx.get("exons"), list):
                shaped_tx = {
                    **shaped_tx,
                    "exons": [_strip_noise(e) for e in shaped_tx["exons"]],
                }
            transcripts.append(shaped_tx)
        result["transcripts"] = transcripts

    if include_domains:
        domains_response: dict[str, Any] = await client.get(
            build_path(REFERENCE_GENES_BY_SYMBOL_DOMAINS, symbol=gene_symbol),
            params=params,
        )
        domains: list[Any] = domains_response.get("domains", [])
        if not is_full:
            domains = [_strip_noise(d) if isinstance(d, dict) else d for d in domains]
        result["domains"] = domains

    # Distinguish "no reference data populated" from "this gene genuinely has
    # none". Empty transcripts/domains or null cross-refs almost always mean the
    # backend's reference tables were not seeded for this gene — say so, so the
    # caller does not report "HNF1B has no protein domains".
    gene_obj = result.get("gene") or {}
    missing: list[str] = []
    if include_transcripts and not result.get("transcripts"):
        missing.append("transcripts")
    if include_domains and not result.get("domains"):
        missing.append("domains")
    if not any(gene_obj.get(k) for k in ("hgnc_id", "ncbi_gene_id", "omim_id")):
        missing.append("cross_references")
    if missing:
        result["reference_data_status"] = (
            "Reference enrichment is unavailable for "
            f"{', '.join(missing)} on this backend instance — this reflects an"
            " unseeded reference dataset, not an assertion that none exist."
            " Re-run the HNF1B reference importer or point the server at a"
            " fully-seeded backend."
        )

    # Token-cost control: trim the (potentially long) transcript/domain lists to
    # the response_mode budget rather than returning them unbounded.
    max_chars = min(char_budget(response_mode), _HARD_CAP)
    result, dropped = apply_budget(result, max_chars, ["transcripts", "domains"])
    if dropped is not None:
        result["_dropped"] = dropped

    return result
