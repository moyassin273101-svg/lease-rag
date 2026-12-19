"""Reciprocal Rank Fusion (search/fusion.py) and the query-vector fallback of POST /search."""

import asyncio
import logging
import time

import pytest

from lease_rag.api.search import query_vector
from lease_rag.providers.fake import FakeProvider
from lease_rag.providers.local_embedder import EmbedderUnavailable
from lease_rag.search.fusion import Ranking, fuse


def test_an_item_in_both_lists_beats_items_in_one() -> None:
    keyword = Ranking(["a", "b", "c"], 1.0)
    vector = Ranking(["d", "c", "e"], 1.0)
    assert fuse([keyword, vector], k=60, limit=3) == ["c", "a", "d"]


def test_weights_decide_between_lists() -> None:
    keyword = Ranking(["k1", "k2"], 1.0)
    vector = Ranking(["v1", "v2"], 0.7)
    assert fuse([keyword, vector], k=60, limit=4) == ["k1", "k2", "v1", "v2"]
    assert fuse([Ranking(["k1"], 0.5), Ranking(["v1"], 1.0)], k=60, limit=2) == ["v1", "k1"]


def test_scores_are_weight_over_k_plus_rank() -> None:
    # k = 1: "b" scores 1/(1+2) + 1/(1+1) = 0.83, "a" 1/(1+1) = 0.5, "c" 1/(1+3) = 0.25.
    assert fuse([Ranking(["a", "b", "c"], 1.0), Ranking(["b"], 1.0)], k=1, limit=3) == [
        "b",
        "a",
        "c",
    ]


def test_equal_scores_keep_the_order_of_first_appearance() -> None:
    assert fuse([Ranking(["a", "b"], 1.0), Ranking(["c", "d"], 1.0)], k=60, limit=4) == [
        "a",
        "c",
        "b",
        "d",
    ]


def test_a_repeated_item_counts_once_per_list_at_its_best_rank() -> None:
    assert fuse([Ranking(["a", "a", "b"], 1.0)], k=60, limit=5) == ["a", "b"]


def test_limit_and_empty_lists() -> None:
    assert fuse([Ranking(["a", "b", "c"], 1.0)], k=60, limit=2) == ["a", "b"]
    assert fuse([Ranking([], 1.0), Ranking(["x"], 0.7)], k=60, limit=10) == ["x"]
    assert fuse([], k=60, limit=10) == []
    assert fuse([Ranking(["a"], 1.0)], k=60, limit=0) == []


def test_invalid_parameters_are_refused() -> None:
    with pytest.raises(ValueError, match="k must"):
        fuse([Ranking(["a"], 1.0)], k=0, limit=1)
    with pytest.raises(ValueError, match="weights"):
        fuse([Ranking(["a"], -1.0)], k=60, limit=1)


class _Down(FakeProvider):
    async def embed_query(self, text: str) -> list[float]:
        raise EmbedderUnavailable("ConnectionRefusedError")


class _NotFinite(FakeProvider):
    async def embed_query(self, text: str) -> list[float]:
        return [float("nan")] * self.dimension


def test_without_an_embedder_search_uses_keywords_only() -> None:
    assert asyncio.run(query_vector(None, "query")) is None


def test_the_query_vector_is_a_pgvector_literal() -> None:
    literal = asyncio.run(query_vector(FakeProvider(8), "query"))
    assert literal is not None
    assert literal.startswith("[")
    assert literal.endswith("]")
    assert len(literal.strip("[]").split(",")) == 8


@pytest.mark.parametrize("provider", [_Down(8), _NotFinite(8)])
def test_a_failing_embedder_falls_back_to_keywords_and_logs_no_query(
    provider: FakeProvider, caplog: pytest.LogCaptureFixture
) -> None:
    query_text = "عقد المستأجر الاختباري رقم 4711"
    with caplog.at_level(logging.WARNING, logger="lease_rag.api.search"):
        assert asyncio.run(query_vector(provider, query_text)) is None
    assert [r.getMessage() for r in caplog.records] == [
        "query embedding unavailable; keyword search only"
    ]
    assert all(query_text not in str(r.__dict__) for r in caplog.records)


def test_a_slow_embedder_falls_back_to_keywords_within_the_timeout(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The user's transaction is open while the query is embedded (review of #25)."""

    class Slow(FakeProvider):
        async def embed_query(self, text: str) -> list[float]:
            await asyncio.sleep(5)
            return await super().embed_query(text)

    started = time.perf_counter()
    assert asyncio.run(query_vector(Slow(8), "query text", 0.2)) is None
    assert time.perf_counter() - started < 2
    assert "keyword search only" in caplog.text
    assert "query text" not in caplog.text
