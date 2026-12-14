"""Application factory.

Run with: ``uvicorn lease_rag.main:create_app --factory --no-access-log``
"""

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from lease_rag import __version__
from lease_rag.api import health
from lease_rag.api.errors import register_exception_handlers
from lease_rag.api.middleware import (
    REQUEST_ID_HEADER,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from lease_rag.config import Settings
from lease_rag.log import configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the API application from settings (read from the environment when not given)."""
    settings = settings or Settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="Lease-RAG API",
        version=__version__,
        # The interactive documentation pages load scripts from a CDN, which the content security
        # policy and ADR-0010 exclude. Only the schema itself can be enabled, in development.
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.enable_openapi else None,
    )

    # Middleware added last runs first (outermost).
    if settings.cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_allowed_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", REQUEST_ID_HEADER],
            allow_credentials=False,
        )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        SecurityHeadersMiddleware,
        hsts_max_age_seconds=settings.hsts_max_age_seconds if settings.hsts_enabled else None,
    )

    register_exception_handlers(app)
    app.include_router(health.router)
    return app
