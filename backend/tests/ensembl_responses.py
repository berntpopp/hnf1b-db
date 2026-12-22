"""Shortened recordings of real Ensembl REST responses.

Recorded from ``rest.ensembl.org``; only transcripts and synonyms were cut.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

_DIRECTORY = Path(__file__).parent / "fixtures" / "ensembl"
_VEP = json.loads((_DIRECTORY / "vep.json").read_text())
_RECODER = json.loads((_DIRECTORY / "variant_recoder.json").read_text())


def vep_result(name: str) -> Any:
    """Return the recorded VEP result *name*."""
    return copy.deepcopy(_VEP[name])


def recoder_response(variant: str) -> list[dict[str, Any]]:
    """Return what the recoder answers to *variant*.

    ``rs56116432`` has two alternate alleles and is also on a patch sequence.
    Every other input gets the entry of rs1568670479 (c.544+1G>A).
    """
    item = copy.deepcopy(_RECODER.get(variant, _RECODER["rs1568670479"]))
    for allele in item.values():
        allele["input"] = variant
    return [item]
