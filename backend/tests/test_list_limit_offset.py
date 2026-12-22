"""List endpoints accept limit and offset [PERF-04]."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_by_variant_accepts_limit_and_offset(
    async_client: AsyncClient,
) -> None:
    """GET /api/v2/phenopackets/by-variant/{variant_id} accepts limit and offset."""
    response = await async_client.get(
        "/api/v2/phenopackets/by-variant/var-test-123",
        params={"limit": 10, "offset": 0},
    )
    assert response.status_code == 200
    assert isinstance(response.json(), list)


@pytest.mark.asyncio
async def test_genes_reference_accepts_limit_and_offset(
    async_client: AsyncClient,
    db_session,
) -> None:
    """GET /api/v2/reference/genes accepts limit and offset parameters."""
    from app.reference.service import initialize_reference_data

    await initialize_reference_data(db_session)
    response = await async_client.get(
        "/api/v2/reference/genes",
        params={"limit": 10, "offset": 0},
    )
    assert response.status_code == 200
    assert isinstance(response.json(), list)


@pytest.mark.asyncio
async def test_clinical_endpoints_are_gone(async_client: AsyncClient) -> None:
    """The unused, incorrect /clinical queries must not come back by accident."""
    response = await async_client.get("/api/v2/clinical/renal-insufficiency")
    assert response.status_code == 404
