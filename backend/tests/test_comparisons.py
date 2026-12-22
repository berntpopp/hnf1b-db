"""Tests for variant type comparison endpoints and statistical calculations."""

import pytest
from scipy import stats

from app.phenopackets.routers.comparisons import (
    calculate_cohens_h,
    calculate_fdr_correction,
    calculate_fisher_exact_test,
)


class TestStatisticalFunctions:
    """Test statistical calculation functions."""

    def test_calculate_fisher_exact_test_small_samples(self):
        """Test Fisher's exact test with small samples."""
        # Small sample sizes
        # Example: 3 present vs 2 absent in group1, 1 present vs 4 absent in group2
        p_value, odds_ratio = calculate_fisher_exact_test(
            group1_present=3, group1_absent=2, group2_present=1, group2_absent=4
        )

        assert isinstance(p_value, float)
        assert isinstance(odds_ratio, float)
        assert 0.0 <= p_value <= 1.0

        # Manually verify with scipy
        contingency_table = [[3, 2], [1, 4]]
        expected_or, expected_p = stats.fisher_exact(contingency_table)
        assert abs(p_value - expected_p) < 0.0001
        assert abs(odds_ratio - expected_or) < 0.0001

    def test_calculate_fisher_exact_test_large_samples(self):
        """Test Fisher's exact test with large samples (always uses Fisher now)."""
        # Large sample sizes - should still use Fisher's exact
        p_value, odds_ratio = calculate_fisher_exact_test(
            group1_present=100,
            group1_absent=50,
            group2_present=80,
            group2_absent=60,
        )

        assert isinstance(p_value, float)
        assert isinstance(odds_ratio, float)
        assert 0.0 <= p_value <= 1.0

        # Manually verify with scipy Fisher's exact
        contingency_table = [[100, 50], [80, 60]]
        expected_or, expected_p = stats.fisher_exact(contingency_table)
        assert abs(p_value - expected_p) < 0.0001
        assert abs(odds_ratio - expected_or) < 0.0001

    def test_calculate_fisher_exact_test_edge_case_all_zeros(self):
        """Test handling of edge case with all zeros."""
        p_value, odds_ratio = calculate_fisher_exact_test(
            group1_present=0, group1_absent=0, group2_present=0, group2_absent=0
        )

        assert p_value == 1.0
        assert odds_ratio is None  # Undefined odds ratio returns None for JSON safety

    def test_calculate_fisher_exact_test_significant_difference(self):
        """Test with data that should show significant difference."""
        # Very different proportions: 90% vs 10%
        p_value, odds_ratio = calculate_fisher_exact_test(
            group1_present=90,
            group1_absent=10,
            group2_present=10,
            group2_absent=90,
        )

        assert p_value < 0.001  # Should be highly significant
        assert odds_ratio > 1  # Group 1 has higher odds of "present"

    def test_calculate_fisher_exact_test_no_difference(self):
        """Test with identical proportions (should not be significant)."""
        # Identical proportions: 50% vs 50%
        p_value, odds_ratio = calculate_fisher_exact_test(
            group1_present=50, group1_absent=50, group2_present=50, group2_absent=50
        )

        assert p_value > 0.05  # Should not be significant
        assert abs(odds_ratio - 1.0) < 0.0001  # Odds ratio should be ~1

    def test_calculate_fdr_correction_basic(self):
        """Test FDR correction with known p-values."""
        # Test with a simple set of p-values
        p_values = [0.01, 0.04, 0.03, 0.005]
        fdr_values = calculate_fdr_correction(p_values)

        assert len(fdr_values) == len(p_values)
        # All FDR values should be >= raw p-values
        for raw, fdr in zip(p_values, fdr_values):
            assert fdr >= raw
        # All FDR values should be <= 1.0
        for fdr in fdr_values:
            assert fdr <= 1.0

    def test_calculate_fdr_correction_empty(self):
        """Test FDR correction with empty list."""
        fdr_values = calculate_fdr_correction([])
        assert fdr_values == []

    def test_calculate_fdr_correction_single_value(self):
        """Test FDR correction with single p-value."""
        p_values = [0.03]
        fdr_values = calculate_fdr_correction(p_values)
        assert len(fdr_values) == 1
        assert fdr_values[0] == 0.03  # Single value unchanged

    def test_calculate_fdr_correction_monotonicity(self):
        """Test that FDR-corrected values maintain order."""
        # Sorted p-values should give sorted FDR values
        p_values = [0.001, 0.01, 0.02, 0.05, 0.1]
        fdr_values = calculate_fdr_correction(p_values)

        # FDR values should be monotonically increasing for sorted p-values
        for i in range(len(fdr_values) - 1):
            assert fdr_values[i] <= fdr_values[i + 1]

    def test_calculate_cohens_h_identical_proportions(self):
        """Test Cohen's h with identical proportions."""
        effect_size = calculate_cohens_h(p1=0.5, p2=0.5)

        assert effect_size == 0.0

    def test_calculate_cohens_h_small_effect(self):
        """Test Cohen's h with small effect size."""
        # Small effect: h ≈ 0.2
        # For example, 50% vs 55%
        effect_size = calculate_cohens_h(p1=0.50, p2=0.55)

        assert 0.1 < effect_size < 0.3  # Should be small effect

    def test_calculate_cohens_h_medium_effect(self):
        """Test Cohen's h with medium effect size."""
        # Medium effect: h ≈ 0.5
        # For example, 50% vs 70%
        effect_size = calculate_cohens_h(p1=0.50, p2=0.70)

        assert 0.4 < effect_size < 0.6  # Should be medium effect

    def test_calculate_cohens_h_large_effect(self):
        """Test Cohen's h with large effect size."""
        # Large effect: h ≈ 0.8
        # For example, 30% vs 70%
        effect_size = calculate_cohens_h(p1=0.30, p2=0.70)

        assert effect_size > 0.7  # Should be large effect

    def test_calculate_cohens_h_extreme_difference(self):
        """Test Cohen's h with extreme difference."""
        # Maximum difference: 0% vs 100%
        effect_size = calculate_cohens_h(p1=0.0, p2=1.0)

        # Maximum Cohen's h is π (approximately 3.14)
        assert effect_size > 3.0

    def test_calculate_cohens_h_edge_cases(self):
        """Test Cohen's h with edge case proportions."""
        # Test with 0%
        effect_size_zero = calculate_cohens_h(p1=0.0, p2=0.0)
        assert effect_size_zero == 0.0

        # Test with 100%
        effect_size_one = calculate_cohens_h(p1=1.0, p2=1.0)
        assert effect_size_one == 0.0

        # Test with values outside [0,1] (should be clamped)
        effect_size_invalid = calculate_cohens_h(p1=-0.1, p2=1.1)
        assert isinstance(effect_size_invalid, float)

    def test_calculate_cohens_h_symmetry(self):
        """Test that Cohen's h is symmetric (h(p1,p2) = h(p2,p1))."""
        h1 = calculate_cohens_h(p1=0.3, p2=0.7)
        h2 = calculate_cohens_h(p1=0.7, p2=0.3)

        assert abs(h1 - h2) < 0.0001


@pytest.mark.asyncio
class TestComparisonEndpoint:
    """Test the variant type comparison API endpoint."""

    async def test_compare_truncating_vs_non_truncating(self, async_client, db_session):
        """Test truncating vs non-truncating comparison endpoint."""
        response = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating",
                "limit": 10,
                "min_prevalence": 0.05,
            },
        )

        assert response.status_code == 200
        data = response.json()

        # Check response structure
        assert "group1_name" in data
        assert "group2_name" in data
        assert "group1_count" in data
        assert "group2_count" in data
        assert "phenotypes" in data
        assert "metadata" in data

        # Check group names
        assert data["group1_name"] == "Truncating"
        assert data["group2_name"] == "Non-truncating"

        # Check metadata
        assert data["metadata"]["comparison_type"] == "truncating_vs_non_truncating"
        assert "significant_count" in data["metadata"]
        assert "total_phenotypes_compared" in data["metadata"]

        # Check phenotypes array
        phenotypes = data["phenotypes"]
        assert isinstance(phenotypes, list)
        assert len(phenotypes) <= 10  # Respects limit

        # Check each phenotype has required fields
        if phenotypes:
            phenotype = phenotypes[0]
            assert "hpo_id" in phenotype
            assert "hpo_label" in phenotype
            assert "group1_present" in phenotype
            assert "group1_absent" in phenotype
            assert "group1_total" in phenotype
            assert "group1_percentage" in phenotype
            assert "group2_present" in phenotype
            assert "group2_absent" in phenotype
            assert "group2_total" in phenotype
            assert "group2_percentage" in phenotype
            assert "p_value" in phenotype
            assert "test_used" in phenotype
            assert "significant" in phenotype
            assert "effect_size" in phenotype

            # Validate data types
            assert isinstance(phenotype["group1_present"], int)
            assert isinstance(phenotype["group1_percentage"], float)
            assert isinstance(phenotype["p_value"], (float, type(None)))
            assert isinstance(phenotype["significant"], bool)
            assert phenotype["test_used"] == "fisher_exact"
            # Check new fields are present
            assert "p_value_fdr" in phenotype
            assert "odds_ratio" in phenotype
            assert isinstance(phenotype["p_value_fdr"], (float, type(None)))
            assert isinstance(phenotype["odds_ratio"], (float, type(None)))

            # Validate percentages are in valid range
            assert 0.0 <= phenotype["group1_percentage"] <= 100.0
            assert 0.0 <= phenotype["group2_percentage"] <= 100.0

    async def test_compare_cnv_vs_point_mutation(self, async_client, db_session):
        """Test CNV vs point mutation comparison endpoint."""
        response = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={"comparison": "cnv_vs_point_mutation", "limit": 10},
        )

        assert response.status_code == 200
        data = response.json()

        # Check group names
        assert data["group1_name"] == "CNVs (17q del/dup)"
        assert data["group2_name"] == "Non-CNV variants"

        # Check metadata
        assert data["metadata"]["comparison_type"] == "cnv_vs_point_mutation"

    async def test_compare_truncating_vs_non_truncating_excl_cnv(
        self, async_client, db_session
    ):
        """Test truncating vs non-truncating comparison excluding large CNVs."""
        response = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating_excl_cnv",
                "limit": 10,
                "min_prevalence": 0.05,
            },
        )

        assert response.status_code == 200
        data = response.json()

        # Check group names indicate CNV exclusion
        assert data["group1_name"] == "Truncating (excl. CNVs)"
        assert data["group2_name"] == "Non-truncating (excl. CNVs)"

        # Check metadata
        assert (
            data["metadata"]["comparison_type"]
            == "truncating_vs_non_truncating_excl_cnv"
        )

        # Use min_prevalence=0 to get accurate total counts across all phenotypes
        # (min_prevalence filtering can affect which phenotypes are included)
        response_excl = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating_excl_cnv",
                "limit": 100,
                "min_prevalence": 0,
            },
        )
        response_with_cnv = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating",
                "limit": 100,
                "min_prevalence": 0,
            },
        )
        data_excl = response_excl.json()
        data_with_cnv = response_with_cnv.json()

        # The truncating count excluding CNVs should be < the full count
        # (since CNVs are classified as truncating)
        assert data_excl["group1_count"] <= data_with_cnv["group1_count"]

        # The non-truncating count should remain the same
        # (CNVs are truncating, not non-truncating, so excluding them shouldn't
        # affect the non-truncating count)
        assert data_excl["group2_count"] == data_with_cnv["group2_count"]

    async def test_compare_with_different_sort_orders(self, async_client, db_session):
        """Test different sorting options."""
        # Sort by p-value (default)
        response_pvalue = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={"comparison": "truncating_vs_non_truncating", "sort_by": "p_value"},
        )
        assert response_pvalue.status_code == 200
        data_pvalue = response_pvalue.json()

        # Sort by effect size
        response_effect = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating",
                "sort_by": "effect_size",
            },
        )
        assert response_effect.status_code == 200
        data_effect = response_effect.json()

        # Sort by prevalence difference
        response_prev = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating",
                "sort_by": "prevalence_diff",
            },
        )
        assert response_prev.status_code == 200
        _ = response_prev.json()  # Response validated by status code check

        # Verify sorting worked (if phenotypes exist)
        if data_pvalue["phenotypes"]:
            # p-value sort: should be ascending
            p_values = [
                p["p_value"]
                for p in data_pvalue["phenotypes"]
                if p["p_value"] is not None
            ]
            if len(p_values) > 1:
                assert p_values == sorted(p_values)

        if data_effect["phenotypes"] and len(data_effect["phenotypes"]) > 1:
            # effect size sort: should be descending
            effect_sizes = [
                p["effect_size"]
                for p in data_effect["phenotypes"]
                if p["effect_size"] is not None
            ]
            if len(effect_sizes) > 1:
                assert effect_sizes == sorted(effect_sizes, reverse=True)

    async def test_compare_with_min_prevalence_filter(self, async_client, db_session):
        """Test minimum prevalence filtering."""
        # Low threshold (should return more results)
        response_low = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating",
                "min_prevalence": 0.01,
                "limit": 50,
            },
        )
        assert response_low.status_code == 200
        data_low = response_low.json()

        # High threshold (should return fewer results)
        response_high = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating",
                "min_prevalence": 0.5,
                "limit": 50,
            },
        )
        assert response_high.status_code == 200
        data_high = response_high.json()

        # High threshold should have fewer or equal results
        assert len(data_high["phenotypes"]) <= len(data_low["phenotypes"])

    async def test_compare_with_limit_parameter(self, async_client, db_session):
        """Test limit parameter."""
        response = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={"comparison": "truncating_vs_non_truncating", "limit": 5},
        )

        assert response.status_code == 200
        data = response.json()

        # Should respect limit
        assert len(data["phenotypes"]) <= 5

    async def test_compare_invalid_comparison_type(self, async_client, db_session):
        """Test with invalid comparison type."""
        response = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={"comparison": "invalid_comparison"},
        )

        # Should return 422 validation error
        assert response.status_code == 422

    async def test_compare_invalid_sort_by(self, async_client, db_session):
        """Test with invalid sort_by parameter."""
        response = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating",
                "sort_by": "invalid_sort",
            },
        )

        # Should return 422 validation error
        assert response.status_code == 422

    async def test_compare_invalid_prevalence_range(self, async_client, db_session):
        """Test with invalid prevalence values."""
        # Prevalence < 0
        response_low = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating",
                "min_prevalence": -0.1,
            },
        )
        assert response_low.status_code == 422

        # Prevalence > 1
        response_high = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "truncating_vs_non_truncating",
                "min_prevalence": 1.5,
            },
        )
        assert response_high.status_code == 422

    async def test_compare_limit_bounds(self, async_client, db_session):
        """Test limit parameter bounds."""
        # Limit < 1
        response_low = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={"comparison": "truncating_vs_non_truncating", "limit": 0},
        )
        assert response_low.status_code == 422

        # Limit > 100
        response_high = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={"comparison": "truncating_vs_non_truncating", "limit": 101},
        )
        assert response_high.status_code == 422

    async def test_compare_counts_consistency(self, async_client, db_session):
        """Test that counts are consistent."""
        response = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={"comparison": "truncating_vs_non_truncating"},
        )

        assert response.status_code == 200
        data = response.json()

        # Check that present + absent = total for each phenotype
        for phenotype in data["phenotypes"]:
            group1_total = phenotype["group1_present"] + phenotype["group1_absent"]
            group2_total = phenotype["group2_present"] + phenotype["group2_absent"]

            # Total should match (allowing for individuals without the phenotype reported)
            assert group1_total <= data["group1_count"]
            assert group2_total <= data["group2_count"]

            # Percentages should match calculations
            if phenotype["group1_total"] > 0:
                expected_pct1 = (
                    phenotype["group1_present"] / phenotype["group1_total"] * 100
                )
                assert abs(phenotype["group1_percentage"] - expected_pct1) < 0.01

            if phenotype["group2_total"] > 0:
                expected_pct2 = (
                    phenotype["group2_present"] / phenotype["group2_total"] * 100
                )
                assert abs(phenotype["group2_percentage"] - expected_pct2) < 0.01

    async def test_compare_cnv_deletion_vs_duplication_endpoint(
        self, async_client, db_session
    ):
        """Test the CNV deletion vs duplication comparison endpoint."""
        response = await async_client.get(
            "/api/v2/phenopackets/compare/variant-types",
            params={
                "comparison": "cnv_deletion_vs_duplication",
                "limit": 10,
                "min_prevalence": 0.01,
            },
        )

        assert response.status_code == 200
        data = response.json()

        # Check response structure
        assert "group1_name" in data
        assert "group2_name" in data
        assert "phenotypes" in data
        assert "metadata" in data

        # Check group names
        assert data["group1_name"] == "17q Deletion"
        assert data["group2_name"] == "17q Duplication"

        # Check metadata
        assert data["metadata"]["comparison_type"] == "cnv_deletion_vs_duplication"
