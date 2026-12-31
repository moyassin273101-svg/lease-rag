"""Application factory.

Run with: ``uvicorn lease_rag.main:create_app --factory --no-access-log --ws none``
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from lease_rag import __version__
from lease_rag.api import admin, auth, chat, chat_archive, contracts, health, me, search, uploads
from lease_rag.api.errors import register_exception_handlers
from lease_rag.api.middleware import (
    REQUEST_ID_HEADER,
    OriginCheckMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from lease_rag.config import Settings
from lease_rag.infrastructure.db import Database
from lease_rag.log import configure_logging
from lease_rag.ports.llm import ChatModel, EmbeddingProvider
from lease_rag.providers.chat_model import ChatModelSettings, build_chat_model
from lease_rag.providers.embedding import EmbeddingSettings, build_embedder
from lease_rag.services.auth import DevAuthenticator, SessionService


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open the ``lease_app`` pool for the life of the process, when a database is configured."""
    settings: Settings = app.state.settings
    if not settings.database_configured:
        yield
        return
    database = await Database.connect(settings)
    app.state.database = database
    app.state.sessions = SessionService(database.auth, settings)
    try:
        yield
    finally:
        await database.close()


_FROM_ENVIRONMENT: Final = object()


def create_app(
    settings: Settings | None = None,
    embedder: EmbeddingProvider | object | None = _FROM_ENVIRONMENT,
    chat_model: ChatModel | object | None = _FROM_ENVIRONMENT,
) -> FastAPI:
    """Build the API application from settings (read from the environment when not given).

    ``embedder``: the query embedder of hybrid search; by default the one the ``LEASE_EMBEDDING_*``
    settings name (none: keyword search only). ``chat_model``: the model of ``POST /api/chat``;
    by default the one the ``LEASE_LLM_*`` settings name (none: chat answers 503)."""
    settings = settings or Settings()
    configure_logging(settings.log_level)
    if embedder is _FROM_ENVIRONMENT:
        embedder = build_embedder(EmbeddingSettings())
    chat_max_tokens = 600
    if chat_model is _FROM_ENVIRONMENT:
        chat_settings = ChatModelSettings()
        chat_model = build_chat_model(chat_settings)
        chat_max_tokens = chat_settings.llm_max_tokens

    app = FastAPI(
        title="Lease-RAG API",
        version=__version__,
        # The interactive documentation pages load scripts from a CDN, which the content security
        # policy and ADR-0010 exclude. Only the schema itself can be enabled, in development.
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.enable_openapi else None,
        lifespan=_lifespan,
    )
    app.state.settings = settings
    app.state.embedder = embedder
    app.state.chat_model = chat_model
    app.state.chat_max_tokens = chat_max_tokens

    # Middleware added last runs first (outermost).
    if settings.cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_allowed_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", REQUEST_ID_HEADER],
            allow_credentials=False,
        )
    app.add_middleware(OriginCheckMiddleware, trusted_origins=settings.trusted_origins)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        SecurityHeadersMiddleware,
        hsts_max_age_seconds=settings.hsts_max_age_seconds if settings.hsts_enabled else None,
    )

    register_exception_handlers(app)
    app.include_router(health.router)
    if settings.database_configured:
        # Every route below declares its access rule (api/deps.py); a test checks that.
        app.include_router(auth.router)
        app.include_router(me.router)
        app.include_router(contracts.router)
        app.include_router(search.router)
        app.include_router(chat.router)
        app.include_router(chat_archive.router)
        app.include_router(admin.router)
        app.include_router(uploads.router)
        if settings.password_login:
            # Interim username and password login (P-18, ADR-0012 addendum).
            app.include_router(auth.password_router)
        if settings.dev_auth and not settings.password_login:
            # Development login (ADR-0012). The settings accept dev_auth only when the
            # environment is "development"; anywhere else the process does not start.
            app.state.authenticator = DevAuthenticator()
            app.include_router(auth.dev_router)
    return app
