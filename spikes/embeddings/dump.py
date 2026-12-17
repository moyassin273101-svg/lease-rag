"""P-16 embedding spike, step 1 (throwaway): questions, keyword rankings and current chunks.

Runs in the development container against the P-16 database AFTER
``python -m lease_rag.dev.evaluation --count 12 --seed 7 --scanned-every 3`` loaded the
synthetic set. Writes one JSON file (synthetic data only) for step 2 (``evaluate.py``), which runs
in the throwaway model container. Nothing here touches the sample folder.

    python spikes/embeddings/dump.py OUT.json
"""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

import asyncpg

from lease_rag.dev.evaluation import build_questions, provisional_number, write_contracts
from lease_rag.dev.synthetic import SyntheticContract, build_set

COUNT, SEED, SCANNED_EVERY = 12, 7, 3
LIMIT = 50

# Paraphrase questions (F-96): no contract number and none of the clause's own words. The contract
# is named by its lessee only. (topic, question template, page of the clause)
PARAPHRASES = (
    ("deposit", "هل يسترد {lessee} المبلغ الذي دفعه ضمانا عند المغادرة؟", 2),
    ("repairs", "من يدفع تكاليف إصلاح الأعطال في المكان الذي استأجره {lessee}؟", 2),
    ("instalments", "على كم قسط يسدد {lessee} الأجرة كل سنة؟", 2),
    ("renewal", "كيف يمدد {lessee} اتفاقه مع المالك لسنة أخرى؟", 3),
    ("disputes", "أين ينظر الخلاف إذا اختلف {lessee} مع المالك؟", 3),
    ("leaving", "ماذا يجب على {lessee} عند مغادرة العقار نهائيا؟", 3),
    ("purpose", "هل يحق لـ{lessee} أن يحول المكان إلى نشاط مختلف؟", 3),
)


def _field(contract: SyntheticContract, name: str) -> str:
    return next(f.value for f in contract.fields if f.name == name)


def paraphrase_questions(contracts: list[SyntheticContract]) -> list[dict[str, object]]:
    lessees = [_field(c, "lessee_name") for c in contracts]
    # Only contracts whose lessee names one contract (renewals share the lessee).
    unique = [c for c in contracts if lessees.count(_field(c, "lessee_name")) == 1]
    out: list[dict[str, object]] = []
    for position in range(20):
        contract = unique[position % len(unique)]
        topic, template, page = PARAPHRASES[position % len(PARAPHRASES)]
        out.append(
            {
                "group": "paraphrase",
                "topic": topic,
                "kind": "scanned" if contracts.index(contract) % SCANNED_EVERY == 2 else "text",
                "text": template.format(lessee=_field(contract, "lessee_name")),
                "key": contract.key,
                "page": page,
            }
        )
    return out


_CHUNKS = (
    "SELECT ch.id::text AS id, c.contract_number, ch.page_from, ch.text, "
    "  (SELECT string_agg(f.value_text, ' ' ORDER BY f.field_name, f.page_number, f.char_start) "
    "     FROM app.contract_fields f WHERE f.extraction_run_id = ch.extraction_run_id "
    "      AND f.field_name IN ('contract_number','lessor_name','lessee_name','unit_number')) "
    "  AS context "
    "FROM app.contract_chunks ch JOIN app.contracts c ON c.id = ch.contract_id "
    "JOIN app.contract_documents d ON d.id = ch.document_id "
    "WHERE d.is_current AND d.current_run_id = ch.extraction_run_id AND NOT ch.archived "
    "ORDER BY c.contract_number, ch.chunk_index"
)


async def main(out: Path) -> None:
    from lease_rag.config import Settings
    from lease_rag.dev.data import dev_id
    from lease_rag.infrastructure.db import Database
    from lease_rag.infrastructure.repositories import load_principal, search_chunks
    from lease_rag.search.text import query_terms

    contracts = build_set(COUNT, SEED)
    with tempfile.TemporaryDirectory() as tmp:
        paths = write_contracts(Path(tmp), contracts, SEED, SCANNED_EVERY)
        numbers = {key: provisional_number(path) for key, path in paths.items()}
    questions = [
        {"group": q.family, "topic": q.family, "kind": q.kind, "text": q.text,
         "key": q.contract_key, "page": q.page}
        for q in build_questions(contracts, SCANNED_EVERY)
    ] + paraphrase_questions(contracts)

    database = await Database.connect(Settings())
    admin = dev_id("user", "admin")
    try:
        for question in questions:
            async with database.user_transaction(admin) as tx:
                principal = await load_principal(tx)
                assert principal is not None
                hits = await search_chunks(
                    tx, principal, query_terms(str(question["text"])), LIMIT
                )
            question["keyword"] = [[hit.contract_number, hit.page] for hit in hits]
            question["number"] = numbers[str(question["key"])]
    finally:
        await database.close()

    owner = await asyncpg.connect(
        host=os.environ["LEASE_DB_HOST"], port=int(os.environ["LEASE_DB_PORT"]),
        user="postgres", password=os.environ["LEASE_DB_SUPERUSER_PASSWORD"],
        database=os.environ["LEASE_DB_NAME"], ssl=False,
    )
    try:
        chunks = [dict(row) for row in await owner.fetch(_CHUNKS)]
    finally:
        await owner.close()
    out.write_text(
        json.dumps({"questions": questions, "chunks": chunks}, ensure_ascii=False),
        encoding="utf-8",
    )
    sys.stdout.write(f"questions={len(questions)} chunks={len(chunks)}\n")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
