"""Phenopacket validation facade for backward compatibility.

This module provides a unified interface to the modular validation system.
It maintains backward compatibility with existing code while delegating
to specialized validators.

For new code, consider using the specific validators directly from:
    app.phenopackets.validation.schema_validator
    app.phenopackets.validation.variant_validator
    app.phenopackets.validation.ontology_validator
    app.phenopackets.validation.sanitizer
"""

import math
from functools import lru_cache
from typing import Any, Dict, Iterator, List, Optional, Tuple

from app.phenopackets.validation import (
    OntologyValidator,
    PhenopacketSanitizer,
    SchemaValidator,
    VariantValidator,
)

# Width of ``phenopackets.phenopacket_id`` and ``phenopackets.subject_id``.
MAX_IDENTIFIER_LENGTH = 100


@lru_cache(maxsize=1)
def _shared_schema_validator() -> SchemaValidator:
    """Build the JSON schema once; it is stateless and costs ~10-50 ms."""
    return SchemaValidator()


def _unstorable_values(value: Any, path: str = "") -> Iterator[str]:
    """Yield the paths of values PostgreSQL ``jsonb`` cannot represent."""
    if isinstance(value, dict):
        for key, nested in value.items():
            nested_path = f"{path}.{key}" if path else str(key)
            if isinstance(key, str) and _is_unstorable_text(key):
                yield path or "document"
            else:
                yield from _unstorable_values(nested, nested_path)
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            yield from _unstorable_values(nested, f"{path}.{index}")
    elif isinstance(value, str):
        if _is_unstorable_text(value):
            yield path
    elif isinstance(value, float) and not math.isfinite(value):
        yield path


def _is_unstorable_text(value: str) -> bool:
    """Return whether text holds a NUL or an unpaired surrogate."""
    if value.isascii():
        return "\x00" in value
    return any(char == "\x00" or "\ud800" <= char <= "\udfff" for char in value)


def storable_text(value: str) -> str:
    """Return ``value`` with characters PostgreSQL cannot store replaced."""
    if not _is_unstorable_text(value):
        return value
    return "".join("\ufffd" if _is_unstorable_text(char) else char for char in value)


def storage_errors(phenopacket: Dict[str, Any]) -> List[str]:
    """Return problems the database would otherwise report as a raw SQL error."""
    errors = [
        f"{path}: contains characters or numbers that cannot be stored"
        for path in _unstorable_values(phenopacket)
    ]
    subject = phenopacket.get("subject")
    subject_id = subject.get("id") if isinstance(subject, dict) else None
    for path, identifier in (
        ("id", phenopacket.get("id")),
        ("subject.id", subject_id),
    ):
        if isinstance(identifier, str) and len(identifier) > MAX_IDENTIFIER_LENGTH:
            errors.append(
                f"{path}: must be at most {MAX_IDENTIFIER_LENGTH} characters long"
            )
    return errors


class PhenopacketValidator:
    """Unified validator for phenopacket documents (facade pattern).

    This class delegates to specialized validators while maintaining
    the original API for backward compatibility.
    """

    def __init__(self):
        """Initialize the validator with all sub-validators."""
        self.schema_validator = _shared_schema_validator()
        self.variant_validator = VariantValidator()
        self.ontology_validator = OntologyValidator()

    def validate(self, phenopacket: Dict[str, Any]) -> List[str]:
        """Validate a phenopacket document including variant formats.

        Args:
            phenopacket: The phenopacket document to validate

        Returns:
            List of validation error messages, empty if valid
        """
        # Stop here on unstorable values: later messages quote the document, and
        # a lone surrogate or NaN would break the JSON error response as well.
        errors = storage_errors(phenopacket)
        if errors:
            return errors

        # Validate schema
        errors = self.schema_validator.validate(phenopacket)

        # Add variant format validation
        variant_errors = self.variant_validator.validate_variants_in_phenopacket(
            phenopacket
        )
        errors.extend(variant_errors)

        return errors

    def is_valid(self, phenopacket: Dict[str, Any]) -> bool:
        """Check if a phenopacket is valid.

        Args:
            phenopacket: The phenopacket document to validate

        Returns:
            True if valid, False otherwise
        """
        return self.schema_validator.is_valid(phenopacket)

    def validate_hpo_term(self, term_id: str) -> bool:
        """Validate HPO term format.

        Args:
            term_id: HPO term ID to validate

        Returns:
            True if valid HPO term format
        """
        return self.ontology_validator.validate_hpo_term(term_id)

    def validate_mondo_term(self, term_id: str) -> bool:
        """Validate MONDO term format.

        Args:
            term_id: MONDO term ID to validate

        Returns:
            True if valid MONDO term format
        """
        return self.ontology_validator.validate_mondo_term(term_id)

    def validate_loinc_code(self, code: str) -> bool:
        """Validate LOINC code format.

        Args:
            code: LOINC code to validate

        Returns:
            True if valid LOINC code format
        """
        return self.ontology_validator.validate_loinc_code(code)

    def validate_sex(self, sex: str) -> bool:
        """Validate sex value.

        Args:
            sex: Sex value to validate

        Returns:
            True if valid sex value
        """
        return self.schema_validator.validate_sex(sex)

    def validate_interpretation_status(self, status: str) -> bool:
        """Validate interpretation status.

        Args:
            status: Interpretation status to validate

        Returns:
            True if valid interpretation status
        """
        return self.schema_validator.validate_interpretation_status(status)

    async def validate_variant_with_vep(
        self, hgvs_notation: str
    ) -> Tuple[bool, Optional[Dict], List[str]]:
        """Validate variant using Ensembl VEP API.

        Args:
            hgvs_notation: HGVS notation to validate

        Returns:
            Tuple of (is_valid, vep_data, suggestions)
        """
        return await self.variant_validator.validate_variant_with_vep(hgvs_notation)

    def validate_variant_formats(self, variant_descriptor: Dict[str, Any]) -> List[str]:
        """Validate variant formats in a variation descriptor.

        Args:
            variant_descriptor: Variation descriptor from phenopacket

        Returns:
            List of validation errors (empty if valid)
        """
        return self.variant_validator.validate_variant_formats(variant_descriptor)

    def validate_variants_in_phenopacket(
        self, phenopacket: Dict[str, Any]
    ) -> List[str]:
        """Validate all variants in a phenopacket.

        Args:
            phenopacket: Complete phenopacket document

        Returns:
            List of all variant validation errors
        """
        return self.variant_validator.validate_variants_in_phenopacket(phenopacket)

    # Simple regex-based validation methods (used by variant_validator_endpoint)
    def _validate_hgvs_c(self, notation: str) -> bool:
        """Validate HGVS c. notation format."""
        import re

        return bool(re.match(r"^[A-Z_]+\d+\.\d+:c\.\d+[ACGT]>[ACGT]", notation))

    def _validate_hgvs_p(self, notation: str) -> bool:
        """Validate HGVS p. notation format."""
        import re

        return bool(re.match(r"^[A-Z_]+\d+\.\d+:p\.\w+", notation))

    def _validate_hgvs_g(self, notation: str) -> bool:
        """Validate HGVS g. notation format."""
        import re

        return bool(re.match(r"^(chr)?[\dXY]+:g\.\d+[ACGT]>[ACGT]", notation))

    def _validate_vcf(self, notation: str) -> bool:
        """Validate VCF format."""
        import re

        return bool(re.match(r"^(chr)?[\dXY]+-\d+-[ATCG]+-[ATCG]+", notation))

    def _is_ga4gh_cnv_notation(self, notation: str) -> bool:
        """Check if notation is GA4GH CNV format."""
        import re

        return bool(re.match(r"^[\dXY]+:\d+-\d+:(DEL|DUP|INS|INV)", notation))

    def _get_notation_suggestions(self, notation: str) -> List[str]:
        """Get suggestions for variant notation."""
        suggestions = []
        if ":" in notation:
            if "c." in notation:
                suggestions.append("Format: NM_000458.4:c.123A>G")
            elif "p." in notation:
                suggestions.append("Format: NP_000449.3:p.Arg181*")
            elif "g." in notation:
                suggestions.append("Format: chr17:g.36459258A>G")
        return suggestions

    def _fallback_validation(self, notation: str) -> bool:
        """Try all validation methods as fallback."""
        return (
            self._validate_hgvs_c(notation)
            or self._validate_hgvs_p(notation)
            or self._validate_hgvs_g(notation)
            or self._validate_vcf(notation)
            or self._is_ga4gh_cnv_notation(notation)
        )


# Export sanitizer for backward compatibility
__all__ = [
    "PhenopacketSanitizer",
    "PhenopacketValidator",
    "storable_text",
    "storage_errors",
]
