"""HNF1B Phenopackets API v2 - Complete replacement with GA4GH Phenopackets."""

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app import hpo_proxy, variant_validator_endpoint
from app.api import auth_endpoints
from app.api.admin import router as admin_router
from app.api.version import router as version_router
from app.auth.email import wait_for_pending_emails
from app.auth.maintenance import prepare_auth
from app.comments.routers import router as comments_router
from app.core.cache import cache, close_cache, init_cache
from app.core.config import settings
from app.core.exceptions import InternalErrorMiddleware, register_exception_handlers
from app.core.logging_config import configure_logging
from app.core.mv_cache import init_mv_cache
from app.core.request_id import RequestIdMiddleware
from app.core.security_headers import SecurityHeadersMiddleware
from app.core.version import APP_VERSION, PHENOPACKET_SCHEMA_VERSION
from app.database import async_session_maker, engine
from app.ontology import routers as ontology_router
from app.phenopackets import clinical_endpoints
from app.phenopackets.routers import router as phenopackets_router
from app.publications import endpoints as publication_endpoints
from app.reference import router as reference_router
from app.search.routers import router as search_router
from app.seo import router as seo_router
from app.users.mentionable import router as users_mentionable_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager.

    Database schema is now managed by Alembic migrations.
    Run 'uv run alembic upgrade head' to initialize/update the database schema.

    Initializes:
    - Redis cache connection (with in-memory fallback)
    - Materialized view availability cache (O(1) lookups)
    """
    # Application startup
    configure_logging(settings.LOG_LEVEL)
    await init_cache()  # Initialize Redis cache

    # Initialize materialized view cache (checks availability once at startup)
    async with async_session_maker() as db:
        await init_mv_cache(db)
        await prepare_auth(db)

    yield
    # Cleanup on shutdown
    await wait_for_pending_emails(timeout=5)
    await close_cache()  # Close Redis connection
    await engine.dispose()


# Create FastAPI application
app = FastAPI(
    title="HNF1B Phenopackets API",
    description="GA4GH Phenopackets v2 compliant API for HNF1B disease data",
    version=APP_VERSION,
    lifespan=lifespan,
    openapi_url="/api/v2/openapi.json",  # OpenAPI spec at /api/v2/openapi.json
    docs_url="/api/v2/docs",
    redoc_url="/api/v2/redoc",
)

# Register standardized exception handlers (Wave 2 T11)
register_exception_handlers(app)

# First, i.e. innermost, so 500 responses pass through the middlewares below.
app.add_middleware(InternalErrorMiddleware)

# Security headers middleware (runs on every response, before CORS)
app.add_middleware(SecurityHeadersMiddleware)

# Request ID middleware (Wave 6 T2): generate or accept X-Request-ID
# per request so exception handlers and downstream logging can
# correlate to a single frontend request. Starlette processes
# middleware in reverse registration order (LIFO), so the inbound
# request path here is:
#
#     CORS  →  RequestId  →  SecurityHeaders  →  app handler
#
# RequestId runs BEFORE SecurityHeaders and the app handler, which
# is what matters: request.state.request_id is populated before any
# handler or exception handler reads it. CORS still runs first
# because it is registered last, but CORS does not read
# request.state.
app.add_middleware(RequestIdMiddleware)

# Configure CORS with environment-based settings
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.get_cors_origins_list(),  # Environment-specific origins
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],  # Specific methods
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],  # Specific headers
    expose_headers=["Retry-After", "X-Request-ID"],
)


# Include routers
app.include_router(phenopackets_router, prefix="/api/v2")
app.include_router(clinical_endpoints.router)
app.include_router(publication_endpoints.router)
app.include_router(auth_endpoints.router)
app.include_router(admin_router)
app.include_router(hpo_proxy.router)
app.include_router(variant_validator_endpoint.router)
app.include_router(ontology_router.router, prefix="/api/v2")
app.include_router(reference_router.router, prefix="/api/v2")
app.include_router(search_router, prefix="/api/v2")
app.include_router(seo_router, prefix="/api/v2/seo")
app.include_router(comments_router, prefix="/api/v2")
app.include_router(users_mentionable_router, prefix="/api/v2")
app.include_router(version_router, prefix="/api/v2")

# --- Wave 5a dev-mode quick-login — Layer 2 conditional mount ------------
#
# Only import and register ``app.api.dev_endpoints`` when BOTH flags are
# set. The dev_endpoints module has its own hard assert that backstops this
# check, and Layer 1 (``Settings`` validator) already refuses to boot the
# app with ``enable_dev_auth=True`` outside development, so reaching this
# branch in production is cryptographically* unlikely (*not really, but
# close enough — three independent guards all have to be bypassed).
if settings.enable_dev_auth and settings.environment == "development":
    from app.api import dev_endpoints  # noqa: E402

    app.include_router(dev_endpoints.router)

    logger.warning("=" * 60)
    logger.warning("DEV AUTH ROUTER MOUNTED — DO NOT RUN IN PRODUCTION")
    logger.warning("POST /api/v2/dev/login-as/{username} is live")
    logger.warning("=" * 60)


# Root endpoint
@app.get("/")
async def root():
    """Root endpoint with API information."""
    return {
        "name": "HNF1B Phenopackets API",
        "version": APP_VERSION,
        "description": "GA4GH Phenopackets v2 compliant API",
        "documentation": "/api/v2/docs",
        "endpoints": {
            "phenopackets": "/api/v2/phenopackets",
            "clinical": "/api/v2/clinical",
            "reference": "/api/v2/reference",
        },
        "standards": {
            "phenopackets": "GA4GH Phenopackets v2.0",
            "ontologies": {
                "HPO": "Human Phenotype Ontology",
                "MONDO": "Mondo Disease Ontology",
                "LOINC": "Logical Observation Identifiers Names and Codes",
            },
        },
    }


async def _database_ready() -> tuple[bool, str | None]:
    """Check whether the primary database is reachable.

    ``/health`` is public, so the driver's message (host, user name) goes to
    the log and the response only says that the dependency is unavailable.
    """
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True, None
    except Exception as exc:
        logger.warning("Database health check failed: %s", exc)
        return False, "unavailable"


async def _cache_ready() -> tuple[bool, str | None]:
    """Check whether the cache dependency is reachable."""
    if not cache.is_connected or cache._redis is None:
        return False, "Redis cache is not connected"
    try:
        await cache._redis.ping()
        return True, None
    except Exception as exc:
        logger.warning("Redis health check failed: %s", exc)
        return False, "unavailable"


@app.get("/health/live")
@app.get("/livez")
async def liveness_check() -> dict[str, Any]:
    """Lightweight liveness endpoint for process-level health checks."""
    return {
        "status": "alive",
        "version": APP_VERSION,
        "phenopackets_schema": PHENOPACKET_SCHEMA_VERSION,
    }


@app.get("/health/ready")
@app.get("/health")
async def health_check() -> JSONResponse:
    """Dependency-aware readiness endpoint."""
    db_ready, db_error = await _database_ready()
    cache_ready, cache_error = await _cache_ready()
    is_ready = db_ready and cache_ready

    payload = {
        "status": "healthy" if is_ready else "degraded",
        "version": APP_VERSION,
        "phenopackets_schema": PHENOPACKET_SCHEMA_VERSION,
        "ready": is_ready,
        "dependencies": {
            "database": {
                "ready": db_ready,
                "error": db_error,
            },
            "cache": {
                "ready": cache_ready,
                "backend": "redis",
                "error": cache_error,
            },
        },
    }
    return JSONResponse(status_code=200 if is_ready else 503, content=payload)


# API information endpoint
@app.get("/api/v2/info")
async def api_info():
    """Get API information and capabilities."""
    return {
        "version": APP_VERSION,
        "phenopackets_version": PHENOPACKET_SCHEMA_VERSION,
        "capabilities": {
            "search": True,
            "aggregation": True,
            "clinical_queries": True,
            "variant_interpretation": True,
            "audit_log": True,
        },
        "supported_ontologies": [
            {"id": "hpo", "name": "Human Phenotype Ontology", "version": "2024-01-01"},
            {"id": "mondo", "name": "Mondo Disease Ontology", "version": "2024-01-01"},
            {"id": "loinc", "name": "LOINC", "version": "2.76"},
            {"id": "omim", "name": "OMIM", "version": "2024-01-01"},
            {"id": "ncit", "name": "NCI Thesaurus", "version": "24.01"},
        ],
        "endpoints": [
            {
                "path": "/api/v2/phenopackets",
                "description": "Core phenopacket CRUD operations",
            },
            {
                "path": "/api/v2/phenopackets/search",
                "description": "Advanced phenopacket search",
            },
            {
                "path": "/api/v2/search/global",
                "description": "Global unified search",
            },
            {
                "path": "/api/v2/phenopackets/aggregate",
                "description": "Data aggregation endpoints",
            },
            {
                "path": "/api/v2/clinical",
                "description": "Clinical feature-specific queries",
            },
            {
                "path": "/api/v2/reference",
                "description": "Reference genome data (genes, transcripts, domains)",
            },
        ],
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )
