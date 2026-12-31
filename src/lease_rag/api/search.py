"""Search over the chunks the current user may read (Phase 5a; hybrid since P-16).

``POST /search`` — the query travels in the body, never in the URL, so it reaches no access log,
proxy log, or browser history. Which chunks exist for the caller is decided by the database (RLS
under the user's context), exactly as for ``/contracts``; archived contracts are left out. The
query text is not logged and not written to the audit log.

Keyword candidates and, when a query embedder is configured, vector candidates are fused by
Reciprocal Rank Fusion (phase6-plan.md 5); both arms run in the caller's transaction under RLS.
If the query embedding fails, the answer comes from the keyword candidates alone and only that
fact is logged, never the query.

Response fields are an allow-list: no score, no total, no chunk or document ID.
"""

import asyncio
import logging
from typing import Annotated, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from lease_rag.api.deps import RequestContext, RouteLimit, require_permission
from lease_rag.config import Settings
from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.repositories import SearchTuning, number_words, search_chunks
from lease_rag.infrastructure.vectors import vector_literal
from lease_rag.log import request_id_var
from lease_rag.ports.llm import EmbeddingProvider
from lease_rag.providers.local_embedder import EmbedderUnavailable
from lease_rag.search.text import query_terms, snippet

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/search", tags=["search"])

MAX_RESULTS: Final = 20  # the server's maximum k
DEFAULT_RESULTS: Final = 10
MAX_QUERY_CHARS: Final = 500
# 30 searches per user and minute by default (Architect decision 2026-12-15, within ADR-0010).
SEARCH_LIMIT: Final = RouteLimit("search", "rate_limit_search_per_minute", "search_rate_limit")


class SearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUERY_CHARS)
    ]
    limit: int = Field(default=DEFAULT_RESULTS, ge=1, le=MAX_RESULTS)
    # The derived status of the contracts searched. A contract whose number stands in the query
    # is searched whatever its status. The search screen opens on "active".
    status: Literal["active", "expired", "renewed", "not_started", "any"] = "any"


class HighlightOut(BaseModel):
    # Offsets into ``snippet`` in UTF-16 code units (JavaScript string indexes); end exclusive.
    start: int
    end: int


class SearchResultOut(BaseModel):
    contract_id: UUID
    contract_number: str
    city_name: str  # the Arabic name
    page: int
    snippet: str  # plain text; never markup
    highlights: list[HighlightOut]
    # The contract has a newer document version that is not the current one (not processed yet,
    # or failed): the passage is from the version before it.
    newer_version_pending: bool
    status: Literal["active", "expired", "renewed", "not_started"]


class SearchOut(BaseModel):
    results: list[SearchResultOut]
    request_id: str


def tuning(settings: Settings) -> SearchTuning:
    return SearchTuning(
        keyword_candidates=settings.search_keyword_candidates,
        depth=settings.search_depth,
        rrf_k=settings.search_rrf_k,
        keyword_weight=settings.search_keyword_weight,
        vector_weight=settings.search_vector_weight,
        ef_search=settings.search_ef_search,
    )


async def query_vector(
    embedder: EmbeddingProvider | None, query: str, timeout_seconds: float = 2.0
) -> str | None:
    """The query as a pgvector literal, or None (no embedder, it failed, or it took longer than
    ``timeout_seconds``: keywords only). The user's transaction is open meanwhile, so the wait is
    bounded well below the idle-in-transaction limit of the runtime role (review of #25)."""
    if embedder is None:
        return None
    try:
        return vector_literal(await asyncio.wait_for(embedder.embed_query(query), timeout_seconds))
    except (EmbedderUnavailable, ValueError, TimeoutError):
        # ValueError: a reply with a non-finite value. Neither the query nor the error text.
        logger.warning("query embedding unavailable; keyword search only")
        return None


@router.post("")
async def search(
    body: SearchIn,
    request: Request,
    context: Annotated[
        RequestContext,
        Depends(require_permission(Permission.CONTRACT_READ, SEARCH_LIMIT), scope="function"),
    ],
) -> SearchOut:
    """The best-matching passages of the caller's contracts for a question or keywords."""
    terms = query_terms(body.query)
    settings = request.app.state.settings
    # F-118: the query embedding runs while the keyword statement runs.
    vector = asyncio.ensure_future(
        query_vector(request.app.state.embedder, body.query, settings.search_embed_timeout_seconds)
    )
    try:
        hits = await search_chunks(
            context.tx,
            context.principal,
            terms,
            body.limit,
            tuning(settings),
            vector,
            statuses=None if body.status == "any" else (body.status,),
            named=number_words(body.query),
        )
    finally:
        if not vector.done():
            vector.cancel()
    results = []
    for hit in hits:
        cut = snippet(hit.text, terms)
        results.append(
            SearchResultOut(
                contract_id=hit.contract_id,
                contract_number=hit.contract_number,
                city_name=hit.city_name_ar,
                page=hit.page,
                snippet=cut.text,
                highlights=[HighlightOut(start=a, end=b) for a, b in cut.highlights],
                newer_version_pending=hit.newer_version_pending,
                status=hit.status,
            )
        )
    return SearchOut(results=results, request_id=request_id_var.get())
