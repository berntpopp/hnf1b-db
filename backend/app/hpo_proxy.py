"""Empty placeholder for the removed ``/api/v2/hpo`` proxy.

The proxy had no consumer: the frontend and the MCP server use the local
vocabulary under ``/api/v2/ontology/hpo``. ``app.main`` still includes this
router; delete this module together with that import.
"""

from fastapi import APIRouter

router = APIRouter()
