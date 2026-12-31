"""Search latency on a generated data set (development only, F-93).

    python -m lease_rag.dev.measure_search [--contracts 1000] [--runs 40] [--plans]

Needs the separate development database that ``lease_rag.dev.loadgen`` filled, the API settings
of ``.env.dev`` with ``LEASE_DEV_AUTH=true``, and the development requirements. For the hybrid
rows the ``LEASE_EMBEDDING_*`` settings must name the embedder and every chunk must have its
embedding (``lease_rag.infrastructure.backfill_embeddings``). Two measurements, each as a city
user (two of ten cities) and as a user who reads everything (``contract:read_all``):

1. ``POST /search`` through the real application in this process (session, rate limit, RLS, the
   audit row of a read-all read, snippet building): wall time per request, keyword only and
   hybrid (the query embedding included).
2. The keyword statement alone as the runtime role with the user context set, under
   ``EXPLAIN (ANALYZE, BUFFERS)``: execution time with the planner free to use the GIN index,
   and with bitmap scans switched off in that transaction (a GIN index can only be used through
   a bitmap scan, so this is the statement without the index).

It prints percentiles and plan facts only. The queries are made of the generator's words.
"""

import argparse
import asyncio
import json
import math
import statistics
import sys
import time
from collections.abc import Sequence
from typing import Any, Final
from uuid import UUID

from lease_rag.dev.data import dev_id
from lease_rag.dev.loadgen import lessee_of, number_of
from lease_rag.dev.synthetic import NotDevelopment, require_development
from lease_rag.infrastructure.repositories import _KEYWORD_CANDIDATES
from lease_rag.search.text import query_terms

USERS: Final = {"city user": "city_a", "read_all": "reader"}
KINDS: Final = ("rare", "number", "name", "clause", "common")
GIN_INDEX: Final = "contract_chunks_search_tsv_idx"
_ORIGIN: Final = "http://testserver"
_LIMIT: Final = 10
# The statement of the API under EXPLAIN: two constants of the code base, no input.
_PLAN: Final = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + _KEYWORD_CANDIDATES


def query(kind: str, step: int, contracts: int) -> str:
    """A query of one kind; ``step`` varies the contract it names."""
    index = 1 + (step * 7919) % contracts
    if kind == "rare":
        # Only a value of one contract: no word that most passages hold.
        return number_of(index)
    if kind == "number":
        return f"رقم العقد {number_of(index)}"
    if kind == "name":
        return f"عقد المستأجر {lessee_of(index)}"
    if kind == "clause":
        return "التزامات المستأجر بالصيانة الدورية والإصلاحات"
    return "قيمة الإيجار السنوية في هذا العقد على الطرف الثاني"


def percentile(values: Sequence[float], share: float) -> float:
    """The value below which ``share`` of the measurements lie (nearest rank: the rank is
    ``ceil(share * n)``; the small margin keeps 0.95 * 20 from rounding up to 20)."""
    ordered = sorted(values)
    rank = math.ceil(share * len(ordered) - 1e-9)
    return ordered[min(len(ordered) - 1, max(0, rank - 1))]


def _nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    found = [plan]
    for child in plan.get("Plans", []):
        found.extend(_nodes(child))
    return found


def plan_facts(explained: Any) -> dict[str, Any]:
    """Execution time, whether the GIN index was used, and the buffers of the whole statement."""
    document = json.loads(explained) if isinstance(explained, str) else explained
    top = document[0]
    nodes = _nodes(top["Plan"])
    return {
        "ms": float(top["Execution Time"]),
        "gin": any(node.get("Index Name") == GIN_INDEX for node in nodes),
        "seq_scan": any(
            node["Node Type"] == "Seq Scan" and node.get("Relation Name") == "contract_chunks"
            for node in nodes
        ),
        "buffers_hit": int(top["Plan"].get("Shared Hit Blocks", 0)),
        "buffers_read": int(top["Plan"].get("Shared Read Blocks", 0)),
    }


async def measure_statement(contracts: int, runs: int, show_plans: bool) -> list[list[str]]:
    from lease_rag.config import Settings
    from lease_rag.infrastructure.db import Database
    from lease_rag.infrastructure.repositories import load_principal

    rows: list[list[str]] = []
    settings = Settings()
    database = await Database.connect(settings)
    # The values the API passes (search_chunks and keyword_candidates), from the same settings.
    depth = max(_LIMIT, settings.search_depth)
    candidates = max(depth, settings.search_keyword_candidates)
    try:
        for label, username in USERS.items():
            user: UUID = dev_id("user", username)
            for kind in KINDS:
                for mode in ("index allowed", "bitmap scans off"):
                    facts: list[dict[str, Any]] = []
                    for step in range(runs + 2):
                        terms = query_terms(query(kind, step, contracts))
                        async with database.user_transaction(user) as tx:
                            principal = await load_principal(tx)
                            if principal is None:
                                raise RuntimeError("a development user is missing: run the seed")
                            # The duration is wanted also where it is over the role's limit.
                            await tx.execute("SET LOCAL statement_timeout = '9s'")
                            if mode == "bitmap scans off":
                                await tx.execute("SET LOCAL enable_bitmapscan = off")
                            # Written reason for the one suppression: _PLAN is the constant
                            # "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " in front of the API's
                            # own constant statement. Nothing from a request, a file or a model
                            # reaches it; the values travel as bind parameters. A second copy
                            # of the statement text would measure something else over time.
                            # nosemgrep: lease-rag-sql-built-from-strings
                            explained = await tx.fetchval(
                                _PLAN, terms, depth, candidates, None, None
                            )
                        if step >= 2:  # the first two warm the cache
                            facts.append(plan_facts(explained))
                        if show_plans and step == 2:
                            sys.stdout.write(f"\n--- plan: {label}, {kind}, {mode}\n")
                            sys.stdout.write(json.dumps(json.loads(explained), indent=1)[:6000])
                            sys.stdout.write("\n")
                    times = [fact["ms"] for fact in facts]
                    rows.append(
                        [
                            label,
                            kind,
                            mode,
                            f"{percentile(times, 0.5):.1f}",
                            f"{percentile(times, 0.95):.1f}",
                            "yes" if all(fact["gin"] for fact in facts) else "no",
                            "yes" if any(fact["seq_scan"] for fact in facts) else "no",
                            str(round(statistics.mean(fact["buffers_hit"] for fact in facts))),
                            str(round(statistics.mean(fact["buffers_read"] for fact in facts))),
                        ]
                    )
    finally:
        await database.close()
    return rows


def measure_api(contracts: int, runs: int) -> list[list[str]]:
    from lease_rag.providers.embedding import EmbeddingSettings, build_embedder

    rows = _measure_api(contracts, runs, "keyword", None)
    embedder = build_embedder(EmbeddingSettings())
    if embedder is None:
        sys.stderr.write("no embedder configured: hybrid rows skipped\n")
        return rows
    return rows + _measure_api(contracts, runs, "hybrid", embedder)


class _Counting:
    """Wraps the embedder and counts query vectors returned, so a request that fell back to
    keywords (embedder down or slow) is not reported as hybrid (review of #25)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.name = inner.name
        self.dimension = inner.dimension
        self.answered = 0

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = await self._inner.embed(texts)
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        vector: list[float] = await self._inner.embed_query(text)
        self.answered += 1
        return vector


def _measure_api(contracts: int, runs: int, mode: str, embedder: object) -> list[list[str]]:
    from fastapi.testclient import TestClient

    from lease_rag.config import Settings
    from lease_rag.main import create_app

    # The limits would stop the measurement; everything else is the application as configured.
    settings = Settings(
        rate_limit_api_per_minute=10_000,
        rate_limit_search_per_minute=1_000,
        trusted_origins=(_ORIGIN,),
        session_cookie_secure=False,
        session_cookie_path="/",
    )
    rows: list[list[str]] = []
    counting = None if embedder is None else _Counting(embedder)
    with TestClient(create_app(settings, counting), raise_server_exceptions=False) as client:
        for label, username in USERS.items():
            client.cookies.clear()
            login = client.post(
                "/auth/dev-login", json={"username": username}, headers={"Origin": _ORIGIN}
            )
            if login.status_code != 204:
                raise RuntimeError(f"development login failed: {login.status_code}")
            for kind in KINDS:
                times: list[float] = []
                results = failed = 0
                for step in range(runs + 2):
                    body = {"query": query(kind, step, contracts), "limit": _LIMIT}
                    before = 0 if counting is None else counting.answered
                    started = time.perf_counter()
                    response = client.post("/search", json=body, headers={"Origin": _ORIGIN})
                    elapsed = (time.perf_counter() - started) * 1000
                    fell_back = counting is not None and counting.answered == before
                    if step >= 2 and fell_back:
                        # Answered from keywords alone: counted as failed, not timed as hybrid.
                        failed += 1
                    elif step >= 2:
                        times.append(elapsed)
                        if response.status_code == 200:
                            results += len(response.json()["results"])
                        else:
                            # For example the statement timeout of the runtime role.
                            failed += 1
                rows.append(
                    [
                        label,
                        mode,
                        kind,
                        f"{percentile(times, 0.5):.1f}" if times else "-",
                        f"{percentile(times, 0.95):.1f}" if times else "-",
                        f"{results / len(times):.1f}" if times else "-",
                        str(failed),
                    ]
                )
    return rows


def table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lease_rag.dev.measure_search")
    parser.add_argument("--contracts", type=int, default=1000, help="as given to loadgen")
    parser.add_argument("--runs", type=int, default=40, help="measured requests per row")
    parser.add_argument("--plans", action="store_true", help="print one plan per row (JSON)")
    arguments = parser.parse_args(argv)
    try:
        require_development()
    except NotDevelopment as refusal:
        sys.stderr.write(f"refused: {refusal}\n")
        return 2
    statement = asyncio.run(measure_statement(arguments.contracts, arguments.runs, arguments.plans))
    api = measure_api(arguments.contracts, arguments.runs)
    sys.stdout.write("\nPOST /search, wall time in this process (ms)\n\n")
    sys.stdout.write(table(("user", "search", "query", "p50", "p95", "results", "failed"), api))
    sys.stdout.write("\nKeyword statement, EXPLAIN (ANALYZE, BUFFERS) execution time (ms)\n\n")
    sys.stdout.write(
        table(
            ("user", "query", "mode", "p50", "p95", "GIN used", "seq scan", "hit", "read"),
            statement,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
