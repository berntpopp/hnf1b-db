"""Search schemas - Pydantic models for search API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class SearchResultItem(BaseModel):
    """Individual search result item."""

    id: str = Field(..., description="Unique identifier")
    label: str = Field(..., description="Display label")
    type: str = Field(..., description="Entity type (Gene, Variant, Phenopacket, etc.)")
    subtype: str | None = Field(None, description="Entity subtype")
    extra_info: str | None = Field(None, description="Additional context info")
    score: float | None = Field(None, description="Search relevance score")

    model_config = {"from_attributes": True}


class AutocompleteResponse(BaseModel):
    """Response for autocomplete endpoint."""

    results: list[SearchResultItem] = Field(default_factory=list)


class GlobalSearchResponse(BaseModel):
    """Response for global search endpoint."""

    results: list[SearchResultItem] = Field(default_factory=list)
    total: int = Field(
        ..., description="Total matching results (of the requested type, if any)"
    )
    page: int = Field(1, description="Current page number")
    page_size: int = Field(20, description="Results per page")
    summary: dict[str, int] = Field(
        default_factory=dict,
        description="Result counts grouped by type, whatever type was requested",
    )
