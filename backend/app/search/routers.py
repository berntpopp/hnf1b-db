"""Global search API endpoints - Thin controller layer.

Routes delegate to services for business logic.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_admin
from app.database import get_db
from app.search.mv_refresh import refresh_global_search_index
from app.search.schemas import AutocompleteResponse, GlobalSearchResponse
from app.search.services import GlobalSearchService, PaginationParams
from app.utils.search_text import MAX_PAGE_NUMBER, SearchText

router = APIRouter(tags=["search"])


@router.get("/search/autocomplete", response_model=AutocompleteResponse)
async def autocomplete(
    q: Annotated[
        SearchText,
        Query(min_length=2, max_length=500, description="Search query (min 2 chars)"),
    ],
    limit: int = Query(10, ge=1, le=50, description="Max suggestions"),
    db: AsyncSession = Depends(get_db),
) -> AutocompleteResponse:
    """Get autocomplete suggestions across all entity types.

    Returns suggestions from genes, variants, phenopackets, and publications
    using trigram similarity matching for fuzzy search support.

    **Example:**
    ```
    GET /api/v2/search/autocomplete?q=HNF&limit=5
    ```

    **Response:**
    ```json
    {
      "results": [
        {"id": "gene_1", "label": "HNF1B", "type": "Gene", "score": 0.9},
        {"id": "var_123", "label": "HNF1B:c.544+1G>A", "type": "Variant", "score": 0.7}
      ]
    }
    ```
    """
    service = GlobalSearchService(db)
    return await service.autocomplete(q, limit)


@router.get("/search/global", response_model=GlobalSearchResponse)
async def global_search(
    q: Annotated[
        SearchText, Query(min_length=1, max_length=500, description="Search query")
    ],
    type: SearchText | None = Query(
        None,
        description="Filter by type (Gene, Variant, Phenopacket, Publication)",
    ),
    page: int = Query(1, ge=1, le=MAX_PAGE_NUMBER, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Results per page"),
    db: AsyncSession = Depends(get_db),
) -> GlobalSearchResponse:
    """Perform global full-text search across all entity types.

    Plain words rank full matches first, then matches of any word or part of a
    label. Queries that use search operators match exactly what they say:
    - Quotes for exact phrases: `"HNF1B deletion"`
    - OR for alternatives: `deletion OR duplication`
    - Minus for exclusion: `HNF1B -missense`

    **Example:**
    ```
    GET /api/v2/search/global?q=HNF1B+deletion&type=Variant&page=1&page_size=20
    ```

    **Response:**
    ```json
    {
      "results": [...],
      "total": 45,
      "page": 1,
      "page_size": 20,
      "summary": {
        "Gene": 1,
        "Variant": 30,
        "Phenopacket": 14
      }
    }
    ```
    """
    service = GlobalSearchService(db)
    pagination = PaginationParams(page=page, page_size=page_size)
    return await service.search(q, pagination, type)


@router.post(
    "/search/refresh",
    include_in_schema=False,
    dependencies=[Depends(require_admin)],
)
async def refresh_search_index(
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Refresh the search index and aggregation views (admin only).

    Normally this happens automatically after a change, but can be triggered
    manually after bulk data imports.
    """
    if not await refresh_global_search_index(db):
        raise HTTPException(
            status_code=503, detail="Search index refresh failed; see server log"
        )
    return {"status": "ok", "message": "Search index refreshed"}
