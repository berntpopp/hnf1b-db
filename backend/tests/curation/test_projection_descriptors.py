"""Variant descriptors and cited publications survive projection without loss."""

import itertools

import pytest
from google.protobuf.json_format import ParseDict
from phenopackets import Phenopacket

from app.phenopackets.curation.models import (
    ClassificationObservation,
    ObservedValue,
    PublicationObservation,
    ReportObservation,
    SourceManifestRef,
    SubjectObservation,
    VariantObservation,
)
from app.phenopackets.curation.projection import project_individual


def _stated(value: str) -> ObservedValue[str]:
    return ObservedValue(raw=value, source_status="stated", value=value)


def _report(
    identifier: str,
    *,
    descriptor: dict | None = None,
    classification: ClassificationObservation | None = None,
    publication: PublicationObservation | None = None,
) -> ReportObservation:
    return ReportObservation(
        observation_id=identifier,
        origin="manual",
        source=SourceManifestRef(
            provider="manual", dataset_id="d", sheet="s", manifest_sha256="sha256:m"
        ),
        identifiers=SubjectObservation(
            individual_id="317", source_subject_id="s-317", report_id=identifier
        ),
        variant=VariantObservation(normalized=descriptor) if descriptor else None,
        classification=classification,
        publication=publication,
    )


def _descriptor(**fields) -> dict:
    return {
        "id": "ga4gh:VA.same",
        "variation": {"text": {"definition": "NC_000017.11:1:1:C"}},
        **fields,
    }


def _genomic(result) -> dict:
    (interpretation,) = result.phenopacket["interpretations"]
    (genomic,) = interpretation["diagnosis"]["genomicInterpretations"]
    return genomic


def test_reports_describing_one_allele_differently_merge_into_one_descriptor():
    """Two papers rarely label one allele identically; neither may abort the case."""
    vcf = {"syntax": "vcf", "value": "chr17-2-G-C"}
    coding = {"syntax": "hgvs.c", "value": "c.406C>G"}
    reports = [
        _report("a", descriptor=_descriptor(label="first", expressions=[vcf])),
        _report(
            "b",
            descriptor=_descriptor(
                label="second", description="as published", expressions=[vcf, coding]
            ),
        ),
        _report("c", descriptor=_descriptor()),
    ]

    outputs = [
        project_individual(list(order), [], algorithm_version="1.0")
        for order in itertools.permutations(reports)
    ]

    assert len({output.output_digest for output in outputs}) == 1
    descriptor = _genomic(outputs[0])["variantInterpretation"]["variationDescriptor"]
    assert descriptor == {
        "id": "ga4gh:VA.same",
        "label": "first",
        "description": "as published",
        "expressions": [vcf, coding],
        "variation": {"text": {"definition": "NC_000017.11:1:1:C"}},
    }


def test_descriptor_projection_is_accepted_by_the_ga4gh_parser():
    descriptor = {
        "id": "var:HNF1B:17:100-300:DEL",
        "label": "201bp deletion",
        "geneContext": {"valueId": "HGNC:11630", "symbol": "HNF1B"},
        "expressions": [{"syntax": "ga4gh", "value": "17:100-300:DEL"}],
        "structuralType": {"id": "SO:0000159", "label": "deletion"},
        "moleculeContext": "genomic",
        "variation": {"text": {"definition": "17:100-300:DEL"}},
    }
    result = project_individual(
        [_report("a", descriptor=descriptor)], [], algorithm_version="1.0"
    )
    parsed = ParseDict(result.phenopacket, Phenopacket())
    parsed_descriptor = (
        parsed.interpretations[0]
        .diagnosis.genomic_interpretations[0]
        .variant_interpretation.variation_descriptor
    )
    assert parsed_descriptor.gene_context.value_id == "HGNC:11630"
    assert parsed_descriptor.structural_type.id == "SO:0000159"


@pytest.mark.parametrize("identifier", ["var:PKD1:c.1A>G", "ga4gh:SL.abc", "c.1A>G"])
def test_descriptor_identifiers_stay_closed(identifier):
    with pytest.raises(ValueError, match="descriptor id"):
        _report("a", descriptor={**_descriptor(), "id": identifier})


def test_unstated_verdict_is_explicit_so_contribution_is_not_read_as_pathogenicity():
    """Readers use COALESCE(acmg, interpretationStatus); absence reads CAUSATIVE."""
    result = project_individual(
        [
            _report(
                "a",
                descriptor=_descriptor(),
                classification=ClassificationObservation(
                    contribution=_stated("CAUSATIVE")
                ),
            )
        ],
        [],
        algorithm_version="1.0",
    )
    genomic = _genomic(result)
    assert genomic["interpretationStatus"] == "CAUSATIVE"
    assert (
        genomic["variantInterpretation"]["acmgPathogenicityClassification"]
        == "NOT_PROVIDED"
    )


def _references(*publications: PublicationObservation) -> list[dict]:
    result = project_individual(
        [
            _report(f"r{index}", publication=publication)
            for index, publication in enumerate(publications)
        ],
        [],
        algorithm_version="1.0",
    )
    ParseDict(result.phenopacket, Phenopacket())
    return result.phenopacket["metaData"]["externalReferences"]


def test_cited_publications_keep_their_type():
    """Publication statistics read the type from ``externalReferences.reference``."""
    typed = PublicationObservation(
        pmid="1", doi="10.1/x", publication_type=_stated("case_series")
    )
    untyped = PublicationObservation(pmid="1")
    assert _references(typed, untyped) == [
        {"id": "DOI:10.1/x", "reference": "case_series"},
        {"id": "PMID:1", "reference": "case_series"},
    ]


def test_disagreeing_publication_types_leave_the_type_unstated():
    assert _references(
        PublicationObservation(pmid="1", publication_type=_stated("case_series")),
        PublicationObservation(pmid="1", publication_type=_stated("review")),
    ) == [{"id": "PMID:1"}]
