"""Retrieval evaluation on synthetic contracts (development only): recall@k of keyword, vector
and hybrid search.

    python -m lease_rag.dev.evaluation [--count 12] [--seed 7] [--scanned-every 3]

Needs the development database (migrated and seeded), the ingestion credentials of ``.env.dev``,
the development requirements, Tesseract, and a file store (``LEASE_STORE_DIR``) that is the one
any other loader of this database uses: the evaluation takes jobs from the one ingestion queue, so
it must be able to serve any job it claims (without ``--shared-store`` it refuses a database that
holds other registered documents), and the originals it registers must stay where a later
re-processing finds them. It runs the Stage A steps as local processes, WITHOUT the container
isolation of the compose sandboxes, for whatever job is queued: synthetic data and a development
database only, and stop the compose loader first. It generates a synthetic set, registers and
ingests it with the real Stage A steps and loader, asks the questions below as the development
administrator through the same repository queries the API uses (RLS applies), and prints a
recall@k table per search mode: keyword candidates alone, vector candidates alone, and both fused
(the API's hybrid search). The vector rows need the embedder (``LEASE_EMBEDDING_PROVIDER=local``);
with the fake provider they are printed with a warning and mean nothing. Nothing is sent outside
the internal network; the questions and contracts are synthetic.

Three question families, each with a known contract and page:

- ``lookup``: a value of one contract named by its number (the unit on page 1, the rent on
  page 2).
- ``clause``: what a clause says in one contract, named by its number or by its lessee and unit
  (maintenance on page 2, vacating on page 3).
- ``paraphrase`` (F-96, P-16): 20 questions without the contract number and without the clause's
  own words; the contract is named by its lessee only.

A question counts as found at k when one of the first k results is the expected contract AND the
expected page.
"""

import argparse
import asyncio
import hashlib
import sys
import tempfile
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from lease_rag.dev.synthetic import (
    NotDevelopment,
    SyntheticContract,
    build_set,
    require_development,
    scan_kind,
    scanned_pdf,
    text_layer_pdf,
)

KS: Final = (1, 3, 5, 10)
Search = Callable[[str, int], Awaitable[list[tuple[str, int]]]]  # -> (contract number, page)


# (question template, clause that answers it). No contract number and none of the clause's
# words. The page comes from the contract's template (P-19 C: section order varies).
PARAPHRASES: Final = (
    ("هل يسترد {lessee} المبلغ الذي دفعه ضمانا عند المغادرة؟", "deposit"),
    ("من يدفع تكاليف إصلاح الأعطال في المكان الذي استأجره {lessee}؟", "maintenance"),
    ("على كم قسط يسدد {lessee} الأجرة كل سنة؟", "rent"),
    ("كيف يمدد {lessee} اتفاقه مع المالك لسنة أخرى؟", "renewal"),
    ("أين ينظر الخلاف إذا اختلف {lessee} مع المالك؟", "disputes"),
    ("ماذا يجب على {lessee} عند مغادرة العقار نهائيا؟", "vacating"),
    ("هل يحق لـ{lessee} أن يحول المكان إلى نشاط مختلف؟", "use"),
)
PARAPHRASE_COUNT: Final = 20


@dataclass(frozen=True)
class Question:
    family: str  # lookup | clause | paraphrase
    kind: str  # text | scanned
    text: str
    contract_key: str
    page: int


def _field(contract: SyntheticContract, name: str) -> str:
    return next(f.value for f in contract.fields if f.name == name)


def build_questions(contracts: Sequence[SyntheticContract], scanned_every: int) -> list[Question]:
    """Four questions per contract: two of each family."""
    questions: list[Question] = []
    # A renewal has the lessee and unit of the contract it renews: such a pair names two
    # contracts, so its question names the contract by number instead.
    pairs = Counter((_field(c, "lessee_name"), _field(c, "unit_number")) for c in contracts)
    for position, contract in enumerate(contracts, start=1):
        kind = scan_kind(contract, position, scanned_every)
        number = contract.contract_number
        lessee = _field(contract, "lessee_name")
        unit = _field(contract, "unit_number")
        named = (
            f"عقد المستأجر {lessee} للوحدة {unit}"
            if pairs[lessee, unit] == 1
            else f"العقد رقم {number}"
        )
        for family, text, page in (
            ("lookup", f"ما رقم الوحدة في العقد رقم {number}؟", contract.page_of("unit_number")),
            (
                "lookup",
                f"كم قيمة الإيجار السنوية في العقد رقم {number}؟",
                contract.page_of("annual_rent"),
            ),
            ("clause", f"من يتحمل الصيانة في {named}؟", contract.page_of("maintenance")),
            (
                "clause",
                f"ما شروط إخلاء الوحدة في العقد رقم {number}؟",
                contract.page_of("vacating"),
            ),
        ):
            questions.append(Question(family, kind, text, contract.key, page))
    return questions


def paraphrase_questions(
    contracts: Sequence[SyntheticContract], scanned_every: int, count: int = PARAPHRASE_COUNT
) -> list[Question]:
    """``count`` paraphrase questions over the contracts whose lessee names one contract (a
    renewal shares the lessee of the contract it renews)."""
    lessees = Counter(_field(c, "lessee_name") for c in contracts)
    unique = [
        (position, c)
        for position, c in enumerate(contracts, start=1)
        if lessees[_field(c, "lessee_name")] == 1
    ]
    questions: list[Question] = []
    for index in range(count if unique else 0):
        position, contract = unique[index % len(unique)]
        template, topic = PARAPHRASES[index % len(PARAPHRASES)]
        page = contract.page_of(topic)
        kind = scan_kind(contract, position, scanned_every)
        text = template.format(lessee=_field(contract, "lessee_name"))
        questions.append(Question("paraphrase", kind, text, contract.key, page))
    return questions


@dataclass(frozen=True)
class Report:
    rows: list[tuple[str, int, dict[int, float]]]  # (group, questions, recall by k)

    def markdown(self) -> str:
        ks = sorted(self.rows[0][2]) if self.rows else list(KS)
        lines = [
            "| Questions | n | " + " | ".join(f"recall@{k}" for k in ks) + " |",
            "|---|---|" + "---|" * len(ks),
        ]
        for group, count, recall in self.rows:
            cells = " | ".join(f"{recall[k]:.2f}" for k in ks)
            lines.append(f"| {group} | {count} | {cells} |")
        return "\n".join(lines)

    def recall(self, group: str, k: int) -> float:
        return next(recall[k] for name, _, recall in self.rows if name == group)


async def evaluate(
    search: Search,
    questions: Sequence[Question],
    numbers: dict[str, str],
    ks: Sequence[int] = KS,
    show_misses: bool = False,
) -> Report:
    """``numbers``: synthetic key -> the contract number the search returns for it."""
    ranks: list[tuple[Question, int | None]] = []
    for question in questions:
        results = await search(question.text, max(ks))
        wanted = (numbers[question.contract_key], question.page)
        rank = next((i for i, result in enumerate(results, start=1) if result == wanted), None)
        ranks.append((question, rank))
        if show_misses and rank is None:
            sys.stdout.write(f"miss: {question.kind} page {question.page}: {question.text}\n")
    groups: list[tuple[str, Callable[[Question], bool]]] = [
        ("all", lambda q: True),
        ("lookup", lambda q: q.family == "lookup"),
        ("clause", lambda q: q.family == "clause"),
        ("paraphrase", lambda q: q.family == "paraphrase"),
        ("text-layer contracts", lambda q: q.kind == "text"),
        ("scanned contracts (OCR)", lambda q: q.kind == "scanned"),
    ]
    rows = []
    for name, belongs in groups:
        chosen = [rank for question, rank in ranks if belongs(question)]
        if chosen:
            found = {k: sum(1 for r in chosen if r is not None and r <= k) for k in ks}
            rows.append((name, len(chosen), {k: found[k] / len(chosen) for k in ks}))
    return Report(rows)


def write_contracts(
    out: Path, contracts: Sequence[SyntheticContract], seed: int, scanned_every: int
) -> dict[str, Path]:
    """The PDFs of the set; returns key -> path."""
    paths: dict[str, Path] = {}
    for position, contract in enumerate(contracts, start=1):
        data = text_layer_pdf(contract)
        kind = scan_kind(contract, position, scanned_every)
        if kind == "scanned":
            data = scanned_pdf(data, seed * 1000 + position, contract.handwritten)
        # The source item is the file name: seed, generator version and kind are part of it,
        # so a name always carries the same bytes and a second run is a duplicate, never a new
        # version. v2: the P-19 templates.
        paths[contract.key] = out / f"{contract.key}-s{seed}-v2-{kind}.pdf"
        paths[contract.key].write_bytes(data)
    return paths


# The evaluation's contracts that have a current document version (read as the administrator,
# under RLS).
_LOADED: Final = (
    "SELECT DISTINCT c.contract_number FROM app.contracts c "
    "JOIN app.contract_documents d ON d.contract_id = c.id "
    "WHERE c.contract_number = ANY($1::text[]) AND d.is_current"
)
_LOADED_POLLS: Final = 30
_LOADED_POLL_SECONDS: Final = 2.0


class NotLoaded(RuntimeError):
    def __init__(self, missing: int, total: int) -> None:
        super().__init__(
            f"{missing} of {total} evaluation contracts are not loaded (a job failed, or "
            "another loader holds it): no recall is reported"
        )


# Registered contracts (provisional numbers) that are not this evaluation's, as the administrator.
# Contracts, not document versions: a foreign file registered under an evaluation file's name
# is a version of an evaluation contract and passes this check (README: evaluation-only database).
_FOREIGN: Final = (
    "SELECT count(*) FROM app.contracts c "
    "WHERE c.contract_number LIKE 'DOC-%' AND c.contract_number <> ALL($1::text[])"
)


async def _foreign_documents(own: list[str]) -> int:
    from lease_rag.config import Settings
    from lease_rag.dev.data import dev_id
    from lease_rag.infrastructure.db import Database

    database = await Database.connect(Settings())
    try:
        async with database.user_transaction(dev_id("user", "admin")) as tx:
            return int(await tx.fetchval(_FOREIGN, own))
    finally:
        await database.close()


class ForeignDocuments(RuntimeError):
    def __init__(self, count: int) -> None:
        super().__init__(
            f"the database holds {count} registered document(s) that are not this "
            "evaluation's. Their jobs share the queue: run on a database used for the "
            "evaluation only, or pass --shared-store when LEASE_STORE_DIR is the very store "
            "of every loader of this database"
        )


class StoreMissing(RuntimeError):
    def __init__(self, store: Path) -> None:
        super().__init__(
            f"the file store {store} does not exist: set LEASE_STORE_DIR to the store the "
            "loader uses"
        )


def loaded_names(
    numbers: Mapping[str, str], confirmed_numbers: Mapping[str, str]
) -> dict[str, frozenset[str]]:
    """Per key, the contract numbers under which it counts as loaded: the provisional one, and
    the confirmed one when given (a demo rerun after a partial confirmation)."""
    return {
        key: frozenset(n for n in (number, confirmed_numbers.get(key)) if n)
        for key, number in numbers.items()
    }


def provisional_number(pdf: Path) -> str:
    """The number ``ingest.enqueue_document`` gives a new contract (migration 0019)."""
    return "DOC-" + hashlib.sha256(pdf.read_bytes()).hexdigest()[:16].upper()


MODES: Final = ("keyword", "vector", "hybrid")


async def ingest_set(
    contracts: Sequence[SyntheticContract],
    seed: int,
    scanned_every: int,
    shared_store: bool,
    confirmed_numbers: Mapping[str, str] | None = None,
) -> tuple[dict[str, str], Any]:
    """Write, register and ingest a synthetic set with the real Stage A steps and loader, then
    wait until every contract of it is loaded. Returns key -> provisional contract number, and
    the embedder used (the evaluation embeds its queries with it). Shared with
    ``lease_rag.dev.demo_corpus`` (P-19 C), which passes ``confirmed_numbers`` (key -> the number
    a confirmation gives): a contract confirmed by an earlier run counts as loaded under it."""
    from lease_rag.config import Settings
    from lease_rag.dev.data import dev_id
    from lease_rag.infrastructure.db import Database
    from lease_rag.infrastructure.pg import FetchSettings, IngestSettings, connect
    from lease_rag.ingestion import sandbox
    from lease_rag.ingestion.loader import Loader, unique_worker
    from lease_rag.ingestion.register import Submission, register
    from lease_rag.ingestion.store_check import require_store_user
    from lease_rag.providers.embedding import (
        EMBEDDING_DIMENSION,
        EmbeddingSettings,
        build_embedder,
    )
    from lease_rag.providers.fake import FakeProvider

    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        for name in ("pdf", "scratch"):
            (root / name).mkdir()
        paths = write_contracts(root / "pdf", contracts, seed, scanned_every)
        fetch = FetchSettings()
        if not fetch.store_dir.is_dir():
            raise StoreMissing(fetch.store_dir)
        # Files written as another user than the store's are unreadable for the loader.
        require_store_user(fetch.store_dir)
        configured = IngestSettings(scratch_dir=root / "scratch", ingest_poll_seconds=0.05)
        # A label of its own, like every loader process (the job functions compare labels).
        ingest = configured.model_copy(
            update={"ingest_worker": unique_worker(configured.ingest_worker)}
        )
        numbers = {key: provisional_number(path) for key, path in paths.items()}
        if not shared_store:
            # The queue is the database's one queue. With a store of its own this run could
            # not serve another document's job (and would fail it for good), so it runs only
            # where no other registered document exists.
            others = await _foreign_documents(sorted(numbers.values()))
            if others:
                raise ForeignDocuments(others)
        # The item ID is the file name, which carries the key, the seed and the kind.
        codes = await register(
            fetch, [Submission(f"dev:{path.stem}", path) for path in paths.values()]
        )
        sys.stdout.write(f"registered: {len(codes)} ({', '.join(sorted(set(codes)))})\n")
        if not set(codes) <= {"new_contract", "duplicate"}:
            # The expected contract number is derived from the file; that holds only for a
            # contract created from exactly this file. "rejected:item_conflict": the item
            # exists with other content.
            raise RuntimeError("a file was not registered as its own item: recreate the database")

        def stage_a() -> None:
            for step in ("a0", "a1", "a2"):
                sandbox.poll_once(ingest.scratch_dir, step)

        connection = await connect(
            ingest,
            user=ingest.db_ingest_user,
            password=ingest.db_ingest_password,
            application_name="lease-evaluation",
        )
        try:
            # The configured provider (the local embedder), or the fake one in development.
            configured_embedder = build_embedder(EmbeddingSettings())
            if configured_embedder is None:
                sys.stdout.write("warning: no embedder configured; vector rows mean nothing\n")
            embedder = configured_embedder or FakeProvider(EMBEDDING_DIMENSION)
            loader = Loader(connection, ingest, embedder=embedder, between_polls=stage_a)
            outcomes: list[str] = []
            while (outcome := await loader.run_once()) is not None:
                outcomes.append(outcome)
        finally:
            await connection.close()
        sys.stdout.write(f"jobs: {len(outcomes)}, succeeded: {outcomes.count('succeeded')}\n")
        if "duplicate" in codes:
            sys.stdout.write(
                "note: some contracts were registered before; their results come from that "
                "earlier ingestion, not from this run\n"
            )

    # Done only when every contract of THIS set is loaded: "nothing to claim" is not that
    # (another loader may hold a job, a retry may be waiting).
    database = await Database.connect(Settings())
    try:
        names = loaded_names(numbers, confirmed_numbers or {})
        wanted = sorted({name for both in names.values() for name in both})
        missing = len(names)
        for _ in range(_LOADED_POLLS):
            async with database.user_transaction(dev_id("user", "admin")) as tx:
                loaded = {row["contract_number"] for row in await tx.fetch(_LOADED, wanted)}
            missing = sum(1 for both in names.values() if loaded.isdisjoint(both))
            if not missing:
                break
            await asyncio.sleep(_LOADED_POLL_SECONDS)
        else:
            raise NotLoaded(missing, len(names))
    finally:
        await database.close()
    return numbers, embedder


async def _run(
    count: int, seed: int, scanned_every: int, show_misses: bool, shared_store: bool
) -> dict[str, Report]:
    # Imported here: the functions above are used by tests that bring their own wiring.
    from lease_rag.api.search import tuning
    from lease_rag.config import Settings
    from lease_rag.dev.data import dev_id
    from lease_rag.infrastructure.db import Database
    from lease_rag.infrastructure.repositories import (
        chunk_hits,
        load_principal,
        search_chunks,
        vector_candidates,
    )
    from lease_rag.infrastructure.vectors import vector_literal
    from lease_rag.search.text import query_terms

    contracts = build_set(count, seed)
    numbers, embedder = await ingest_set(contracts, seed, scanned_every, shared_store)

    settings = Settings()
    database = await Database.connect(settings)
    administrator = dev_id("user", "admin")
    search_tuning = tuning(settings)
    try:

        def searcher(mode: str) -> Search:
            async def search(query: str, limit: int) -> list[tuple[str, int]]:
                vector = None
                if mode != "keyword":
                    vector = vector_literal(await embedder.embed_query(query))
                async with database.user_transaction(administrator) as tx:
                    principal = await load_principal(tx)
                    if principal is None:
                        raise RuntimeError("the development administrator is missing: run seed")
                    if mode == "vector" and vector is not None:
                        nearest = await vector_candidates(
                            tx, vector, limit, search_tuning.ef_search
                        )
                        hits = await chunk_hits(tx, principal, nearest)
                    else:
                        hits = await search_chunks(
                            tx, principal, query_terms(query), limit, search_tuning, vector
                        )
                    return [(hit.contract_number, hit.page) for hit in hits]

            return search

        questions = build_questions(contracts, scanned_every) + paraphrase_questions(
            contracts, scanned_every
        )
        return {
            mode: await evaluate(searcher(mode), questions, numbers, show_misses=show_misses)
            for mode in MODES
        }
    finally:
        await database.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lease_rag.dev.evaluation")
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--scanned-every", type=int, default=3)
    parser.add_argument("--misses", action="store_true", help="print the questions not found")
    parser.add_argument(
        "--shared-store",
        action="store_true",
        help="LEASE_STORE_DIR is the store of every loader of this database",
    )
    arguments = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        require_development()
    except NotDevelopment as error:
        sys.stderr.write(f"{error}\n")
        return 2
    try:
        reports = asyncio.run(
            _run(
                arguments.count,
                arguments.seed,
                arguments.scanned_every,
                arguments.misses,
                arguments.shared_store,
            )
        )
    except (StoreMissing, RuntimeError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    for mode, report in reports.items():
        sys.stdout.write(f"\n{mode}\n\n{report.markdown()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
