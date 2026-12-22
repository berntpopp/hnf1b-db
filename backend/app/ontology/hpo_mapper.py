"""HPO term mapping for phenotypic features."""

import logging
from collections.abc import Iterable, Mapping
from typing import Any, Dict, Optional

from app.ontology.conformance import OntologySourceError, check_source_row

logger = logging.getLogger(__name__)

# A header-valid snapshot may carry an all-placeholder row; it names no term.
_PLACEHOLDERS = {"", "nr", "not reported", "na", "n/a", "not applicable", "nan"}


def _text(value: Any) -> str:
    """Return a stripped cell value, treating placeholders as empty."""
    text = "" if value is None else str(value).strip()
    return "" if text.casefold() in _PLACEHOLDERS else text


class HPOMapper:
    """Maps phenotype categories to HPO terms."""

    def __init__(
        self,
        mappings: Optional[Dict[str, Dict[str, str]]] = None,
    ):
        """Initialize with default or provided HPO mappings.

        Args:
            mappings: Optional pre-configured mappings. If None, uses defaults.
        """
        self.hpo_mappings = mappings if mappings else self._init_default_hpo_mappings()

    def _init_default_hpo_mappings(self) -> Dict[str, Dict[str, str]]:
        """Initialize default HPO term mappings for phenotypes.

        These are canonical labels from the HPO ontology.
        """
        return {
            # Kidney phenotypes
            "chronic kidney disease": {
                "id": "HP:0012622",
                "label": "Chronic kidney disease",
            },
            "stage 1 chronic kidney disease": {
                "id": "HP:0012623",
                "label": "Stage 1 chronic kidney disease",
            },
            "stage 2 chronic kidney disease": {
                "id": "HP:0012624",
                "label": "Stage 2 chronic kidney disease",
            },
            "stage 3 chronic kidney disease": {
                "id": "HP:0012625",
                "label": "Stage 3 chronic kidney disease",
            },
            "stage 4 chronic kidney disease": {
                "id": "HP:0012626",
                "label": "Stage 4 chronic kidney disease",
            },
            "stage 5 chronic kidney disease": {
                "id": "HP:0003774",
                "label": "Stage 5 chronic kidney disease",
            },
            "renalcysts": {"id": "HP:0000107", "label": "Renal cyst"},
            "renalhypoplasia": {"id": "HP:0000089", "label": "Renal hypoplasia"},
            "solitarykidney": {
                # HP:0004729 is "Acute tubulointerstitial nephritis", not
                # "Solitary functioning kidney" -- T8. The sheet maps
                # SolitaryKidney -> HP:0000122 "Unilateral renal agenesis"
                # (corpus stores it 583x); verified against HPO 2026-06-23.
                "id": "HP:0000122",
                "label": "Unilateral renal agenesis",
            },
            "multicysticdysplastickidney": {
                "id": "HP:0000003",
                "label": "Multicystic kidney dysplasia",
            },
            "hyperechogenicity": {
                # HP:0010935 does not exist in current HPO and appears in zero
                # stored records; the sheet-driven path is authoritative. The
                # correct term is HP:0033132 — note HP:0033133, which the source
                # sheet names, is "Renal cortical hypoechogeneity", the opposite
                # finding. Verified against HPO 2026-06-23.
                "id": "HP:0033132",
                "label": "Renal cortical hyperechogenicity",
            },
            "urinarytractmalformation": {
                "id": "HP:0000079",
                "label": "Abnormality of the urinary system",
            },
            "antenatalrenalabnormalities": {
                # HP:0010945 is "Fetal pyelectasis", not "Fetal renal
                # anomaly" -- T10. The sheet maps AntenatalRenalAbnormalities
                # -> HP:0012210 "Abnormal renal morphology" (corpus stores it
                # 261x); verified against HPO 2026-06-23.
                "id": "HP:0012210",
                "label": "Abnormal renal morphology",
            },
            "multiple glomerular cysts": {
                "id": "HP:0100611",
                "label": "Multiple glomerular cysts",
            },
            "oligomeganephronia": {
                # HP:0004719 is "Hyperechogenic kidneys", not
                # "Oligomeganephronia" -- T9. The correct id is the Orphanet
                # entry the sheet and corpus actually use, ORPHA:2260.
                "id": "ORPHA:2260",
                "label": "Oligomeganephronia",
            },
            # Metabolic phenotypes
            "hypomagnesemia": {"id": "HP:0002917", "label": "Hypomagnesemia"},
            "hyperuricemia": {"id": "HP:0002149", "label": "Hyperuricemia"},
            "gout": {"id": "HP:0001997", "label": "Gout"},
            "hypokalemia": {"id": "HP:0002900", "label": "Hypokalemia"},
            "hyperparathyroidism": {"id": "HP:0000843", "label": "Hyperparathyroidism"},
            # Diabetes/Pancreas
            "mody": {
                "id": "HP:0004904",
                "label": "Maturity-onset diabetes of the young",
            },
            "pancreatichypoplasia": {
                # HP:0100575 is "Neoplasm of the gallbladder", not
                # "Pancreatic hypoplasia" -- T11. The correct id for
                # "Pancreatic hypoplasia" is HP:0002594 (corpus stores it
                # 206x); verified against HPO 2026-06-23.
                "id": "HP:0002594",
                "label": "Pancreatic hypoplasia",
            },
            "exocrinepancreaticinsufficiency": {
                "id": "HP:0001738",
                "label": "Exocrine pancreatic insufficiency",
            },
            # Liver
            "abnormalliverphysiology": {
                "id": "HP:0031865",
                "label": "Abnormal liver physiology",
            },
            "elevatedhepatictransaminase": {
                "id": "HP:0002910",
                "label": "Elevated hepatic transaminase",
            },
            # Genital
            "genitaltractabnormality": {
                "id": "HP:0000078",
                "label": "Abnormality of the genital system",
            },
            # Developmental
            "neurodevelopmentaldisorder": {
                "id": "HP:0012759",
                "label": "Neurodevelopmental abnormality",
            },
            "mentaldisease": {
                "id": "HP:0000708",
                "label": "Behavioral abnormality",
            },
            "dysmorphicfeatures": {
                "id": "HP:0001999",
                "label": "Abnormal facial shape",
            },
            "shortstature": {"id": "HP:0004322", "label": "Short stature"},
            "prematurebirth": {"id": "HP:0001622", "label": "Premature birth"},
            # Neurological
            "brainabnormality": {
                "id": "HP:0012443",
                "label": "Abnormality of brain morphology",
            },
            "seizures": {"id": "HP:0001250", "label": "Seizures"},
            # Other systems
            "eyeabnormality": {"id": "HP:0000478", "label": "Abnormality of the eye"},
            "congenitalcardiacanomalies": {
                "id": "HP:0001627",
                "label": "Abnormal heart morphology",
            },
            "musculoskeletalfeatures": {
                "id": "HP:0033127",
                "label": "Abnormality of the musculoskeletal system",
            },
        }

    def build_from_rows(self, rows: Iterable[Mapping[str, Any]]) -> None:
        """Build HPO mappings from the rows of the Phenotypes sheet.

        Each row's identifier is checked against its own description via A1
        (`check_source_row`, spec §3.3) before the mapping is used — the
        description is a field label normalisation never touches, so it is
        what catches a wrong identifier whose label has already been made to
        agree with it. This is the check that would have failed the import
        that produced HP:0033133; see
        docs/ontology-defect-report-2026-07-30.md §4.1. Every offending row
        is collected and reported together, not just the first, so one
        failed import tells a curator everything that needs fixing.

        Args:
            rows: Phenotypes sheet rows keyed by header. Without any usable
                row the current mappings are kept.

        Raises:
            OntologySourceError: if any row's identifier is not corroborated
                by its own description (or, absent a description, its own
                name) — see `app.ontology.conformance.check_source_row`.
        """
        mappings: Dict[str, Dict[str, str]] = {}
        violations: list[str] = []
        for row in rows:
            category = _text(row.get("phenotype_category"))
            hpo_id = _text(row.get("phenotype_id"))
            source_label = _text(row.get("phenotype_name"))
            if not category or not hpo_id:
                continue
            violation = check_source_row(
                hpo_id, source_label, _text(row.get("phenotype_description"))
            )
            if violation:
                violations.append(violation)

            # The curator's name is written verbatim. Rewriting it to agree
            # with the identifier is what inverted HP:0033133 across 460
            # features; see docs/ontology-defect-report-2026-07-30.md §4.1.
            # A name that disagrees with its identifier is a defect for a
            # human to resolve — check_source_row (above) is what catches
            # it at import time.
            term = {"id": hpo_id, "label": source_label or category}
            mappings[self.normalize_key(category)] = term
            if source_label:
                # Lets a cell value such as "Stage 1" resolve by name.
                mappings[self.normalize_key(source_label)] = term

        if violations:
            raise OntologySourceError(
                "Curation sheet rows name a term their identifier does not "
                "denote:\n" + "\n".join(violations)
            )
        if not mappings:
            logger.warning("No phenotype rows provided, keeping current mappings")
            return
        self.hpo_mappings = mappings
        logger.info("Built HPO mappings for %d phenotypes", len(mappings))

    @staticmethod
    def normalize_key(key: str) -> str:
        """Return the lookup form of a phenotype key: lowercase, no separators."""
        return key.strip().lower().replace(" ", "").replace("_", "")

    def get_hpo_term(self, phenotype_key: str) -> Optional[Dict[str, str]]:
        """Return the ``id``/``label`` mapping for a normalized key, if known."""
        return self.hpo_mappings.get(phenotype_key)
