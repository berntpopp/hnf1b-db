"""Search services sub-package.

- ``pagination``     — ``PaginationParams`` dataclass
- ``global_search``  — ``GlobalSearchService``

Phenopacket search and its facets live in ``app.phenopackets.search_query``.
"""

from .global_search import GlobalSearchService
from .pagination import PaginationParams

__all__ = ["PaginationParams", "GlobalSearchService"]
