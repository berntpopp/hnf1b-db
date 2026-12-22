"""Tests for protein domain survival analysis handler.

Tests cover:
- Handler registration in factory
- Group names and definitions
- Comparison type identifier
- Domain classification SQL
- Metadata generation
"""

import pytest
from sqlalchemy import text

from app.phenopackets.routers.aggregations.sql_fragments import (
    HNF1B_PROTEIN_DOMAINS,
    get_protein_domain_classification_sql,
)
from app.phenopackets.routers.aggregations.survival import (
    ProteinDomainHandler,
    SurvivalHandlerFactory,
)


class TestProteinDomainHandlerRegistration:
    """Tests for handler registration in factory."""

    def test_handler_registered_in_factory(self):
        """Verify protein_domain handler is registered in factory."""
        handler = SurvivalHandlerFactory.get_handler("protein_domain")
        assert isinstance(handler, ProteinDomainHandler)

    def test_protein_domain_in_valid_types(self):
        """Verify protein_domain is in valid comparison types."""
        valid_types = SurvivalHandlerFactory.get_valid_comparison_types()
        assert "protein_domain" in valid_types

    def test_factory_returns_new_instances(self):
        """Factory should return new handler instances each call."""
        handler1 = SurvivalHandlerFactory.get_handler("protein_domain")
        handler2 = SurvivalHandlerFactory.get_handler("protein_domain")
        assert handler1 is not handler2


class TestProteinDomainHandlerProperties:
    """Tests for handler properties."""

    def test_comparison_type(self):
        """Verify comparison type identifier."""
        handler = ProteinDomainHandler()
        assert handler.comparison_type == "protein_domain"

    def test_group_names(self):
        """Verify correct domain groups."""
        handler = ProteinDomainHandler()
        assert handler.group_names == ["POU-S", "POU-H", "TAD", "Other"]

    def test_group_definitions_contains_all_groups(self):
        """Verify all groups have definitions."""
        handler = ProteinDomainHandler()
        definitions = handler.group_definitions
        for group in handler.group_names:
            assert group in definitions
            assert len(definitions[group]) > 0

    def test_group_definitions_contain_amino_acid_ranges(self):
        """Verify domain definitions include amino acid ranges."""
        handler = ProteinDomainHandler()
        definitions = handler.group_definitions

        assert "90-173" in definitions["POU-S"]
        assert "232-305" in definitions["POU-H"]
        assert "314-557" in definitions["TAD"]


class TestHNF1BProteinDomains:
    """Tests for HNF1B protein domain constants."""

    def test_domain_structure(self):
        """Verify domain constant structure."""
        assert "POU-S" in HNF1B_PROTEIN_DOMAINS
        assert "POU-H" in HNF1B_PROTEIN_DOMAINS
        assert "TAD" in HNF1B_PROTEIN_DOMAINS

    def test_domain_boundaries(self):
        """Verify domain boundary values."""
        pou_s = HNF1B_PROTEIN_DOMAINS["POU-S"]
        assert pou_s["start"] == 90
        assert pou_s["end"] == 173

        pou_h = HNF1B_PROTEIN_DOMAINS["POU-H"]
        assert pou_h["start"] == 232
        assert pou_h["end"] == 305

        tad = HNF1B_PROTEIN_DOMAINS["TAD"]
        assert tad["start"] == 314
        assert tad["end"] == 557

    def test_domains_non_overlapping(self):
        """Verify domains do not overlap."""
        pou_s = HNF1B_PROTEIN_DOMAINS["POU-S"]
        pou_h = HNF1B_PROTEIN_DOMAINS["POU-H"]
        tad = HNF1B_PROTEIN_DOMAINS["TAD"]

        # POU-S ends before POU-H starts
        assert pou_s["end"] < pou_h["start"]
        # POU-H ends before TAD starts
        assert pou_h["end"] < tad["start"]

    def test_domains_have_labels(self):
        """Verify all domains have human-readable labels."""
        for name, domain in HNF1B_PROTEIN_DOMAINS.items():
            assert "label" in domain
            assert len(domain["label"]) > 0


@pytest.mark.asyncio
class TestDomainClassificationSql:
    """The CASE expression, evaluated by PostgreSQL."""

    @pytest.mark.parametrize(
        ("hgvs_p", "expected"),
        [
            ("p.Met1Val", "Other"),
            ("p.Ser36Phe", "Other"),
            ("p.Lys89Asn", "Other"),
            ("p.Arg90Cys", "POU-S"),
            ("p.R165H", "POU-S"),
            ("p.Arg173Cys", "POU-S"),
            ("p.Arg174Cys", "Other"),
            ("p.Arg231Cys", "Other"),
            ("p.Arg232Cys", "POU-H"),
            ("p.Arg305Cys", "POU-H"),
            ("p.Arg306Cys", "Other"),
            ("p.Arg313Cys", "Other"),
            ("p.Arg314Cys", "TAD"),
            ("p.Lys557Asn", "TAD"),
            (None, "Other"),
        ],
    )
    async def test_boundaries(self, db_session, hgvs_p, expected):
        """Both ends of every domain are inclusive."""
        sql = get_protein_domain_classification_sql("CAST(:hgvs_p AS text)")
        result = await db_session.execute(text(f"SELECT {sql}"), {"hgvs_p": hgvs_p})
        assert result.scalar_one() == expected


class TestProteinDomainHandlerMetadata:
    """Tests for handler metadata generation."""

    def test_inclusion_criteria_mentions_missense(self):
        """Inclusion criteria should mention missense-only."""
        handler = ProteinDomainHandler()
        criteria = handler._get_inclusion_exclusion_criteria()
        assert "missense" in criteria["inclusion_criteria"].lower()

    def test_exclusion_criteria_mentions_cnv(self):
        """Exclusion criteria should mention CNV exclusion."""
        handler = ProteinDomainHandler()
        criteria = handler._get_inclusion_exclusion_criteria()
        assert "cnv" in criteria["exclusion_criteria"].lower()

    def test_exclusion_criteria_mentions_truncating(self):
        """Exclusion criteria should mention truncating exclusion."""
        handler = ProteinDomainHandler()
        criteria = handler._get_inclusion_exclusion_criteria()
        assert "truncating" in criteria["exclusion_criteria"].lower()
