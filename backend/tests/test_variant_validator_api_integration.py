"""Integration tests for VEP variant validator API endpoints."""

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import status
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.variants.service import VEPAPIError
from tests.ensembl_responses import recoder_response, vep_result


@pytest.fixture
def mock_vep_annotation_response():
    """Recorded VEP result of NM_000458.4:c.544+1G>A."""
    return vep_result("splice_donor")


@pytest.fixture
def mock_vep_recoder_response():
    """Recorded Variant Recoder result of the same variant."""
    return recoder_response("rs1568670479")


class TestValidateEndpoint:
    """Test POST /api/v2/variants/validate endpoint."""

    @pytest.mark.asyncio
    async def test_validate_valid_hgvs_c_notation(self, mock_vep_annotation_response):
        """Test validating valid HGVS c. notation."""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock VEP API response
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value=[mock_vep_annotation_response])
            mock_response.headers = {}

            mock_get = AsyncMock(return_value=mock_response)
            mock_client.return_value.__aenter__.return_value.get = mock_get

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v2/variants/validate",
                    json={"notation": "NM_000458.4:c.544G>A"},
                )

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["is_valid"] is True
            assert data["vep_annotation"] is not None
            assert data["vep_annotation"]["id"] == "17-37739439-C-T"
            assert data["standardized_formats"] == {
                "hgvs_c": "ENST00000617811.5:c.544+1G>A",
                "hgvs_p": None,
                "consequence": "splice_donor_variant",
                "gene": "HNF1B",
                "transcript": "ENST00000617811",
            }

    @pytest.mark.asyncio
    async def test_validate_invalid_notation(self):
        """Test validating invalid notation."""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock VEP API 400 response
            mock_response = MagicMock()
            mock_response.status_code = 400
            mock_response.headers = {}

            mock_get = AsyncMock(return_value=mock_response)
            mock_client.return_value.__aenter__.return_value.get = mock_get

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v2/variants/validate",
                    json={"notation": "invalid_notation"},
                )

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["is_valid"] is False
            # Suggestions may or may not be present for invalid notations
            assert "suggestions" in data

    @pytest.mark.asyncio
    async def test_validate_missing_notation(self):
        """Test validation with missing notation field."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/v2/variants/validate",
                json={},  # Missing variant_notation
            )

        # Should return 422 Unprocessable Entity for missing required field
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    @pytest.mark.asyncio
    async def test_validate_vcf_format(self, mock_vep_annotation_response):
        """Test validating VCF format variant."""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock VEP API response
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value=[mock_vep_annotation_response])
            mock_response.headers = {}

            mock_post = AsyncMock(return_value=mock_response)
            mock_client.return_value.__aenter__.return_value.post = mock_post

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v2/variants/validate",
                    json={"notation": "17-36459258-A-G"},
                )

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["is_valid"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("notation", "is_valid"),
    [
        ("NM_000458.4:c.544+1G>A", True),
        ("NM_000458.4:c.1149delinsTGGCC", True),
        ("ENST00000617811.5:c.541C>T", True),
        ("NC_000017.11:g.37739439C>T", True),
        ("NP_000449.1:p.Arg181Ter", True),
        ("NM_000458.4:c.G>A", False),
        ("chr17:g.37739439C>T", False),
    ],
)
async def test_format_check_accepts_what_the_docs_promise(
    async_client, notation, is_valid
):
    """Intronic, indel and ``NC_`` notations failed while VEP was down."""
    with patch(
        "app.phenopackets.validation.variant_validator.vep_annotate.request_ensembl",
        side_effect=VEPAPIError("down"),
    ):
        response = await async_client.post(
            "/api/v2/variants/validate", json={"notation": notation}
        )
    data = response.json()
    assert data["is_valid"] is is_valid
    assert bool(data["errors"]) is not is_valid


class TestAnnotateEndpoint:
    """Test POST /api/v2/variants/annotate endpoint."""

    @pytest.mark.asyncio
    async def test_annotate_hgvs_notation(self, mock_vep_annotation_response):
        """Test annotating HGVS notation variant."""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock VEP API response
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value=[mock_vep_annotation_response])
            mock_response.headers = {}

            mock_get = AsyncMock(return_value=mock_response)
            mock_client.return_value.__aenter__.return_value.get = mock_get

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v2/variants/annotate?variant=NM_000458.4:c.544G>A",
                )

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert "input" in data
            assert data["input"] == "NM_000458.4:c.544G>A"
            assert "most_severe_consequence" in data
            assert "full_annotation" in data
            assert data["full_annotation"]["id"] == "17-37739439-C-T"
            assert data["gene_symbol"] == "HNF1B"
            assert data["cadd_score"] == 34

    @pytest.mark.asyncio
    async def test_annotate_vcf_format(self, mock_vep_annotation_response):
        """Test annotating VCF format variant."""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock VEP API response
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value=[mock_vep_annotation_response])
            mock_response.headers = {}

            mock_post = AsyncMock(return_value=mock_response)
            mock_client.return_value.__aenter__.return_value.post = mock_post

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v2/variants/annotate?variant=17-36459258-A-G",
                )

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert "input" in data
            assert data["input"] == "17-36459258-A-G"
            assert "full_annotation" in data

    @pytest.mark.asyncio
    async def test_annotate_invalid_variant(self):
        """Test annotating invalid variant returns 400."""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock VEP API 400 response
            mock_response = MagicMock()
            mock_response.status_code = 400
            mock_response.headers = {}

            mock_get = AsyncMock(return_value=mock_response)
            mock_client.return_value.__aenter__.return_value.get = mock_get

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v2/variants/annotate?variant=invalid_variant",
                )

            assert response.status_code == status.HTTP_400_BAD_REQUEST
            data = response.json()
            assert "detail" in data


class TestRecodeEndpoint:
    """Test POST /api/v2/variants/recode endpoint."""

    @pytest.mark.asyncio
    async def test_recode_rs_id(self, mock_vep_recoder_response):
        """Test recoding dbSNP rs ID to multiple formats."""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock VEP recoder API response
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value=mock_vep_recoder_response)
            mock_response.headers = {}

            mock_get = AsyncMock(return_value=mock_response)
            mock_client.return_value.__aenter__.return_value.get = mock_get

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v2/variants/recode?variant=rs56116432",
                )

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert "input" in data
            assert data["input"] == "rs56116432"
            assert data["hgvsg"] == ["NC_000017.11:g.37739439C>T"]
            assert "NM_000458.4:c.544+1G>A" in data["hgvsc"]
            assert data["spdi"] == ["NC_000017.11:37739438:C:T"]
            assert data["vcf_string"] == "17-37739439-C-T"

    @pytest.mark.asyncio
    async def test_recode_hgvs_notation(self, mock_vep_recoder_response):
        """Test recoding HGVS notation."""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock VEP recoder API response
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value=mock_vep_recoder_response)
            mock_response.headers = {}

            mock_get = AsyncMock(return_value=mock_response)
            mock_client.return_value.__aenter__.return_value.get = mock_get

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v2/variants/recode?variant=NM_000458.4:c.544G>A",
                )

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert "input" in data
            assert data["hgvsg"] == ["NC_000017.11:g.37739439C>T"]

    @pytest.mark.asyncio
    async def test_recode_vcf_format(self, mock_vep_recoder_response):
        """Test recoding a VCF format variant."""
        with patch("httpx.AsyncClient") as mock_client:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json = MagicMock(return_value=mock_vep_recoder_response)
            mock_response.headers = {}
            mock_get = AsyncMock(return_value=mock_response)
            mock_client.return_value.__aenter__.return_value.get = mock_get

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v2/variants/recode?variant=17-36459258-A-G",
                )

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert "input" in data
            assert data["hgvsg"] == ["NC_000017.11:g.37739439C>T"]

    @pytest.mark.asyncio
    async def test_recode_invalid_variant(self):
        """Test recoding invalid variant returns 400."""
        with patch("httpx.AsyncClient") as mock_client:
            # Mock VEP API 400 response
            mock_response = MagicMock()
            mock_response.status_code = 400
            mock_response.headers = {}

            mock_get = AsyncMock(return_value=mock_response)
            mock_client.return_value.__aenter__.return_value.get = mock_get

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v2/variants/recode?variant=invalid_variant",
                )

            assert response.status_code == status.HTTP_400_BAD_REQUEST
            data = response.json()
            assert "detail" in data


class TestSuggestEndpoint:
    """Test GET /api/v2/variants/suggest/{partial_notation} endpoint."""

    @pytest.mark.asyncio
    async def test_suggest_missing_dot(self):
        """Test getting suggestions for notation missing dot."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/api/v2/variants/suggest/c.")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert "suggestions" in data
        # Suggestions should include format hint or matching variants with c.
        assert len(data["suggestions"]) > 0
        assert any("c." in s for s in data["suggestions"])

    @pytest.mark.asyncio
    async def test_suggest_missing_transcript(self):
        """Test getting suggestions for notation missing transcript."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/api/v2/variants/suggest/c.123G>A")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert "suggestions" in data
        assert len(data["suggestions"]) > 0
        # Should suggest adding transcript
        assert any("NM_" in s or "ENST" in s for s in data["suggestions"])

    @pytest.mark.asyncio
    async def test_suggest_vcf_format(self):
        """Test getting suggestions for VCF-like notation."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/api/v2/variants/suggest/17:36459258:A:G")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert "suggestions" in data
        # The endpoint returns matching variants or format hints
        # For input "17:36459258:A:G", it should match variants with "17:"
        if len(data["suggestions"]) > 0:
            assert any("17:" in s or "17-" in s for s in data["suggestions"])

    @pytest.mark.asyncio
    async def test_suggest_empty_notation(self):
        """Test suggestions with empty notation."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/api/v2/variants/suggest/")

        # Should return 404 for missing path parameter
        assert response.status_code == status.HTTP_404_NOT_FOUND


class TestEndpointErrorHandling:
    """An Ensembl outage must not read like an invalid variant."""

    @pytest.fixture
    def ensembl(self):
        """Return the mocked HTTP client; retries do not wait."""
        with patch("httpx.AsyncClient") as mock_client, patch("asyncio.sleep"):
            yield mock_client.return_value.__aenter__.return_value

    @staticmethod
    def _answer(status_code, headers=None):
        response = MagicMock(status_code=status_code, headers=headers or {})
        return AsyncMock(return_value=response)

    @pytest.mark.asyncio
    async def test_validate_vep_service_unavailable(self, async_client, ensembl):
        """Only the format is checked, and the response says so."""
        ensembl.get = self._answer(503)
        response = await async_client.post(
            "/api/v2/variants/validate", json={"notation": "NM_000458.4:c.544+1G>A"}
        )
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["is_valid"] is True
        assert data["vep_annotation"] is None
        assert "only the format was checked" in data["suggestions"][-1]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path", ["annotate", "recode"])
    @pytest.mark.parametrize(
        "failure",
        [
            httpx.TimeoutException("Request timeout"),
            httpx.NetworkError("Connection failed"),
            httpx.RemoteProtocolError("Server disconnected"),
            500,
            503,
            429,
        ],
    )
    async def test_outage_is_503(self, async_client, ensembl, path, failure):
        """Curators were told "Check format" for a valid variant."""
        if isinstance(failure, int):
            ensembl.get = self._answer(failure, {"Retry-After": "40.0"})
        else:
            ensembl.get = AsyncMock(side_effect=failure)
        response = await async_client.post(
            f"/api/v2/variants/{path}", params={"variant": "NM_000458.4:c.544+1G>A"}
        )
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert "Ensembl" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_batch_outage_is_503(self, async_client, ensembl):
        """A batch without answer is not a batch of unknown variants."""
        ensembl.post = self._answer(502)
        response = await async_client.post(
            "/api/v2/variants/recode/batch", json={"variants": ["rs56116432"]}
        )
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path", ["annotate", "recode"])
    @pytest.mark.parametrize(
        "variant",
        ["../../../lookup/id/ENSG00000275410", "rs1?x=1", "rs1#a", "a%2Fb", "a b"],
    )
    async def test_other_ensembl_paths_are_unreachable(
        self, async_client, ensembl, path, variant
    ):
        """The variant used to be pasted into the upstream path."""
        ensembl.get = self._answer(200)
        response = await async_client.post(
            f"/api/v2/variants/{path}", params={"variant": variant}
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        ensembl.get.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("path", "options"),
        [
            ("annotate", {"params": {"variant": "a b"}}),
            ("recode", {"params": {"variant": "a b"}}),
            ("recode/batch", {"json": {"variants": ["a b"]}}),
            ("validate", {"json": {"notation": "a b"}}),
        ],
    )
    async def test_routes_are_rate_limited(self, async_client, path, options):
        """Anonymous callers share the server's Ensembl quota."""
        codes = [
            (await async_client.post(f"/api/v2/variants/{path}", **options)).status_code
            for _ in range(8)
        ]
        assert codes[0] != 429
        assert codes[-1] == 429


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["validate", "annotate", "recode", "recode/batch"])
async def test_anonymous_vep_routes_are_rate_limited(async_client, path):
    """Each of these can cause calls that use up the shared Ensembl quota."""
    codes = [
        # An empty body is refused, so no upstream is involved.
        (await async_client.post(f"/api/v2/variants/{path}", json={})).status_code
        for _ in range(15)
    ]
    assert codes[0] == 422
    assert codes[-1] == 429
