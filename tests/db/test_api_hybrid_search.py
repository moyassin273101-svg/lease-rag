"""Hybrid POST /search on the real database (P-16, phase6-plan.md 5).

The seed's chunks get embeddings from the deterministic fake provider through the real backfill,
so the vector arm has rows to find. The fake's vectors carry no meaning: these tests check access,
contract and audit, not relevance (relevance: lease_rag.dev.evaluation with the real model).
"""

import asyncio
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from dbsupport import ORIGIN, Owner, api_settings, city_id, contract_id, login, user_id
from fastapi.testclient import TestClient

from lease_rag.dev.data import SEARCH_PHRASES
from lease_rag.infrastructure.backfill_embeddings import backfill
from lease_rag.infrastructure.db import Database
from lease_rag.infrastructure.repositories import vector_candidates
from lease_rag.infrastructure.vectors import vector_literal
from lease_rag.providers.embedding import EMBEDDING_DIMENSION
from lease_rag.providers.fake import FakeProvider
from lease_rag.providers.local_embedder import EmbedderUnavailable

ALL = [f"SYN-{n:04d}" for n in range(1, 11)]
# SYN-0010 is archived: left out for everyone, also for who may read the archive.
VISIBLE = {
    "admin": set(ALL[:9]),
    "reader": set(ALL[:9]),
    "city_a": set(ALL[:5]),
    "city_b": {"SYN-0006", "SYN-0007"},
    "nocity": set(),
}
NONSENSE = "zzzunknownzzz"  # no chunk holds it: every result comes from the vector arm


class _Down(FakeProvider):
    async def embed_query(self, text: str) -> list[float]:
        raise EmbedderUnavailable("ConnectionRefusedError")


@pytest.fixture
def embedded(owner: Owner, loop: asyncio.AbstractEventLoop) -> int:
    """Every current seeded chunk with its (fake) embedding, written by the real backfill."""
    return loop.run_until_complete(
        backfill(owner._sql._connection, FakeProvider(EMBEDDING_DIMENSION))
    )


@pytest.fixture
def hybrid(make_client: Any, embedded: int) -> Iterator[TestClient]:
    # The search limit is counted in the database across clients; this module's many searches by
    # one user would reach the default 30 per minute (the limit itself is tested below).
    with make_client(
        embedder=FakeProvider(EMBEDDING_DIMENSION), rate_limit_search_per_minute=1_000
    ) as client:
        yield client


def post(client: TestClient, body: Any) -> Any:
    return client.post("/search", json=body, headers={"Origin": ORIGIN})


def numbers(client: TestClient, query: str, limit: int = 20) -> list[str]:
    response = post(client, {"query": query, "limit": limit})
    assert response.status_code == 200, response.status_code
    return [result["contract_number"] for result in response.json()["results"]]


def test_the_backfill_embedded_every_current_seeded_chunk(embedded: int, owner: Owner) -> None:
    rows = owner.run(
        ("app.contract_chunks", "app.chunk_embeddings", "app.contract_documents"),
        "SELECT count(*) AS chunks, count(e.chunk_id) AS embedded "
        "FROM app.contract_chunks ch "
        "JOIN app.contract_documents d ON d.id = ch.document_id "
        "  AND d.is_current AND d.current_run_id = ch.extraction_run_id "
        "LEFT JOIN app.chunk_embeddings e ON e.chunk_id = ch.id",
    )
    assert embedded == rows[0]["chunks"] == rows[0]["embedded"] > 0


@pytest.mark.parametrize(("username", "visible"), list(VISIBLE.items()))
def test_t6_the_vector_arm_returns_only_chunks_the_user_may_read(
    hybrid: TestClient, username: str, visible: set[str]
) -> None:
    login(hybrid, username)
    found = numbers(hybrid, NONSENSE)
    assert set(found) <= visible
    # The vector arm always has nearest neighbours: every visible current chunk is a candidate.
    assert (found != []) == (visible != set())
    assert "SYN-0010" not in found


@pytest.mark.parametrize(
    ("username", "city", "expected"),
    [
        ("admin", "DAMMAM", {"SYN-0006", "SYN-0007"}),
        ("city_b", "DAMMAM", {"SYN-0006", "SYN-0007"}),
        ("city_a", "DAMMAM", set()),  # the filter never widens access
    ],
)
def test_the_city_filter_narrows_the_vector_arm_inside_rls(
    embedded: int,
    loop: asyncio.AbstractEventLoop,
    username: str,
    city: str,
    expected: set[str],
) -> None:
    async def run() -> set[str]:
        vector = vector_literal(await FakeProvider(EMBEDDING_DIMENSION).embed_query(NONSENSE))
        database = await Database.connect(api_settings(db_pool_min_size=1, db_pool_max_size=1))
        async with database.user_transaction(user_id(username)) as tx:
            found = await vector_candidates(tx, vector, 50, 50, [city_id(city)])
            rows = await tx.fetch(
                "SELECT DISTINCT c.contract_number FROM app.contract_chunks ch "
                "JOIN app.contracts c ON c.id = ch.contract_id WHERE ch.id = ANY($1::uuid[])",
                found,
            )
        await database.close()
        return {row["contract_number"] for row in rows}

    assert loop.run_until_complete(run()) == expected


def test_the_response_contract_is_unchanged(hybrid: TestClient) -> None:
    login(hybrid, "city_b")
    response = post(hybrid, {"query": "chunk SYN-0006", "limit": 1})
    body = response.json()
    assert set(body) == {"results", "request_id"}
    (result,) = body["results"]
    assert set(result) == {
        "contract_id",
        "contract_number",
        "city_name",
        "page",
        "status",
        "snippet",
        "highlights",
        "newer_version_pending",
    }
    # The keyword arm still puts the contract the rare term names first.
    assert result["contract_number"] == "SYN-0006"
    assert result["contract_id"] == str(contract_id("SYN-0006"))


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"query": ""},
        {"query": "x" * 501},
        {"query": "synthetic", "limit": 21},
        {"query": "synthetic", "vector": [0.1, 0.2]},
        {"query": "synthetic", "mode": "vector"},
    ],
)
def test_the_body_is_validated_as_before(hybrid: TestClient, body: Any) -> None:
    login(hybrid, "city_b")
    assert post(hybrid, body).status_code == 422


def test_no_session_is_401(hybrid: TestClient) -> None:
    assert post(hybrid, {"query": "synthetic"}).status_code == 401


def test_the_search_limit_covers_hybrid_search(make_client: Any, embedded: int) -> None:
    with make_client(
        embedder=FakeProvider(EMBEDDING_DIMENSION), rate_limit_search_per_minute=1
    ) as client:
        login(client, "city_a")
        assert [post(client, {"query": NONSENSE}).status_code for _ in range(2)] == [200, 429]


def _read_audit(owner: Owner, marker: int) -> list[tuple[object, ...]]:
    return [
        (row["actor_user_id"], row["target_id"], row["reason_code"], row["detail"])
        for row in owner.audit_since(marker)
        if row["action"] == "contract.read"
    ]


def test_t51_vector_results_allowed_only_by_read_all_are_audited_per_contract(
    hybrid: TestClient, owner: Owner
) -> None:
    login(hybrid, "reader")  # read_all, no city
    marker = owner.audit_marker()
    found = numbers(hybrid, NONSENSE, limit=5)
    assert found != []
    assert _read_audit(owner, marker) == [
        (user_id("reader"), str(contract_id(number)), "read_all", {"operation": "search"})
        for number in sorted(set(found), key=lambda n: str(contract_id(n)))
    ]
    hybrid.cookies.clear()
    login(hybrid, "city_b")  # through the user's own city: no read_all row
    marker = owner.audit_marker()
    assert numbers(hybrid, NONSENSE, limit=5) != []
    assert _read_audit(owner, marker) == []


def test_an_unavailable_embedder_falls_back_to_keywords_and_logs_no_query(
    make_client: Any,
    client: TestClient,
    embedded: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    login(client, "city_a")
    keyword_only = post(client, {"query": "synthetic chunk SYN-0003"}).json()["results"]
    with make_client(embedder=_Down(EMBEDDING_DIMENSION)) as down:
        login(down, "city_a")
        with caplog.at_level(logging.DEBUG):
            response = post(down, {"query": "synthetic chunk SYN-0003"})
            assert numbers(down, NONSENSE) == []  # nothing from a vector arm
    assert response.status_code == 200
    assert response.json()["results"] == keyword_only
    assert "query embedding unavailable; keyword search only" in caplog.text
    assert "SYN-0003" not in caplog.text
    assert NONSENSE not in caplog.text


@pytest.mark.parametrize(
    ("username", "number", "found"),
    [
        ("city_a", "SYN-0002", True),
        ("city_a", "SYN-0004", True),
        ("city_b", "SYN-0006", True),
        ("city_b", "SYN-0002", False),
        ("city_a", "SYN-0006", False),
        ("nocity", "SYN-0004", False),
    ],
)
def test_item_f_the_known_phrases_of_the_seed(
    hybrid: TestClient, username: str, number: str, found: bool
) -> None:
    """frontend/e2e/README.md: each phrase has exactly one expected contract, on page 2."""
    login(hybrid, username)
    phrase = SEARCH_PHRASES[number]
    words = " ".join(phrase.split()[:3])
    response = post(hybrid, {"query": words, "limit": 5})
    assert response.status_code == 200
    results = response.json()["results"]
    if found:
        assert (results[0]["contract_number"], results[0]["page"]) == (number, 2)
        assert results[0]["snippet"] == phrase
    else:
        assert number not in [result["contract_number"] for result in results]


def test_a_query_of_more_than_sixteen_terms_still_answers(hybrid: TestClient) -> None:
    """At most 16 distinct terms count (repositories._KEYWORD_CANDIDATES); the rest are
    ignored, not refused."""
    login(hybrid, "city_b")
    filler = " ".join(f"zz{n:02d}zz" for n in range(16))
    assert post(hybrid, {"query": f"{filler} SYN-0006"}).status_code == 200
    assert numbers(hybrid, f"SYN-0006 {filler}")[0] == "SYN-0006"
