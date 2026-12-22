"""Builders for small published cohorts used by the statistics tests."""

from __future__ import annotations

from typing import Any

CKD_3 = "HP:0012625"
CKD_5 = "HP:0003774"
CKD_ANY = "HP:0012622"
RENAL_CYSTS = "HP:0000107"

FRAMESHIFT = "c.443C>T|p.(Ser148LeufsTer5)"
MISSENSE = "c.443C>T|p.(Ser148Leu)"


def feature(term: str, *, excluded: bool = False, onset: Any = None) -> dict[str, Any]:
    """Build a phenotypicFeature; a string onset uses the flat importer shape."""
    result: dict[str, Any] = {"type": {"id": term, "label": term}, "excluded": excluded}
    if onset is not None:
        result["onset"] = (
            {"iso8601duration": onset} if isinstance(onset, str) else onset
        )
    return result


def variant(
    notation: str = MISSENSE,
    *,
    variant_id: str | None = None,
    status: str = "PATHOGENIC",
    vcf: str | None = None,
    impact: str | None = None,
    structural: str | None = None,
    length: int | None = None,
) -> dict[str, Any]:
    """Build an importer-shaped genomicInterpretation from ``"c.…|p.…"``."""
    c_dot, _, p_dot = notation.partition("|")
    expressions = []
    if c_dot:
        expressions.append({"syntax": "hgvs.c", "value": f"NM_000458.4:{c_dot}"})
    if p_dot:
        expressions.append({"syntax": "hgvs.p", "value": f"NP_000449.1:{p_dot}"})
    if vcf:
        expressions.append({"syntax": "vcf", "value": vcf})
    descriptor: dict[str, Any] = {
        "id": variant_id or f"var:HNF1B:{c_dot or p_dot or vcf}",
        "label": notation,
        "geneContext": {"symbol": "HNF1B"},
        "expressions": expressions,
        "extensions": [],
    }
    if impact:
        descriptor["extensions"].append(
            {"name": "vep_annotation", "value": {"impact": impact}}
        )
    if length:
        descriptor["extensions"].append(
            {"name": "coordinates", "value": {"length": length}}
        )
    if structural:
        descriptor["structuralType"] = {"label": structural}
    return {
        "interpretationStatus": status,
        "variantInterpretation": {"variationDescriptor": descriptor},
    }


def cnv(kind: str = "DEL", *, length: int = 1_373_612, **kwargs: Any) -> dict[str, Any]:
    """Build an importer-shaped 17q12 copy-number variant."""
    start = 36_459_258
    return variant(
        "",
        variant_id=f"var:HNF1B:17:{start}-{start + length - 1}:{kind}",
        vcf=f"17-{start}-{start + length - 1}-C-<{kind}>",
        structural="deletion" if kind == "DEL" else "duplication",
        **kwargs,
    )


def typed_variant(definition: str, acmg: str = "PATHOGENIC") -> dict[str, Any]:
    """Build a genomicInterpretation in the shape of ``curation/projection.py``."""
    return {
        "interpretationStatus": "CAUSATIVE",
        "variantInterpretation": {
            "acmgPathogenicityClassification": acmg,
            "variationDescriptor": {
                "id": "ga4gh:VA.test",
                "variation": {
                    "text": {"id": "ga4gh:VA.test", "definition": definition}
                },
            },
        },
    }


def record(
    *variants: dict[str, Any],
    features: list[dict[str, Any]] | None = None,
    age: Any = "P40Y",
) -> dict[str, Any]:
    """Build phenopacket content for one person."""
    content: dict[str, Any] = {
        "subject": {"id": "subject", "sex": "UNKNOWN_SEX"},
        "phenotypicFeatures": features or [],
        "interpretations": [{"diagnosis": {"genomicInterpretations": list(variants)}}],
    }
    if age is not None:
        content["subject"]["timeAtLastEncounter"] = (
            {"iso8601duration": age} if isinstance(age, str) else age
        )
    return content


async def publish(db_session, admin_user, records: list[dict[str, Any]], prefix="an"):
    """Insert each record as a published phenopacket with a head revision."""
    from app.phenopackets.models import Phenopacket, PhenopacketRevision

    packets = []
    for index, content in enumerate(records):
        packet_id = f"{prefix}-{index}"
        packet = Phenopacket(
            phenopacket_id=packet_id,
            phenopacket={"id": packet_id, **content},
            state="published",
            revision=1,
            created_by_id=admin_user.id,
            subject_sex="UNKNOWN_SEX",
        )
        db_session.add(packet)
        packets.append(packet)
    await db_session.flush()
    revisions = []
    for packet in packets:
        revision = PhenopacketRevision(
            record_id=packet.id,
            revision_number=1,
            state="published",
            content_jsonb=packet.phenopacket,
            change_reason="init",
            actor_id=admin_user.id,
            from_state=None,
            to_state="published",
            is_head_published=True,
        )
        db_session.add(revision)
        revisions.append(revision)
    await db_session.flush()
    for packet, revision in zip(packets, revisions, strict=True):
        packet.head_published_revision_id = revision.id
    await db_session.commit()
    return packets
