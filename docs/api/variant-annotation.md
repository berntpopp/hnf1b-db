# Variant Annotation API

Check, annotate and convert variant notations. Annotations come from
[Ensembl VEP](https://www.ensembl.org/info/docs/tools/vep/index.html), conversions from
the Ensembl Variant Recoder, both on GRCh38. The endpoints accept variants of any
human gene.

| Endpoint | Input | Purpose |
|---|---|---|
| [`POST /variants/validate`](#validate) | JSON body | Check a notation |
| [`POST /variants/annotate`](#annotate) | `?variant=` | Consequence, CADD score, gnomAD frequency |
| [`POST /variants/recode`](#recode) | `?variant=` | Convert between notations |
| [`POST /variants/recode/batch`](#recode-many-variants) | JSON body | Convert up to 200 variants |
| [`GET /variants/suggest/{text}`](#suggest) | Path | Examples and format hints for a text field |

The base URL is `/api/v2`, for example `http://localhost:8000/api/v2` in development.
The endpoints are public and need no token. The running server documents the same
endpoints at `/api/v2/docs`.

## Notations

| Notation | Example | validate | annotate | recode |
|---|---|---|---|---|
| HGVS coding | `NM_000458.4:c.544+1G>A` | yes | yes | yes |
| HGVS genomic | `NC_000017.11:g.37739439C>T` | yes | yes | yes |
| HGVS protein | `NP_000449.1:p.Arg181Ter` | yes | if Ensembl can map it | if Ensembl can map it |
| VCF style | `17-37739439-C-T`, `chr17-37739439-C-T` | format only | yes | yes |
| rsID | `rs1568670479` | no | yes | yes |
| CNV | `17:36459258-37832869:DEL` | format only | no | no |

A notation can have up to 500 characters.

HGVS notations contain `+` and `>`. In a URL, `+` means a space, so encode the
`variant` parameter. With curl, use `-G --data-urlencode` as below. A bare
`?variant=NM_000458.4:c.544+1G>A` is answered with 400.

## Validate

```bash
curl -X POST http://localhost:8000/api/v2/variants/validate \
  -H "Content-Type: application/json" \
  -d '{"notation": "NM_000458.4:c.544+1G>A"}'
```

```json
{
  "is_valid": true,
  "notation": "NM_000458.4:c.544+1G>A",
  "notation_type": "hgvs.c",
  "errors": [],
  "suggestions": [],
  "vep_annotation": {
    "most_severe_consequence": "splice_donor_variant"
  },
  "standardized_formats": {
    "hgvs_c": "ENST00000617811.5:c.544+1G>A",
    "hgvs_p": null,
    "consequence": "splice_donor_variant",
    "gene": "HNF1B",
    "transcript": "ENST00000617811"
  }
}
```

`vep_annotation` is the complete VEP result; it is shortened here.

| Body field | |
|---|---|
| `notation` | Required |
| `notation_type` | Optional: `hgvs.c`, `hgvs.p`, `hgvs.g`, `vcf` or `cnv`. Detected when missing. |

An invalid notation is also answered with 200:

```bash
curl -X POST http://localhost:8000/api/v2/variants/validate \
  -H "Content-Type: application/json" \
  -d '{"notation": "17:37739439:C:T"}'
```

```json
{
  "is_valid": false,
  "notation": "17:37739439:C:T",
  "notation_type": "unknown",
  "errors": ["Could not recognize variant format: 17:37739439:C:T"],
  "suggestions": [
    "For VCF format, use: chr17-37739439-C-T",
    "For HGVS genomic, use: NC_000017.11:g.37739439C>T",
    "Similar valid formats: NC_000017.11:g.37739439C>T"
  ],
  "vep_annotation": null,
  "standardized_formats": null
}
```

**`is_valid: true` can mean that only the format is correct.** Ensembl has confirmed
the variant only if `vep_annotation` is not null. For an HGVS notation, `suggestions`
says why it is null:

- `Ensembl VEP does not accept this notation. Check the transcript and the reference base.`
- `VEP service temporarily unavailable: only the format was checked`

## Annotate

```bash
curl -G -X POST http://localhost:8000/api/v2/variants/annotate \
  --data-urlencode "variant=NM_000458.4:c.544+1G>A"
```

```json
{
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
  "hgvsp": null,
  "cadd_score": 34,
  "gnomad_af": null,
  "full_annotation": {
    "most_severe_consequence": "splice_donor_variant"
  }
}
```

| Field | |
|---|---|
| `most_severe_consequence` | [Sequence Ontology](http://www.sequenceontology.org/) term, the most severe over **all** transcripts |
| `impact`, `gene_symbol`, `gene_id`, `transcript_id`, `hgvsc`, `hgvsp`, `cadd_score` | From one transcript: MANE Select, else the canonical one, else the first |
| `position`, `allele_string` | Start on GRCh38, and the alleles on the strand of the input. HNF1B is on the minus strand, so `c.` input gives `G/A` and VCF input `C/T`. |
| `cadd_score` | CADD PHRED score, or null |
| `gnomad_af` | gnomAD allele frequency from the exomes, else the genomes. Null means that VEP reports none, not that it is zero. |
| `full_annotation` | The complete VEP result, shortened here |

## Recode

```bash
curl -G -X POST http://localhost:8000/api/v2/variants/recode \
  --data-urlencode "variant=rs1568670479"
```

```json
{
  "input": "rs1568670479",
  "hgvsg": ["NC_000017.11:g.37739439C>T"],
  "hgvsc": [
    "NM_000458.4:c.544+1G>A",
    "NM_001165923.4:c.544+1G>A",
    "NM_001304286.2:c.544+1G>A",
    "NM_001411100.1:c.544+1G>A"
  ],
  "hgvsp": [],
  "spdi": ["NC_000017.11:37739438:C:T"],
  "vcf_string": "17-37739439-C-T",
  "id": ["rs1568670479", "CS011060", "CS031000", "CS067124"],
  "full_response": {
    "vcf_string": "17-37739439-C-T"
  }
}
```

An rsID can stand for several alleles. The lists then contain the notations of all of
them, and `vcf_string` is the first one. `full_response.alleles` has the notations per
allele.

### Recode many variants

```bash
curl -X POST http://localhost:8000/api/v2/variants/recode/batch \
  -H "Content-Type: application/json" \
  -d '{"variants": ["rs1568670479", "invalid_variant"]}'
```

```json
{
  "results": {
    "rs1568670479": {
      "input": "rs1568670479",
      "hgvsg": ["NC_000017.11:g.37739439C>T"],
      "vcf_string": "17-37739439-C-T"
    },
    "invalid_variant": null
  },
  "success_count": 1,
  "failed_count": 1
}
```

Each result has the fields of `full_response` above; it is shortened here. A variant
that Ensembl does not know is `null`. `"include_vcf": false` leaves `vcf_string` empty.
More than 200 variants are answered with 400.

## Suggest

```bash
curl http://localhost:8000/api/v2/variants/suggest/c.544
```

```json
{
  "query": "c.544",
  "suggestions": ["NM_000458.4:c.544+1G>A", "NM_000458.4:c.544C>T"]
}
```

The text is compared with a short built-in list of HNF1B examples, not with the
database. To search the database, use the [variant search](VARIANT_SEARCH.md). If
nothing matches, the answer is a format hint such as `Format: NM_000458.4:c.123A>G`, or
an empty list.

## Errors

Errors have this form. `request_id` is also sent as the `X-Request-ID` header.

```json
{
  "detail": "Ensembl is not available at the moment. Please try again later.",
  "error_code": "http_503",
  "request_id": "987bb2c9-33b4-4cac-a1ac-3bef43511295"
}
```

| Status | Meaning | What to do |
|---|---|---|
| 400 | Ensembl does not accept the variant, or the batch is too large | Check the notation, the transcript version and the reference base |
| 422 | `variant` or `notation` is missing or too long | `annotate` and `recode` read the query string, not the body |
| 429 | More than 5 requests in one second from one client address | Wait for the seconds in the `Retry-After` header |
| 503 | Ensembl did not answer or its quota is used up. The variant may be valid. | Try again after the seconds in `Retry-After` |

`validate` does not return 503. It checks the format and says so in `suggestions`.

The limit of 5 requests per second is shared by all rate-limited endpoints of the API;
`suggest` is not limited. In a 429 response `detail` is an object:

```json
{
  "detail": {
    "error": "Rate limit exceeded",
    "message": "Maximum 5 requests per 1 seconds allowed",
    "retry_after": 1,
    "current_count": 7
  },
  "error_code": "http_429",
  "request_id": "fec46261-87d6-424e-9a74-56f7372f04cf"
}
```

The server sends at most 15 requests per second to Ensembl, tries a failed request up to
3 times and keeps answers in Redis for 24 hours. These values are in
`backend/config.yaml` (`rate_limiting`, `external_apis.vep`).

## Python example

```python
import time

import requests

BASE_URL = "http://localhost:8000/api/v2"


def annotate(variant: str) -> dict:
    """Annotate one variant, waiting when the server asks for it."""
    for _ in range(3):
        response = requests.post(
            f"{BASE_URL}/variants/annotate", params={"variant": variant}, timeout=120
        )
        if response.status_code not in (429, 503):
            break
        time.sleep(int(response.headers["Retry-After"]))
    response.raise_for_status()
    return response.json()


result = annotate("NM_000458.4:c.544+1G>A")
print(result["gene_symbol"], result["most_severe_consequence"], result["cadd_score"])
```

`requests` encodes `params` correctly.

## See also

- [User guide](../user-guide/variant-annotation.md): which endpoint to use and how to read the result
- [Variant search](VARIANT_SEARCH.md): variants of the published individuals
- Code: `backend/app/variant_validator_endpoint/`, tests: `backend/tests/test_variant_validator_api_integration.py`
