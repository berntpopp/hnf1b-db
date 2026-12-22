"""Placeholder for the removed ``/api/v2/clinical/*`` endpoints.

They had no consumer and returned wrong cohorts. This empty router only keeps the
import in ``app.main`` working; delete the file together with that import.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/api/v2/clinical", tags=["clinical-features"])
