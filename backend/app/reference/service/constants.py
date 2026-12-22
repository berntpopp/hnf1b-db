"""Reference data constants (HNF1B domains, exons, Ensembl URLs).

Extracted during Wave 4 from the monolithic ``reference/service.py``.
"""

from __future__ import annotations

# Ensembl REST API settings
ENSEMBL_API_BASE = "https://rest.ensembl.org"
CHR17Q12_REGION = "17:36000000-39900000"

# Valid biotypes to import (exclude pseudogenes)
VALID_BIOTYPES = ["protein_coding", "lncRNA", "miRNA", "snRNA", "snoRNA"]

# HNF1B protein domains from UniProt P35680 (verified 2025-01-17)
HNF1B_DOMAINS = [
    {
        "name": "Dimerization Domain",
        "short_name": "Dim",
        "start": 1,
        "end": 31,
        "function": "Mediates homodimer or heterodimer formation",
        "source": "UniProt",
        "uniprot_id": "P35680",
    },
    {
        "name": "POU-Specific Domain",
        "short_name": "POU-S",
        # UniProt P35680: the POU-specific domain spans aa 90–173. The former
        # start=8 conflated the upstream dimerization region and disagreed with
        # the survival-analysis domain table (which uses 90–173).
        "start": 90,
        "end": 173,
        "function": "DNA binding (part 1)",
        "pfam_id": "PF00157",
        "interpro_id": "IPR000327",
        "source": "UniProt",
        "uniprot_id": "P35680",
    },
    {
        "name": "POU Homeodomain",
        "short_name": "POU-H",
        "start": 232,
        "end": 305,
        "function": "DNA binding (part 2)",
        "interpro_id": "IPR001356",
        "source": "UniProt",
        "uniprot_id": "P35680",
    },
    {
        "name": "Transactivation Domain",
        "short_name": "TAD",
        "start": 314,
        "end": 557,
        "function": "Transcriptional activation",
        "source": "UniProt",
        "uniprot_id": "P35680",
    },
]

# HNF1B on GRCh38, minus strand, positions 1-based and inclusive. The values are
# those of the MANE Select transcript NM_000458.4 (Ensembl ENST00000617811.5).
HNF1B_TRANSCRIPT_ID = "NM_000458.4"
HNF1B_PROTEIN_ID = "NP_000449.1"
HNF1B_START = 37686431
HNF1B_END = 37745059
HNF1B_CDS_START = 37687372
HNF1B_CDS_END = 37744884

# Exons in transcript order: exon 1 has the highest coordinates.
HNF1B_EXONS = [
    {"number": 1, "start": 37744541, "end": 37745059},
    {"number": 2, "start": 37739440, "end": 37739639},
    {"number": 3, "start": 37733557, "end": 37733821},
    {"number": 4, "start": 37731595, "end": 37731830},
    {"number": 5, "start": 37710503, "end": 37710663},
    {"number": 6, "start": 37704917, "end": 37705049},
    {"number": 7, "start": 37700983, "end": 37701177},
    {"number": 8, "start": 37699076, "end": 37699194},
    {"number": 9, "start": 37686431, "end": 37687392},
]
