"""Stand-ins for the backend endpoints, with the response shapes it really sends.

Each function returns a respx ``side_effect``. They page, filter and count the way
the backend does (see ``contract/openapi.snapshot.json`` and the routers under
``backend/app``), so a test cannot pass on a shape that never occurs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from typing import Any

import httpx

Handler = Callable[[httpx.Request], httpx.Response]

_TYPE_BY_PREFIX = {
    "pp": "Phenopacket",
    "var": "Variant",
    "pub": "Publication",
    "gene": "Gene",
}


def record(pp_id: str, **content: Any) -> dict[str, Any]:
    """Return a ``{phenopacket_id, phenopacket}`` row."""
    body = {"id": pp_id, "subject": {"id": pp_id, "sex": "MALE"}, **content}
    return {"phenopacket_id": pp_id, "phenopacket": body}


def listing(rows: list[dict[str, Any]], max_size: int = 1000) -> Handler:
    """``page[number]``/``page[size]`` list: phenopackets, publications, variants."""

    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        page, size = int(params["page[number]"]), int(params["page[size]"])
        if page < 1 or not 1 <= size <= max_size:
            return httpx.Response(422, json={"detail": []})
        body = {
            "data": rows[(page - 1) * size : page * size],
            "meta": {
                "page": {
                    "currentPage": page,
                    "pageSize": size,
                    "totalPages": -(-len(rows) // size),
                    "totalRecords": len(rows),
                }
            },
            "links": {},
        }
        return httpx.Response(200, json=body)

    return handler


def batch(records: Iterable[dict[str, Any]]) -> Handler:
    """``/phenopackets/batch``: a bare list, in the backend's own order."""
    known = list(records)

    def handler(request: httpx.Request) -> httpx.Response:
        wanted = request.url.params["phenopacket_ids"].split(",")
        rows = [
            {"phenopacket_id": r["phenopacket_id"], "phenopacket": r["phenopacket"]}
            for r in known
            if r["phenopacket_id"] in wanted
        ]
        return httpx.Response(200, json=rows)

    return handler


def term_search(
    ids_by_term: dict[str, list[str]], *, supports_ids_only: bool = True
) -> Handler:
    """``/phenopackets/search`` in cursor mode, filtered by one HPO term.

    Args:
        ids_by_term: Matching ids per HPO id.
        supports_ids_only: ``False`` behaves like a backend without that
            parameter: pages of full documents, at most 100 per page.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        size = int(params["page[size]"])
        if size > (1000 if supports_ids_only else 100):
            return httpx.Response(422, json={"detail": []})
        ids = ids_by_term.get(params["hpo_id"], [])
        start = int(params.get("page[after]", "0"))
        window = ids[start : start + size]
        end = start + len(window)
        slim = supports_ids_only and params.get("ids_only") == "true"
        body = {
            "data": [
                {
                    "id": i,
                    "type": "phenopacket",
                    "attributes": {"id": i} if slim else record(i)["phenopacket"],
                    "meta": {"search_rank": None},
                }
                for i in window
            ],
            "meta": {
                "page": {
                    "pageSize": size,
                    "hasNextPage": end < len(ids),
                    "hasPreviousPage": start > 0,
                    "startCursor": str(start) if window else None,
                    "endCursor": str(end) if window else None,
                }
            },
            "links": {},
        }
        return httpx.Response(200, json=body)

    return handler


def citing(ids: list[str]) -> Handler:
    """``/phenopackets/by-publication/{pmid}``: 404 when nothing cites it."""

    def handler(request: httpx.Request) -> httpx.Response:
        if not ids:
            return httpx.Response(404, json={"detail": "not found"})
        skip = int(request.url.params.get("skip", 0))
        limit = int(request.url.params.get("limit", 100))
        if limit > 500:
            return httpx.Response(422, json={"detail": []})
        body = {
            "data": [record(i) for i in ids[skip : skip + limit]],
            "total": len(ids),
            "skip": skip,
            "limit": limit,
        }
        return httpx.Response(200, json=body)

    return handler


def carriers(rows: list[dict[str, Any]]) -> Handler:
    """``/phenopackets/by-variant/{id}``: a bare list with ``limit``/``offset``."""

    def handler(request: httpx.Request) -> httpx.Response:
        limit = int(request.url.params.get("limit", 500))
        offset = int(request.url.params.get("offset", 0))
        if limit > 1000:
            return httpx.Response(422, json={"detail": []})
        return httpx.Response(200, json=rows[offset : offset + limit])

    return handler


def global_search(items: list[dict[str, Any]]) -> Handler:
    """``/search/global``; *items* are in rank order, typed by their id prefix."""
    typed = [
        {"subtype": None, "extra_info": None, **item}
        | {"type": _TYPE_BY_PREFIX[item["id"].split("_", 1)[0]]}
        for item in items
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        size = int(params["page_size"])
        if not 1 <= size <= 100:
            return httpx.Response(422, json={"detail": []})
        wanted = params.get("type")
        rows = [i for i in typed if wanted is None or i["type"] == wanted]
        # ``summary`` and ``total`` ignore the type filter.
        body = {
            "results": rows[:size],
            "total": len(typed),
            "page": 1,
            "page_size": size,
            "summary": dict(Counter(i["type"] for i in typed)),
        }
        return httpx.Response(200, json=body)

    return handler
