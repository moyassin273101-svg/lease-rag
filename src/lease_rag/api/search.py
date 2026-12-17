"""Keyword search over the chunks the current user may read (Phase 5a).

``POST /search`` — the query travels in the body, never in the URL, so it reaches no access log,
proxy log, or browser history. Which chunks exist for the caller is decided by the database (RLS
under the user's context), exactly as for ``/contracts``; archived contracts are left out. The
query text is not logged and not written to the audit log.

Response fields are an allow-list: no score, no total, no chunk or document ID.
"""

from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from lease_rag.api.deps import RequestContext, RouteLimit, require_permission
from lease_rag.domain.permissions import Permission
from lease_rag.infrastructure.repositories import search_chunks
from lease_rag.log import request_id_var
from lease_rag.search.text import query_terms, snippet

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


class SearchOut(BaseModel):
    results: list[SearchResultOut]
    request_id: str


@router.post("")
async def search(
    body: SearchIn,
    context: Annotated[
        RequestContext,
        Depends(require_permission(Permission.CONTRACT_READ, SEARCH_LIMIT), scope="function"),
    ],
) -> SearchOut:
    """The best-matching passages of the caller's contracts for a question or keywords."""
    terms = query_terms(body.query)
    hits = await search_chunks(context.tx, context.principal, terms, body.limit)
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
            )
        )
    return SearchOut(results=results, request_id=request_id_var.get())
