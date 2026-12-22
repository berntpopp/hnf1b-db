"""Full-text and structured search for phenopackets.

Results are paged by cursor, or by page number with totals when the caller
sends ``page[number]``.
"""

from typing import Any, Dict, List, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_optional_user, is_curator_or_admin
from app.database import get_db
from app.models.json_api import JsonApiCursorResponse, JsonApiResponse
from app.models.user import User
from app.phenopackets.privacy import redact_public_document
from app.phenopackets.routers.crud_helpers import parse_sort_parameter
from app.phenopackets.search_query import PhenopacketSearch, PhenopacketSearchFilters
from app.utils.pagination import (
    build_cursor_response,
    build_offset_response,
    decode_cursor,
    encode_cursor,
)
from app.utils.search_text import MAX_PAGE_NUMBER, SearchText

router = APIRouter()

_MAX_PAGE_SIZE = 100
_MAX_PAGE_SIZE_IDS_ONLY = 1000


def get_search(
    q: Optional[SearchText] = Query(
        None,
        description=(
            "Full-text query over identifiers, present phenotypes, diseases, "
            'variants and publications. Supports "quoted phrases", OR and '
            "-exclusion."
        ),
    ),
    hpo_id: Optional[SearchText] = Query(None, description="Filter by HPO term ID"),
    include_excluded: bool = Query(
        False,
        description=(
            "When False (default) an HPO match requires the feature to be "
            "PRESENT (excluded=false); when True, also match features annotated "
            "excluded=true (confirmed-absent)."
        ),
    ),
    sex: Optional[SearchText] = Query(None, description="Filter by subject sex"),
    gene: Optional[SearchText] = Query(None, description="Filter by gene symbol"),
    pmid: Optional[SearchText] = Query(
        None, description="Filter by publication PMID (with or without 'PMID:')"
    ),
    has_variants: Optional[bool] = Query(
        None, description="Filter by variant presence"
    ),
    user: Optional[User] = Depends(get_optional_user),
) -> PhenopacketSearch:
    """Build the search shared by the results and facets endpoints."""
    return PhenopacketSearch(
        PhenopacketSearchFilters(
            q=q,
            hpo_id=hpo_id,
            include_excluded=include_excluded,
            sex=sex,
            gene=gene,
            pmid=pmid,
            has_variants=has_variants,
        ),
        is_curator=is_curator_or_admin(user),
    )


@router.get(
    "/search",
    response_model=Union[JsonApiResponse, JsonApiCursorResponse],
)
async def search_phenopackets(
    request: Request,
    search: PhenopacketSearch = Depends(get_search),
    sort: Optional[str] = Query(
        None,
        description=(
            "Comma-separated fields, prefix with '-' for desc. Same fields as "
            "the list endpoint; requires page[number]."
        ),
    ),
    ids_only: bool = Query(
        False,
        description=(
            "Return only {'id': ...} as each item's attributes; raises the "
            f"page[size] limit from {_MAX_PAGE_SIZE} to {_MAX_PAGE_SIZE_IDS_ONLY}."
        ),
    ),
    page_number: Optional[int] = Query(
        None,
        alias="page[number]",
        ge=1,
        le=MAX_PAGE_NUMBER,
        description=(
            "Page number (1-indexed). Selects offset pagination, with totals in "
            "meta.page; omit it for cursor pagination."
        ),
    ),
    page_size: int = Query(
        20,
        alias="page[size]",
        ge=1,
        le=_MAX_PAGE_SIZE_IDS_ONLY,
        description=f"Page size (max {_MAX_PAGE_SIZE}, or more with ids_only)",
    ),
    page_after: Optional[str] = Query(
        None, alias="page[after]", description="Cursor for next page"
    ),
    page_before: Optional[str] = Query(
        None, alias="page[before]", description="Cursor for previous page"
    ),
    db: AsyncSession = Depends(get_db),
):
    """Search phenopackets with full-text and structured filters.

    Without ``sort``, results are ordered by relevance when ``q`` is given, then
    newest first.

    **Visibility:** anonymous callers and viewers search published content only.
    Curators search all non-archived records, including drafts.
    """
    if page_size > _MAX_PAGE_SIZE and not ids_only:
        raise HTTPException(
            status_code=422,
            detail=f"page[size] must not exceed {_MAX_PAGE_SIZE} unless ids_only=true",
        )
    if page_number is not None and (page_after or page_before):
        raise HTTPException(
            status_code=400,
            detail="page[number] cannot be combined with page[after] or page[before]",
        )
    if page_after and page_before:
        raise HTTPException(
            status_code=400,
            detail="page[after] cannot be combined with page[before]",
        )
    if sort and page_number is None:
        raise HTTPException(status_code=400, detail="sort requires page[number]")

    filters = search.filters.link_params()
    if ids_only:
        filters["ids_only"] = "true"
    base_url = str(request.url.path)

    if page_number is not None:
        total = int((await db.execute(search.select_count())).scalar() or 0)
        rows = (
            await db.execute(
                search.select_rows(ids_only=ids_only)
                .order_by(*result_order(search, sort))
                .offset((page_number - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        return build_offset_response(
            data=_items(rows, search, ids_only=ids_only),
            current_page=page_number,
            page_size=page_size,
            total_records=total,
            base_url=base_url,
            filters=filters,
            sort=sort,
        )

    backward = bool(page_before)
    cursor = page_before or page_after
    stmt = search.select_rows(ids_only=ids_only)
    if cursor:
        try:
            stmt = stmt.where(
                search.beyond_cursor(decode_cursor(cursor), backward=backward)
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail=f"Invalid cursor format: {exc}"
            ) from exc
    stmt = stmt.order_by(
        *(
            [column.asc() for column in search.position]
            if backward
            else result_order(search)
        )
    )
    # Fetch one extra row to detect whether there are more pages.
    rows = list((await db.execute(stmt.limit(page_size + 1))).all())
    has_more = len(rows) > page_size
    rows = rows[:page_size]
    if backward:
        rows.reverse()

    return build_cursor_response(
        data=_items(rows, search, ids_only=ids_only),
        page_size=page_size,
        # A cursor always comes from a page on its other side.
        has_next=backward or has_more,
        has_prev=has_more if backward else bool(page_after),
        start_cursor=_cursor(rows[0]) if rows else None,
        end_cursor=_cursor(rows[-1]) if rows else None,
        base_url=base_url,
        filters=filters,
    )


def result_order(search: PhenopacketSearch, sort: Optional[str] = None) -> List[Any]:
    """Return the order of the results: ``sort``, then the default order.

    The default order ends in the unique record id. Without that, records that
    tie on everything else could be skipped or repeated between pages.
    """
    order = [column.desc() for column in search.position]
    return (
        [*parse_sort_parameter(sort, content=search.content), *order] if sort else order
    )


def _items(
    rows: Any, search: PhenopacketSearch, *, ids_only: bool
) -> List[Dict[str, Any]]:
    """Format result rows as JSON:API items."""

    def attributes(row: Any) -> Dict[str, Any]:
        if ids_only:
            return {"id": row.phenopacket_id}
        if search.is_curator:
            return row.phenopacket
        return redact_public_document(row.phenopacket)

    return [
        {
            "id": row.phenopacket_id,
            "type": "phenopacket",
            "attributes": attributes(row),
            "meta": {"search_rank": row.search_rank},
        }
        for row in rows
    ]


def _cursor(row: Any) -> str:
    """Encode the row's position in the default order."""
    position = {"created_at": row.created_at, "id": row.id}
    if row.search_rank is not None:
        position["rank"] = row.search_rank
    return encode_cursor(position)


@router.get("/search/facets")
async def get_search_facets(
    search: PhenopacketSearch = Depends(get_search),
    db: AsyncSession = Depends(get_db),
):
    """Get facet counts for the records that the same search would return."""
    facets: Dict[str, List[Dict[str, Any]]] = {
        "sex": [],
        "hasVariants": [],
        "pathogenicity": [],
        "genes": [],
        "phenotypes": [],
    }
    for facet, value, label, count in (await db.execute(search.select_facets())).all():
        if facet == "hasVariants":
            value = value == "true"
            label = "Yes" if value else "No"
        facets[facet].append({"value": value, "label": label, "count": count})
    for items in facets.values():
        items.sort(key=lambda item: (-item["count"], str(item["value"])))
    facets["hasVariants"].sort(key=lambda item: not item["value"])
    return {"facets": facets}
