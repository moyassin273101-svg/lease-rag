"""Load generator for the search measurement (development only, F-93).

    python -m lease_rag.dev.loadgen [--contracts 1000] [--chunks 50] [--seed 7]

Fills a **separate, disposable development database** (migrated and seeded) with synthetic
contracts ``PERF-00001`` … spread evenly over the seeded cities, each with one current document
version and ``--chunks`` passages of made-up Arabic lease wording. No PDF and no ingestion run:
the rows are written directly, the way the development seed writes them (as the owner role, with
forced row level security lifted inside one transaction per batch). It refuses to run outside
``LEASE_ENVIRONMENT=development`` and in a database that holds anything but seeded and generated
contracts. It can be repeated; existing rows are kept.

Everything is invented (CLAUDE.md rule 15): the words come from the lists below and from
``synthetic_words``; names are the invented ones of that module.
"""

import argparse
import asyncio
import datetime
import random
import sys
from collections.abc import Sequence
from typing import Any, Final

from lease_rag.dev.data import CITIES, DevContract, dev_id
from lease_rag.dev.seed import (
    _LIFT_FORCE,
    _SET_FORCE,
    _seed_contract_row,
    _seed_document_and_pages,
    _seed_extraction,
)
from lease_rag.dev.synthetic import NotDevelopment, require_development
from lease_rag.dev.synthetic_words import (
    COMPANIES,
    DISTRICTS,
    FAMILY_NAMES,
    GIVEN_NAMES,
    UNIT_KINDS,
)
from lease_rag.infrastructure.pg import MigratorSettings, connect
from lease_rag.search.text import chunk_search_text, index_text

PREFIX: Final = "PERF-"
PAGES: Final = 10
WORDS_PER_CHUNK: Final = 110
_BATCH: Final = 50  # contracts per transaction
# Generic lease wording; the first words are drawn most often, like function words in real text.
_COMMON: Final = (
    "العقد", "المؤجر", "المستأجر", "الإيجار", "على", "في", "من", "الطرف", "الأول", "الثاني",
    "مدة", "قيمة", "السنوية", "الدفع", "العقار", "الوحدة", "يلتزم", "بموجب", "هذا", "البند",
    "تاريخ", "بداية", "نهاية", "التجديد", "الصيانة", "التأمين", "الكهرباء", "المياه", "فواتير",
    "الإخلاء", "الإشعار", "كتابي", "خلال", "يوما", "شهرا", "سنة", "ريال", "دفعة", "دفعات",
    "مقدما", "مستحقة", "التأخير", "غرامة", "الفسخ", "الشروط", "الأحكام", "التزامات", "حقوق",
    "استخدام", "الغرض", "سكني", "تجاري", "التنازل", "الباطن", "موافقة", "خطية", "تسليم",
    "المفاتيح", "حالة", "جيدة", "الأضرار", "الإصلاحات", "الهيكلية", "الدورية", "مسؤولية",
    "النزاع", "المحكمة", "المختصة", "الأنظمة", "المعمول", "بها", "نسخة", "نسختين", "التوقيع",
    "الشهود", "الملحق", "الجدول", "المساحة", "متر", "مربع", "الطابق", "المبنى", "الموقف",
)  # fmt: skip


class NotDisposable(RuntimeError):
    pass


def number_of(index: int) -> str:
    return f"{PREFIX}{index:05d}"


def lessee_of(index: int) -> str:
    """The invented lessee of a generated contract; the measurement asks for it by name."""
    rng = random.Random(f"lessee:{index}")  # noqa: S311 (synthetic data, not security)
    return f"{rng.choice(GIVEN_NAMES)} {rng.choice(FAMILY_NAMES)}"


def chunk_text(rng: random.Random, index: int, chunk: int) -> str:
    """One passage: mostly common wording, some values that are rare across the data set."""
    rare = (
        number_of(index),
        lessee_of(index),
        rng.choice(COMPANIES),
        rng.choice(DISTRICTS),
        f"{rng.choice(UNIT_KINDS)} {rng.randrange(1, 900)}",
        str(rng.randrange(12_000, 480_000)),
        f"{rng.randrange(1, 29)}/{rng.randrange(1, 13)}/{rng.randrange(2019, 2031)}",
        f"بند {chunk + 1}",
    )
    words: list[str] = []
    while len(words) < WORDS_PER_CHUNK:
        if rng.random() < 0.08:
            words.append(rng.choice(rare))
        else:
            # A skewed draw: low positions of the list come up far more often.
            words.append(_COMMON[int(len(_COMMON) * rng.random() ** 2.2)])
    return " ".join(words)


def _contract(index: int) -> DevContract:
    start = datetime.date(2021, 1, 1) + datetime.timedelta(days=(index * 37) % 1800)
    return DevContract(
        number=number_of(index),
        city=CITIES[index % len(CITIES)].code,
        status="active",
        effective_from=start.isoformat(),
        effective_to=(start + datetime.timedelta(days=364)).isoformat(),
        pages=PAGES,
    )


async def _write(connection: Any, index: int, chunks: int, seed: int) -> None:
    contract = _contract(index)
    city_ids = {city.code: dev_id("city", city.code) for city in CITIES}
    contract_id = await _seed_contract_row(connection, contract, city_ids)
    document_id = await _seed_document_and_pages(connection, contract)
    await _seed_extraction(connection, contract, document_id)  # the run, and chunk 0
    rng = random.Random(f"{seed}:{index}")  # noqa: S311 (synthetic data, not security)
    context = index_text(f"{contract.number} {lessee_of(index)}")
    texts = [chunk_text(rng, index, chunk) for chunk in range(1, chunks)]
    await connection.execute(
        "INSERT INTO app.contract_chunks (id, contract_id, city_id, archived, document_id, "
        "extraction_run_id, chunk_index, text, page_from, page_to, char_start, char_end, "
        "search_text) "
        "SELECT t.id, c.id, c.city_id, c.archived, $2, $3, t.chunk_index, t.text, t.page, t.page, "
        "0, char_length(t.text), t.search_text "
        "FROM app.contracts c, "
        "unnest($4::uuid[], $5::int[], $6::text[], $7::int[], $8::text[]) "
        "  AS t(id, chunk_index, text, page, search_text) "
        "WHERE c.id = $1 ON CONFLICT DO NOTHING",
        contract_id,
        document_id,
        dev_id("run", f"{contract.number}:1"),
        [dev_id("chunk", f"{contract.number}:{chunk}") for chunk in range(1, chunks)],
        list(range(1, chunks)),
        texts,
        [1 + chunk * PAGES // chunks for chunk in range(1, chunks)],
        [chunk_search_text(text, context) for text in texts],
    )


async def generate(connection: Any, contracts: int, chunks: int, seed: int) -> int:
    """Write the contracts ``PERF-00001`` to ``PERF-<contracts>``; returns the chunk count of
    the generated contracts afterwards. ``connection`` is the migrator login."""
    foreign = await _owner_value(
        connection,
        "SELECT count(*) FROM app.contracts "
        "WHERE contract_number NOT LIKE 'SYN-%' AND contract_number NOT LIKE 'PERF-%'",
    )
    if foreign:
        raise NotDisposable(
            f"{foreign} contract(s) are neither seeded nor generated: use a separate database"
        )
    for first in range(1, contracts + 1, _BATCH):
        async with connection.transaction():
            await connection.execute("SET LOCAL ROLE lease_db_owner")
            for statement in _LIFT_FORCE:
                await connection.execute(statement)
            for index in range(first, min(first + _BATCH, contracts + 1)):
                await _write(connection, index, chunks, seed)
            for statement in _SET_FORCE:
                await connection.execute(statement)
    async with connection.transaction():
        # Statistics for the planner, as autovacuum would collect them in time.
        await connection.execute("SET LOCAL ROLE lease_db_owner")
        await connection.execute("ANALYZE app.contract_chunks")
        await connection.execute("ANALYZE app.contract_documents")
        await connection.execute("ANALYZE app.contracts")
    return int(
        await _owner_value(
            connection,
            "SELECT count(*) FROM app.contract_chunks ch JOIN app.contracts c "
            "ON c.id = ch.contract_id WHERE c.contract_number LIKE 'PERF-%'",
        )
    )


async def _owner_value(connection: Any, statement: str) -> Any:
    """One value read as the owner role, with forced RLS lifted on the two tables it reads."""
    async with connection.transaction():
        await connection.execute("SET LOCAL ROLE lease_db_owner")
        await connection.execute("ALTER TABLE app.contracts NO FORCE ROW LEVEL SECURITY")
        await connection.execute("ALTER TABLE app.contract_chunks NO FORCE ROW LEVEL SECURITY")
        value = await connection.fetchval(statement)
        await connection.execute("ALTER TABLE app.contracts FORCE ROW LEVEL SECURITY")
        await connection.execute("ALTER TABLE app.contract_chunks FORCE ROW LEVEL SECURITY")
    return value


async def run(contracts: int, chunks: int, seed: int) -> int:
    settings = MigratorSettings()
    connection = await connect(
        settings,
        user=settings.db_migrator_user,
        password=settings.db_migrator_password,
        application_name="lease-loadgen-dev",
    )
    try:
        return await generate(connection, contracts, chunks, seed)
    finally:
        await connection.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lease_rag.dev.loadgen")
    parser.add_argument("--contracts", type=int, default=1000)
    parser.add_argument("--chunks", type=int, default=50)
    parser.add_argument("--seed", type=int, default=7)
    arguments = parser.parse_args(argv)
    if not (1 <= arguments.contracts <= 5000 and 2 <= arguments.chunks <= 200):
        parser.error("--contracts 1..5000, --chunks 2..200")
    try:
        require_development()
        total = asyncio.run(run(arguments.contracts, arguments.chunks, arguments.seed))
    except (NotDevelopment, NotDisposable) as refusal:
        sys.stderr.write(f"refused: {refusal}\n")
        return 2
    sys.stdout.write(f"generated contracts: {arguments.contracts}, their chunks: {total}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
