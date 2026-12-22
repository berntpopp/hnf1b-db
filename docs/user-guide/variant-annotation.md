# Variant Annotation: User Guide

How to check a variant from a report, find out what it does and convert it to another
notation. Requests, all response fields and errors are in the
[API reference](../api/variant-annotation.md).

The results are for research use. They are predictions, not a classification of the
variant.

## Before you start

- You need no account. The examples use `http://localhost:8000`; replace it with the
  address of your server.
- All coordinates are GRCh38. Convert GRCh37 (hg19) coordinates first, or use the HGVS
  notation from the report.
- Write HGVS notations with the transcript and its version: `NM_000458.4:c.544+1G>A`.

## Which request do I need?

| I have | I want | Use |
|---|---|---|
| A notation from a report | To know if it is written correctly | [`validate`](../api/variant-annotation.md#validate) |
| A variant | Consequence, CADD score, population frequency | [`annotate`](../api/variant-annotation.md#annotate) |
| An rsID or VCF line | The HGVS notation, or the reverse | [`recode`](../api/variant-annotation.md#recode) |
| A list of variants | The same for all of them | [`recode/batch`](../api/variant-annotation.md#recode-many-variants) |
| A gene, a class or a protein region | Variants of the individuals in the database | [Variant search](../api/VARIANT_SEARCH.md) |

## Example: a splice variant from a report

1. Check the notation:

   ```bash
   curl -X POST http://localhost:8000/api/v2/variants/validate \
     -H "Content-Type: application/json" \
     -d '{"notation": "NM_000458.4:c.544+1G>A"}'
   ```

   `is_valid` is `true` and `vep_annotation` is filled, so Ensembl knows the variant. If
   `is_valid` is `false`, `suggestions` shows how to write it.

2. Annotate it:

   ```bash
   curl -G -X POST http://localhost:8000/api/v2/variants/annotate \
     --data-urlencode "variant=NM_000458.4:c.544+1G>A"
   ```

3. Read the result:

   | Field | Value | Meaning |
   |---|---|---|
   | `most_severe_consequence` | `splice_donor_variant` | Changes the first base of the intron after exon 2, where splicing starts |
   | `impact` | `HIGH` | VEP expects a strong effect on the protein |
   | `cadd_score` | `34` | Among the 0.1 % of substitutions predicted to be most harmful |
   | `gnomad_af` | `null` | VEP reports no gnomAD frequency |

## Reading the result

**Impact** is a fixed grouping of consequences by Ensembl. It says nothing about the
disease.

| Impact | Typical consequences |
|---|---|
| `HIGH` | `stop_gained`, `frameshift_variant`, `splice_donor_variant`, `splice_acceptor_variant` |
| `MODERATE` | `missense_variant`, `inframe_deletion` |
| `LOW` | `synonymous_variant`, `splice_region_variant` |
| `MODIFIER` | `intron_variant`, `3_prime_UTR_variant` |

**CADD score** ranks a substitution among all possible ones: 10 is the top 10 %, 20 the
top 1 %, 30 the top 0.1 %.

**gnomAD frequency** is the share of alleles in the general population: 0.0001 is 1 in
10,000 alleles. A common variant is unlikely to cause a rare disease. `null` means that
no frequency was reported, for example because the variant was never seen.

To classify a variant, use the
[ACMG/AMP guidelines](https://pubmed.ncbi.nlm.nih.gov/25741868/). They also need evidence
that is not here, such as segregation, functional studies and the phenotype.

## Questions

**The answer is 400.** Ensembl does not accept the variant. Check the transcript version,
that the reference base is right, and that coordinates are GRCh38. If you typed the URL
yourself, the `+` in the notation must be encoded; use `--data-urlencode`.

**The answer is 503.** Ensembl is not available. This says nothing about your variant. Try
again later.

**The answer is 429.** You sent more than 5 requests in a second. Wait a second. For
conversions, send one batch request.

**Validation says `true`, but there is no annotation.** Only the format is correct. The
text in `suggestions` says whether Ensembl rejected the variant or was not available.

**Can I annotate a large deletion or duplication?** No. `validate` checks the format of a
CNV such as `17:36459258-37832869:DEL`, but `annotate` and `recode` do not accept it.

**Does it work for other genes?** Yes, for every human gene that Ensembl knows.

**Which transcript is used?** The MANE Select transcript, for HNF1B `NM_000458.4`
(`ENST00000617811`). `hgvsc` shows the Ensembl name; `recode` returns the RefSeq ones.
