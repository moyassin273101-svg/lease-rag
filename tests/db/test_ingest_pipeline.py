"""Phase 4 ingestion on the real database, with the synthetic fixtures only.

- T38: ``lease_fetch`` can execute ``ingest.enqueue_document`` and nothing else; no other login
  can execute it.
- T30 (duplicate), T33 (new version), argument checks of ``enqueue_document``.
- End to end: register -> Stage A (the real steps, each in its own process) -> Stage B loader as
  ``lease_ingest``; lineage of pages, fields and chunks; T32 (OCR values are unverified);
  M5 (the city is a suggestion, never applied); the renewal is a field, never a link.
- T22: a page-count or content mismatch ends as ``integrity_mismatch`` and loads nothing.
- T31 (part): while a job runs, the loader's login reaches that job's contract only.

The Stage A steps run here as local processes; their container isolation (no network, read-only,
no credentials) is checked in ``tests/unit/test_compose_sandbox.py`` and by the CI smoke run.
"""

import asyncio
import hashlib
import json
import os
import shutil
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final
from uuid import UUID

import asyncpg
import pytest
from dbsupport import (
    ENV,
    ORIGIN,
    Owner,
    Sql,
    city_id,
    contract_id,
    document_id,
    login,
    queue_job,
    user_id,
)

from lease_rag.dev.data import UNASSIGNED_CITY_ID
from lease_rag.dev.seed import seed
from lease_rag.domain.permissions import SERVICE_FOLDER_SYNC
from lease_rag.infrastructure.backfill_embeddings import backfill as embedding_backfill
from lease_rag.infrastructure.backfill_search_text import backfill
from lease_rag.infrastructure.pg import FetchSettings, IngestSettings
from lease_rag.ingestion import loader as loader_module
from lease_rag.ingestion import register, sandbox, steps
from lease_rag.ingestion.loader import Loader
from lease_rag.ingestion.register import Submission
from lease_rag.ingestion.stage_a import A1Result, read_result, result_path, write_atomic
from lease_rag.ingestion.view_image import VIEW_TOO_LARGE
from lease_rag.ports.llm import EmbeddingProvider
from lease_rag.providers.embedding import EMBEDDING_DIMENSION
from lease_rag.providers.fake import FakeProvider
from lease_rag.providers.local_embedder import EmbedderUnavailable

FIXTURES: Final = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic"
TEXT_1: Final = FIXTURES / "syn-001-text.pdf"
TEXT_2: Final = FIXTURES / "syn-002-text.pdf"
SCANNED: Final = FIXTURES / "syn-003-scanned.pdf"
RENEWAL: Final = FIXTURES / "syn-004-text.pdf"

ENQUEUE: Final = "SELECT ingest.enqueue_document($1, $2, $3, $4, $5, $6)"
ENQUEUE_VERSION: Final = "SELECT ingest.enqueue_version($1, $2, $3, $4, $5, $6, $7)"
WHEN: Final = datetime(2026, 1, 1, tzinfo=UTC)
ALL: Final = (
    "app.contracts",
    "app.contract_documents",
    "app.ingestion_jobs",
    "app.extraction_runs",
    "app.contract_pages",
    "app.contract_fields",
    "app.contract_chunks",
    "app.city_suggestions",
)


def sha(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def truth(path: Path) -> dict[str, Any]:
    return dict(json.loads(path.with_suffix(".json").read_text(encoding="utf-8")))


def enqueue(sql: Sql, item: str, digest: bytes, *, etag: str = "etag-1") -> str:
    with sql.transaction(commit=True):
        return str(
            sql.fetchval(
                ENQUEUE, item, etag, "/dev/synthetic/x.pdf", WHEN, "uploader@dev.invalid", digest
            )
        )


def enqueue_version(sql: Sql, item: str, previous_etag: str, digest: bytes, *, etag: str) -> str:
    with sql.transaction(commit=True):
        return str(
            sql.fetchval(
                ENQUEUE_VERSION,
                item,
                previous_etag,
                etag,
                "/dev/synthetic/x.pdf",
                WHEN,
                "uploader@dev.invalid",
                digest,
            )
        )


def documents(owner: Owner) -> list[dict[str, Any]]:
    rows = owner.run(
        ("app.contract_documents", "app.contracts", "app.ingestion_jobs"),
        "SELECT d.id, d.contract_id, d.version, d.source_item_id, d.content_sha256, "
        "d.page_count, d.is_current, d.current_run_id, d.attention, "
        "c.contract_number, c.city_id, c.archived, j.status, j.kind, "
        "j.last_error_class, j.submitted_by "
        "FROM app.contract_documents d JOIN app.contracts c ON c.id = d.contract_id "
        "LEFT JOIN app.ingestion_jobs j ON j.document_id = d.id AND j.kind = 'sync' "
        "WHERE d.source_item_id LIKE 'dev:%' OR d.source_item_id LIKE 'test:%' "
        "ORDER BY d.source_item_id, d.version",
    )
    return [dict(row) for row in rows]


# --- T38: the fetcher login ------------------------------------------------------------------

_FETCH_DENIED: Final = (
    "SELECT count(*) FROM app.contracts",
    "SELECT count(*) FROM app.contract_documents",
    "SELECT count(*) FROM app.ingestion_jobs",
    "SELECT count(*) FROM app.contract_chunks",
    "SELECT count(*) FROM app.users",
    "SELECT count(*) FROM app.cities",
    "SELECT count(*) FROM app.audit_log",
    "INSERT INTO app.contracts (contract_number) VALUES ('X-1')",
    "SELECT ingest.claim_job('w', 300)",
    "SELECT ingest._fetch_audit('ok', NULL, NULL)",
    "SELECT ingest._enqueue('i', 'e', '/p', now(), 'u@dev.invalid', '\\x01'::bytea, false, NULL)",
    "SELECT maint.purge_expired()",
    "SELECT authz.has_permission('contract:read')",
)


@pytest.mark.parametrize("statement", _FETCH_DENIED)
def test_t38_the_fetcher_can_do_nothing_but_enqueue(fetch_sql: Sql, statement: str) -> None:
    for user in (None, SERVICE_FOLDER_SYNC):
        error = fetch_sql.error(user, statement)
        assert isinstance(
            error, asyncpg.InsufficientPrivilegeError | asyncpg.UndefinedFunctionError
        ), statement


def test_t38_the_fetcher_cannot_create_objects(fetch_sql: Sql) -> None:
    for statement in ("CREATE TABLE app.x (a int)", "CREATE TABLE ingest.x (a int)"):
        assert isinstance(fetch_sql.error(None, statement), asyncpg.InsufficientPrivilegeError)


def test_t38_only_the_fetcher_executes_enqueue(
    app_sql: Sql, ingest_sql: Sql, maint_sql: Sql, bootstrap_sql: Sql, owner: Owner
) -> None:
    for sql in (app_sql, ingest_sql, maint_sql, bootstrap_sql):
        error = sql.error(
            SERVICE_FOLDER_SYNC, ENQUEUE, "test:a", "e", "/p", WHEN, "u@dev.invalid", b"\x01" * 32
        )
        assert isinstance(error, asyncpg.InsufficientPrivilegeError)
        error = sql.error(
            SERVICE_FOLDER_SYNC,
            ENQUEUE_VERSION,
            "test:a",
            "e0",
            "e",
            "/p",
            WHEN,
            "u@dev.invalid",
            b"\x01" * 32,
        )
        assert isinstance(error, asyncpg.InsufficientPrivilegeError)
    assert documents(owner) == []


# --- enqueue_document ------------------------------------------------------------------------


def test_new_contract_starts_unassigned_with_a_provisional_number(
    fetch_sql: Sql, owner: Owner
) -> None:
    digest = sha(TEXT_1)
    marker = owner.audit_marker()
    assert enqueue(fetch_sql, "test:one", digest) == "new_contract"
    (row,) = documents(owner)
    assert row["contract_number"] == "DOC-" + digest.hex()[:16].upper()
    assert (row["city_id"], row["archived"], row["version"]) == (UNASSIGNED_CITY_ID, False, 1)
    assert (row["status"], row["kind"], row["submitted_by"]) == (
        "queued",
        "sync",
        SERVICE_FOLDER_SYNC,
    )
    (audit,) = owner.audit_since(marker)
    assert (audit["action"], audit["outcome"], audit["actor_user_id"]) == (
        "sync.document",
        "ok",
        None,
    )
    assert audit["target_id"] == str(row["id"])
    assert audit["detail"]["code"] == "new_contract"
    # No provenance, no path, no name: "showroom" says only whether a name was stored (0034).
    assert set(audit["detail"]) == {"code", "version", "job", "showroom"}
    assert audit["detail"]["showroom"] == "none"


def test_t30_the_same_content_is_a_duplicate(fetch_sql: Sql, owner: Owner) -> None:
    digest = sha(TEXT_1)
    assert enqueue(fetch_sql, "test:one", digest) == "new_contract"
    marker = owner.audit_marker()
    assert enqueue(fetch_sql, "test:one", digest) == "duplicate"
    assert enqueue(fetch_sql, "test:other-item", digest, etag="etag-2") == "duplicate"
    assert len(documents(owner)) == 1
    assert [row["detail"]["code"] for row in owner.audit_since(marker)] == ["duplicate"] * 2


def test_t33_changed_content_of_the_same_item_is_a_new_version(
    fetch_sql: Sql, owner: Owner
) -> None:
    assert enqueue(fetch_sql, "test:one", sha(TEXT_1)) == "new_contract"
    assert enqueue_version(fetch_sql, "test:one", "etag-1", sha(TEXT_2), etag="etag-2") == (
        "new_version"
    )
    first, second = documents(owner)
    assert (first["version"], second["version"]) == (1, 2)
    assert first["contract_id"] == second["contract_id"]
    assert first["contract_number"] == second["contract_number"]  # the number does not move
    assert second["status"] == "queued"  # the new version gets its own job
    assert bytes(first["content_sha256"]) == sha(TEXT_1)  # the old version is kept


# --- F-90: a version only for an item whose state the caller can name -------------------------


def _rejected_as_conflict(owner: Owner, marker: int, before: list[dict[str, Any]]) -> None:
    assert documents(owner) == before  # nothing stored, no job
    (audit,) = owner.audit_since(marker)
    assert (audit["outcome"], audit["target_id"], audit["detail"]) == (
        "rejected",
        None,
        {"code": "item_conflict"},
    )


def test_f90_a_new_file_under_an_existing_item_id_is_refused(fetch_sql: Sql, owner: Owner) -> None:
    """Before: it became version 2 of that item's contract and took its city."""
    assert enqueue(fetch_sql, "test:one", sha(TEXT_1)) == "new_contract"
    before = documents(owner)
    marker = owner.audit_marker()
    assert enqueue(fetch_sql, "test:one", sha(TEXT_2), etag="etag-2") == "rejected:item_conflict"
    _rejected_as_conflict(owner, marker, before)


@pytest.mark.parametrize(
    ("item", "previous"),
    [
        ("test:one", "etag-0"),  # not the item's eTag
        ("test:one", "etag-other"),  # the eTag of ANOTHER item
        ("test:missing", "etag-1"),  # no such item
        ("test:other", "etag-1"),  # another item, named with the first item's eTag
    ],
)
def test_f90_a_version_needs_the_etag_of_the_items_latest_version(
    fetch_sql: Sql, owner: Owner, item: str, previous: str
) -> None:
    assert enqueue(fetch_sql, "test:one", sha(TEXT_1), etag="etag-1") == "new_contract"
    assert enqueue(fetch_sql, "test:other", sha(RENEWAL), etag="etag-other") == "new_contract"
    before = documents(owner)
    marker = owner.audit_marker()
    code = enqueue_version(fetch_sql, item, previous, sha(TEXT_2), etag="etag-2")
    assert code == "rejected:item_conflict"  # one answer: it does not tell which items exist
    _rejected_as_conflict(owner, marker, before)


def test_f90_the_etag_of_an_older_version_is_not_enough(fetch_sql: Sql, owner: Owner) -> None:
    assert enqueue(fetch_sql, "test:one", sha(TEXT_1), etag="etag-1") == "new_contract"
    assert enqueue_version(fetch_sql, "test:one", "etag-1", sha(TEXT_2), etag="etag-2") == (
        "new_version"
    )
    before = documents(owner)
    marker = owner.audit_marker()
    code = enqueue_version(fetch_sql, "test:one", "etag-1", sha(RENEWAL), etag="etag-3")
    assert code == "rejected:item_conflict"
    _rejected_as_conflict(owner, marker, before)
    assert enqueue_version(fetch_sql, "test:one", "etag-2", sha(RENEWAL), etag="etag-3") == (
        "new_version"
    )
    assert [row["version"] for row in documents(owner)] == [1, 2, 3]


def test_f90_a_version_call_without_an_etag_is_an_invalid_argument(
    fetch_sql: Sql, owner: Owner
) -> None:
    assert enqueue(fetch_sql, "test:one", sha(TEXT_1)) == "new_contract"
    for previous in (None, "", "e" * 257):
        with fetch_sql.transaction(commit=True):
            code = fetch_sql.fetchval(
                ENQUEUE_VERSION,
                "test:one",
                previous,
                "etag-2",
                "/p",
                WHEN,
                "u@dev.invalid",
                sha(TEXT_2),
            )
        assert code == "rejected:invalid_argument"
    assert len(documents(owner)) == 1


_BAD_ARGUMENTS: Final = (
    (None, "e", "/p", WHEN, "u@dev.invalid", b"\x01" * 32),
    ("", "e", "/p", WHEN, "u@dev.invalid", b"\x01" * 32),
    ("i" * 257, "e", "/p", WHEN, "u@dev.invalid", b"\x01" * 32),
    ("test:i", None, "/p", WHEN, "u@dev.invalid", b"\x01" * 32),
    ("test:i", "e", "", WHEN, "u@dev.invalid", b"\x01" * 32),
    ("test:i", "e", "/p", None, "u@dev.invalid", b"\x01" * 32),
    ("test:i", "e", "/p", WHEN, "", b"\x01" * 32),
    ("test:i", "e", "/p", WHEN, "u@dev.invalid", b"\x01" * 31),
    ("test:i", "e", "/p", WHEN, "u@dev.invalid", None),
)


@pytest.mark.parametrize("arguments", _BAD_ARGUMENTS)
def test_enqueue_rejects_bad_arguments(
    fetch_sql: Sql, owner: Owner, arguments: tuple[object, ...]
) -> None:
    marker = owner.audit_marker()
    with fetch_sql.transaction(commit=True):
        assert fetch_sql.fetchval(ENQUEUE, *arguments) == "rejected:invalid_argument"
    assert documents(owner) == []
    (audit,) = owner.audit_since(marker)
    assert (audit["outcome"], audit["detail"]) == ("rejected", {"code": "invalid_argument"})


def test_the_fetcher_context_changes_nothing(fetch_sql: Sql, owner: Owner) -> None:
    """A user context set by the fetcher gives it no city, number, or actor."""
    with fetch_sql.transaction(SERVICE_FOLDER_SYNC, commit=True):
        code = fetch_sql.fetchval(
            ENQUEUE, "test:ctx", "e", "/p", WHEN, "u@dev.invalid", sha(TEXT_2)
        )
    assert code == "new_contract"
    (row,) = documents(owner)
    assert row["city_id"] == UNASSIGNED_CITY_ID


# --- the loader ------------------------------------------------------------------------------


class Pipeline:
    """Store, scratch, register and loader of one test, on temporary directories."""

    def __init__(self, tmp_path: Path, loop: asyncio.AbstractEventLoop, ingest: Sql) -> None:
        self.store = tmp_path / "store"
        self.scratch = tmp_path / "scratch"
        self.store.mkdir()
        self.scratch.mkdir()
        self._loop = loop
        self._ingest = ingest
        # The dimension of the database column; tests may swap in a failing embedder.
        self.embedder: EmbeddingProvider = FakeProvider(EMBEDDING_DIMENSION)
        target = {
            "db_host": ENV["LEASE_DB_HOST"],
            "db_port": int(ENV.get("LEASE_DB_PORT", "5432")),
            "db_name": ENV.get("LEASE_DB_NAME", "lease_rag"),
            "db_sslmode": "disable",
        }
        self.fetch_settings = FetchSettings(
            **target, db_fetch_password=ENV["LEASE_DB_FETCH_PASSWORD"], store_dir=self.store
        )
        self.ingest_settings = IngestSettings(
            **target,
            db_ingest_password=ENV["LEASE_DB_INGEST_PASSWORD"],
            store_dir=self.store,
            scratch_dir=self.scratch,
            ingest_worker="test-loader",
            ingest_poll_seconds=0.05,
        )
        self.after_stage_a: Callable[[Path], None] | None = None
        self.during_job: Callable[[], None] | None = None

    def register(self, *paths: Path) -> list[str]:
        """Each file as a new source item. The item ID is stated here (``dev:<stem>``)."""
        return self.submit(*(Submission(f"dev:{path.stem}", path) for path in paths))

    def register_version(self, path: Path, *, item: str, replaces: Path) -> str:
        """``path`` as the next version of ``item``, whose latest version is ``replaces``."""
        previous = register.etag_of(sha(replaces))
        (code,) = self.submit(Submission(item, path, previous))
        return code

    def submit(self, *submissions: Submission) -> list[str]:
        return self._loop.run_until_complete(register.register(self.fetch_settings, submissions))

    def _stage_a(self) -> None:
        """What the three sandbox containers do, here as local processes."""
        for step in ("a0", "a1", "a2"):
            sandbox.poll_once(self.scratch, step)
        if self.during_job is not None:
            self.during_job()
        if self.after_stage_a is not None:
            for job_dir in self.scratch.iterdir():
                self.after_stage_a(job_dir)

    def run(self) -> list[str]:
        async def no_sleep(_: float) -> None:
            return None

        loader = Loader(
            self._ingest._connection,
            self.ingest_settings,
            embedder=self.embedder,
            between_polls=self._stage_a,
            sleep=no_sleep,
        )
        outcomes: list[str] = []
        while (outcome := self._loop.run_until_complete(loader.run_once())) is not None:
            outcomes.append(outcome)
            assert len(outcomes) < 20
        return outcomes


@pytest.fixture
def pipeline(
    tmp_path: Path, loop: asyncio.AbstractEventLoop, ingest_sql: Sql, owner: Owner
) -> Iterator[Pipeline]:
    yield Pipeline(tmp_path, loop, ingest_sql)


def counts(owner: Owner, contract: UUID) -> dict[str, int]:
    row = owner.run(
        ALL,
        "SELECT (SELECT count(*) FROM app.contract_pages WHERE contract_id = $1) AS pages, "
        "(SELECT count(*) FROM app.contract_fields WHERE contract_id = $1) AS fields, "
        "(SELECT count(*) FROM app.contract_chunks WHERE contract_id = $1) AS chunks, "
        "(SELECT count(*) FROM app.extraction_runs WHERE contract_id = $1) AS runs, "
        "(SELECT count(*) FROM app.city_suggestions WHERE contract_id = $1) AS suggestions",
        contract,
    )[0]
    return {name: int(value) for name, value in dict(row).items()}


def test_end_to_end_text_contracts_with_lineage(pipeline: Pipeline, owner: Owner) -> None:
    assert pipeline.register(TEXT_1, TEXT_2, RENEWAL) == ["new_contract"] * 3
    assert pipeline.register(TEXT_1) == ["duplicate"]
    assert pipeline.run() == ["succeeded"] * 3
    assert list(pipeline.scratch.iterdir()) == []  # every job directory is deleted
    by_item = {row["source_item_id"]: row for row in documents(owner)}
    for path in (TEXT_1, TEXT_2, RENEWAL):
        expected = truth(path)
        row = by_item[f"dev:{path.stem}"]
        contract, document = row["contract_id"], row["id"]
        assert (row["status"], row["page_count"]) == ("succeeded", expected["page_count"])
        # M5: the city stays UNASSIGNED; the number read from the text is a field only.
        assert row["city_id"] == UNASSIGNED_CITY_ID
        assert row["contract_number"].startswith("DOC-")

        pages = owner.run(
            ("app.contract_pages",),
            "SELECT page_number, text_source, ocr_confidence, document_id, city_id "
            "FROM app.contract_pages WHERE contract_id = $1 ORDER BY page_number",
            contract,
        )
        assert [(p["page_number"], p["text_source"], p["ocr_confidence"]) for p in pages] == [
            (n, "text_layer_repaired", None) for n in range(1, expected["page_count"] + 1)
        ]
        assert {p["document_id"] for p in pages} == {document}

        (run,) = owner.run(
            ("app.extraction_runs",),
            "SELECT id, status, stage, document_id FROM app.extraction_runs WHERE contract_id = $1",
            contract,
        )
        assert (run["status"], run["stage"], run["document_id"]) == (
            "succeeded",
            "stage_b",
            document,
        )

        fields = owner.run(
            ("app.contract_fields",),
            "SELECT field_name, value_text, page_number, char_start, char_end, confidence, "
            "source, verified, document_id, extraction_run_id, city_id "
            "FROM app.contract_fields WHERE contract_id = $1",
            contract,
        )
        found = {f["field_name"]: f for f in fields}
        for item in expected["fields"]:
            field = found[item["name"]]
            assert (field["value_text"], field["page_number"]) == (item["value"], item["page"])
        for field in fields:
            assert (field["document_id"], field["extraction_run_id"]) == (document, run["id"])
            assert field["source"] == "text_layer_repaired"
            assert field["verified"] is False  # nothing is verified by a machine
            assert 0 <= field["char_start"] < field["char_end"]
            assert field["city_id"] == UNASSIGNED_CITY_ID

        chunks = owner.run(
            ("app.contract_chunks",),
            "SELECT chunk_index, text, page_from, page_to, char_start, char_end, document_id, "
            "extraction_run_id, city_id, archived FROM app.contract_chunks "
            "WHERE contract_id = $1 ORDER BY chunk_index",
            contract,
        )
        assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))
        assert len(chunks) >= 4
        for chunk in chunks:
            assert (chunk["document_id"], chunk["extraction_run_id"]) == (document, run["id"])
            assert 1 <= chunk["page_from"] <= chunk["page_to"] <= expected["page_count"]
            assert chunk["char_end"] - chunk["char_start"] == len(chunk["text"])
            assert (chunk["city_id"], chunk["archived"]) == (UNASSIGNED_CITY_ID, False)
        assert any(expected["contract_number"] in c["text"] for c in chunks)

        (suggestion,) = owner.run(
            ("app.city_suggestions",),
            "SELECT suggested_city_id, method, source, confidence, city_id "
            "FROM app.city_suggestions WHERE contract_id = $1",
            contract,
        )
        assert suggestion["suggested_city_id"] == city_id(expected["city_code"])
        assert (suggestion["method"], suggestion["source"]) == (
            "label_anchored",
            "text_layer_repaired",
        )
        assert suggestion["city_id"] == UNASSIGNED_CITY_ID

    # The renewal is read as a field; no contract is linked by the machine (ADR-0006).
    renewal = truth(RENEWAL)
    rows = owner.run(
        ("app.contract_fields", "app.contracts"),
        "SELECT f.value_text, c.renews_contract_id FROM app.contract_fields f "
        "JOIN app.contracts c ON c.id = f.contract_id "
        "WHERE f.field_name = 'previous_contract_number' AND f.contract_id = $1",
        by_item[f"dev:{RENEWAL.stem}"]["contract_id"],
    )
    assert [(r["value_text"], r["renews_contract_id"]) for r in rows] == [
        (renewal["previous_contract_number"], None)
    ]


def test_f104_an_inactive_city_is_not_suggested(pipeline: Pipeline, owner: Owner) -> None:
    """Neither by its name nor by one of its spellings; the load itself is as before."""
    city = city_id(truth(TEXT_1)["city_code"])
    owner.run(("app.cities",), "UPDATE app.cities SET is_active = false WHERE id = $1", city)
    owner.run(
        ("app.city_variants", "app.cities"),
        "INSERT INTO app.city_variants (city_id, variant, normalized) "
        "SELECT id, name_ar, 'f104-test' FROM app.cities WHERE id = $1",
        city,
    )
    assert pipeline.register(TEXT_1) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    found = counts(owner, documents(owner)[0]["contract_id"])
    assert found["suggestions"] == 0
    assert found["chunks"] > 0


def test_t32_ocr_values_are_unverified_and_carry_confidence(
    pipeline: Pipeline, owner: Owner
) -> None:
    if not steps.ocr_available():
        if ENV.get("LEASE_REQUIRE_OCR_TESTS") == "1":
            pytest.fail("LEASE_REQUIRE_OCR_TESTS=1 but Tesseract with ara+eng is missing")
        pytest.skip("Tesseract with ara and eng is not installed")
    assert pipeline.register(SCANNED) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    (row,) = documents(owner)
    contract = row["contract_id"]
    pages = owner.run(
        ("app.contract_pages",),
        "SELECT text_source, ocr_confidence FROM app.contract_pages WHERE contract_id = $1",
        contract,
    )
    assert len(pages) == 3
    assert all(p["text_source"] == "ocr" and 0.3 < p["ocr_confidence"] <= 1 for p in pages)
    fields = owner.run(
        ("app.contract_fields",),
        "SELECT field_name, source, verified, confidence FROM app.contract_fields "
        "WHERE contract_id = $1",
        contract,
    )
    assert len(fields) >= 3
    for field in fields:
        assert (field["source"], field["verified"]) == ("ocr", False)
        assert field["confidence"] < 1
    suggestions = owner.run(
        ("app.city_suggestions",),
        "SELECT source, confidence FROM app.city_suggestions WHERE contract_id = $1",
        contract,
    )
    assert all(s["source"] == "ocr" and s["confidence"] <= 0.6 for s in suggestions)
    assert counts(owner, contract)["chunks"] >= 3


def test_t22_page_count_mismatch_loads_nothing(pipeline: Pipeline, owner: Owner) -> None:
    def tamper(job_dir: Path) -> None:
        a1 = read_result(job_dir, "a1")
        if isinstance(a1, A1Result) and a1.page_count == 3:
            write_atomic(result_path(job_dir, "a1"), a1.model_copy(update={"page_count": 2}))

    pipeline.after_stage_a = tamper
    assert pipeline.register(TEXT_1) == ["new_contract"]
    assert pipeline.run() == ["integrity_mismatch:integrity_mismatch"]
    (row,) = documents(owner)
    assert (row["status"], row["last_error_class"]) == ("integrity_mismatch", "integrity_mismatch")
    assert row["page_count"] is None
    assert counts(owner, row["contract_id"]) == {
        "pages": 0,
        "fields": 0,
        "chunks": 0,
        "runs": 0,
        "suggestions": 0,
    }
    assert list(pipeline.scratch.iterdir()) == []


def test_t22_a_dropped_page_is_a_mismatch(pipeline: Pipeline, owner: Owner) -> None:
    def tamper(job_dir: Path) -> None:
        a1 = read_result(job_dir, "a1")
        if isinstance(a1, A1Result) and len(a1.pages) == 3:
            write_atomic(result_path(job_dir, "a1"), a1.model_copy(update={"pages": a1.pages[:2]}))

    pipeline.after_stage_a = tamper
    pipeline.register(TEXT_1)
    assert pipeline.run() == ["integrity_mismatch:integrity_mismatch"]
    (row,) = documents(owner)
    assert counts(owner, row["contract_id"])["pages"] == 0


def test_t22_stored_content_that_is_not_the_registered_content(
    pipeline: Pipeline, owner: Owner
) -> None:
    pipeline.register(TEXT_1)
    shutil.copyfile(TEXT_2, pipeline.store / f"{sha(TEXT_1).hex()}.pdf")  # swapped after the hash
    assert pipeline.run() == ["integrity_mismatch:integrity_mismatch"]
    (row,) = documents(owner)
    assert counts(owner, row["contract_id"])["chunks"] == 0


def test_invalid_stage_a_output_fails_the_job(pipeline: Pipeline, owner: Owner) -> None:
    def tamper(job_dir: Path) -> None:
        result_path(job_dir, "a1").write_text('{"ok": true, "sql": "DROP"}', encoding="utf-8")

    pipeline.after_stage_a = tamper
    pipeline.register(TEXT_1)
    assert pipeline.run() == ["failed:invalid_stage_a_output"]
    (row,) = documents(owner)
    assert counts(owner, row["contract_id"])["pages"] == 0


def test_a_missing_stored_file_fails_the_job(
    pipeline: Pipeline, fetch_sql: Sql, owner: Owner
) -> None:
    assert enqueue(fetch_sql, "test:nofile", sha(TEXT_1)) == "new_contract"
    assert pipeline.run() == ["failed:stored_file_missing"]
    assert documents(owner)[0]["status"] == "failed"


def test_a_file_refused_by_a0_fails_the_job(
    pipeline: Pipeline, tmp_path: Path, owner: Owner
) -> None:
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.7 synthetic file that is not a PDF")
    assert pipeline.register(bad) == ["new_contract"]
    assert pipeline.run() == ["failed:a0_unreadable"]
    (row,) = documents(owner)
    assert counts(owner, row["contract_id"])["pages"] == 0
    assert (row["is_current"], row["attention"]) == (False, "a0_unreadable")


def test_a_page_picture_over_the_cap_at_every_resolution_fails_the_job_for_good(
    pipeline: Pipeline, owner: Owner
) -> None:
    """What A1 reports when a page has no picture under the size cap even at the lowest
    resolution: not tried again (the same file gives the same result), nothing loaded, and
    the version is marked with a reason of its own for the administrator."""

    def too_large(job_dir: Path) -> None:
        a1 = read_result(job_dir, "a1")
        if isinstance(a1, A1Result) and a1.ok:
            write_atomic(
                result_path(job_dir, "a1"),
                A1Result(ok=False, reason=VIEW_TOO_LARGE, page_count=a1.page_count),
            )

    pipeline.after_stage_a = too_large
    assert pipeline.register(TEXT_1) == ["new_contract"]
    assert pipeline.run() == ["failed:a1_page_image_too_large"]
    (row,) = documents(owner)
    assert (row["status"], row["attention"]) == ("failed", "a1_page_image_too_large")
    assert counts(owner, row["contract_id"])["pages"] == 0
    assert list(pipeline.scratch.iterdir()) == []


def test_a_stage_a_timeout_is_retried_until_the_job_is_dead(
    pipeline: Pipeline, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticks = iter(range(0, 10**9, 10_000))
    # The loader's clock only: asyncio and asyncpg keep the real one.
    fake_clock = SimpleNamespace(monotonic=lambda: float(next(ticks)))
    monkeypatch.setattr(loader_module, "time", fake_clock)
    monkeypatch.setattr(sandbox, "poll_once", lambda scratch, step: 0)  # no sandbox answers
    pipeline.register(TEXT_1)
    owner.run(  # no waiting between attempts in the test
        ("app.ingestion_jobs",),
        "UPDATE app.ingestion_jobs SET max_attempts = 1 WHERE kind = 'sync' AND status = 'queued' "
        "RETURNING id",
    )
    (outcome,) = pipeline.run()
    assert outcome.endswith(":stage_a_timeout")
    (row,) = documents(owner)
    assert row["status"] in ("dead", "failed")
    assert (row["is_current"], row["attention"]) == (False, "stage_a_timeout")
    assert list(pipeline.scratch.iterdir()) == []


def test_each_attempt_gets_its_own_scratch_directory(pipeline: Pipeline, owner: Owner) -> None:
    """A step left over from an earlier attempt of the same job cannot publish into this
    attempt's directory, and this attempt removes only its own directory."""
    assert pipeline.register(TEXT_1) == ["new_contract"]
    (job,) = owner.run(
        ("app.ingestion_jobs",), "SELECT id FROM app.ingestion_jobs WHERE status = 'queued'"
    )
    earlier = pipeline.scratch / f"{job['id']}.{'0' * 16}"
    earlier.mkdir()
    # What a late step of the earlier attempt publishes: a refusal.
    write_atomic(result_path(earlier, "a0"), steps.A0Result(ok=False, reason="crashed"))
    seen: set[str] = set()
    pipeline.during_job = lambda: seen.update(p.name for p in pipeline.scratch.iterdir())
    assert pipeline.run() == ["succeeded"]  # the late result was not this attempt's
    (mine,) = seen - {earlier.name}
    assert mine.startswith(f"{job['id']}.") and len(mine) == len(earlier.name)
    assert list(pipeline.scratch.iterdir()) == [earlier]


def test_an_abandoned_scratch_directory_is_removed_and_a_young_one_is_kept(
    pipeline: Pipeline,
) -> None:
    """ADR-0004: a loader stopped hard leaves its directory; the next loader removes it once no
    attempt can still own it (Stage A time limit plus one lease), also with an empty queue."""
    limit = (
        pipeline.ingest_settings.ingest_stage_a_timeout_seconds
        + pipeline.ingest_settings.ingest_lease_seconds
    )
    old, young = pipeline.scratch / "old-attempt", pipeline.scratch / "young-attempt"
    for directory, age in ((old, limit + 60), (young, limit - 60)):
        directory.mkdir()
        (directory / "input.pdf").write_bytes(b"synthetic")
        moment = time.time() - age
        os.utime(directory, (moment, moment))
    assert pipeline.run() == []  # nothing queued
    assert list(pipeline.scratch.iterdir()) == [young]


def test_the_sweep_never_follows_a_link_and_survives_planted_entries(
    pipeline: Pipeline, tmp_path: Path
) -> None:
    """The sandboxes can create entries in the scratch root: an old link to a directory is
    not followed and not a reason to stop claiming."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_bytes(b"synthetic")
    long_ago = time.time() - 10**6
    os.utime(outside, (long_ago, long_ago))
    (pipeline.scratch / "link").symlink_to(outside, target_is_directory=True)
    (pipeline.scratch / "dangling").symlink_to(tmp_path / "missing" / "child")
    assert pipeline.register(TEXT_1) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    assert (outside / "keep").exists()
    assert sorted(p.name for p in pipeline.scratch.iterdir()) == ["dangling", "link"]


def test_a_file_over_the_size_limit_is_neither_stored_nor_registered(
    pipeline: Pipeline, owner: Owner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(register, "MAX_FILE_BYTES", TEXT_1.stat().st_size - 1)
    before = len(documents(owner))
    assert pipeline.register(TEXT_1) == ["rejected:too_large"]
    assert list(pipeline.store.iterdir()) == []
    assert len(documents(owner)) == before
    monkeypatch.setattr(register, "MAX_FILE_BYTES", TEXT_1.stat().st_size)
    assert pipeline.register(TEXT_1) == ["new_contract"]  # exactly at the limit


def test_the_loader_refuses_a_stored_file_over_the_limit_before_copying_it(
    pipeline: Pipeline, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert pipeline.register(TEXT_1) == ["new_contract"]
    monkeypatch.setattr(loader_module, "MAX_FILE_BYTES", 100)
    copied: list[str] = []
    pipeline.during_job = lambda: copied.append("stage a ran")
    (outcome,) = pipeline.run()
    assert outcome.endswith(":input_too_large")
    (row,) = documents(owner)
    assert (row["status"], row["last_error_class"]) == ("failed", "input_too_large")
    assert copied == []  # Stage A never saw it
    assert list(pipeline.scratch.iterdir()) == []


def test_the_loader_process_takes_a_label_of_its_own() -> None:
    """The job functions compare the worker label: two processes started with the same
    configuration must not be able to renew, fail or finish each other's claim."""
    first, second = loader_module.unique_worker("loader-1"), loader_module.unique_worker("loader-1")
    assert first != second
    assert first.startswith("loader-1:")
    longest = loader_module.unique_worker("w" * 64)
    assert len(longest) == 64
    for label in (first, longest):
        IngestSettings(ingest_worker=label)  # still a valid label


def test_another_label_cannot_touch_a_live_claim(ingest_sql: Sql, owner: Owner) -> None:
    job = queue_job(owner, "SYN-0001")
    first, second = loader_module.unique_worker("loader-1"), loader_module.unique_worker("loader-1")
    assert ingest_sql.call(SERVICE_FOLDER_SYNC, "SELECT ingest.claim_job($1, 300)", first) == job
    assert not ingest_sql.call(
        SERVICE_FOLDER_SYNC, "SELECT ingest.heartbeat_job($1, $2, 300)", job, second
    )
    assert not ingest_sql.call(SERVICE_FOLDER_SYNC, "SELECT ingest.finish_job($1, $2)", job, second)
    assert (
        ingest_sql.call(
            SERVICE_FOLDER_SYNC, "SELECT ingest.fail_job($1, $2, 'test_error', true)", job, second
        )
        is None
    )
    assert ingest_sql.call(
        SERVICE_FOLDER_SYNC, "SELECT ingest.heartbeat_job($1, $2, 300)", job, first
    )


def test_t31_during_a_job_the_loader_login_reaches_that_contract_only(
    pipeline: Pipeline, connect: Callable[[str], Sql], owner: Owner
) -> None:
    seen: list[tuple[int, int]] = []

    async def look_async() -> None:
        connection = await asyncpg.connect(
            host=ENV["LEASE_DB_HOST"],
            port=int(ENV.get("LEASE_DB_PORT", "5432")),
            database=ENV.get("LEASE_DB_NAME", "lease_rag"),
            user="lease_ingest",
            password=ENV["LEASE_DB_INGEST_PASSWORD"],
            ssl="disable",
        )
        try:
            async with connection.transaction():
                await connection.execute(
                    "SELECT set_config('app.user_id', $1, true)", str(SERVICE_FOLDER_SYNC)
                )
                contracts = await connection.fetchval("SELECT count(*) FROM app.contracts")
                docs = await connection.fetchval("SELECT count(*) FROM app.contract_documents")
            seen.append((int(contracts), int(docs)))
        finally:
            await connection.close()

    def look() -> None:
        # A second loader connection, in its own thread: the loader's event loop is busy here.
        thread = threading.Thread(target=lambda: asyncio.run(look_async()))
        thread.start()
        thread.join(timeout=30)

    pipeline.during_job = look
    pipeline.register(TEXT_1, TEXT_2)
    assert pipeline.run() == ["succeeded"] * 2
    assert seen
    assert set(seen) == {(1, 1)}  # the running job's contract, never the queued one's
    other = connect("ingest")
    try:
        with other.transaction(SERVICE_FOLDER_SYNC):
            assert other.fetchval("SELECT count(*) FROM app.contracts") == 0
            assert other.fetchval("SELECT count(*) FROM app.contract_chunks") == 0
    finally:
        other.close()


def test_the_loader_reads_the_city_list_with_its_permission_only(ingest_sql: Sql) -> None:
    with ingest_sql.transaction(SERVICE_FOLDER_SYNC):
        names = ingest_sql.fetch("SELECT id, name_ar FROM app.cities WHERE NOT is_system")
        ingest_sql.fetch("SELECT city_id, variant FROM app.city_variants")
    assert len(names) >= 3
    with ingest_sql.transaction():  # no user context: no permission, no rows
        assert ingest_sql.fetch("SELECT id FROM app.cities") == []
        assert ingest_sql.fetch("SELECT city_id FROM app.city_variants") == []
    for statement in (
        "SELECT code FROM app.cities",
        "SELECT created_at FROM app.city_variants",
        "UPDATE app.cities SET name_ar = 'x'",
        "INSERT INTO app.city_variants (city_id, variant) SELECT id, 'x' FROM app.cities",
    ):
        error = ingest_sql.error(SERVICE_FOLDER_SYNC, statement)
        assert isinstance(error, asyncpg.InsufficientPrivilegeError), statement


# --- Phase 5a: search over ingested contracts ---------------------------------------------------


def _search(client: Any, query: str, limit: int = 20) -> list[dict[str, Any]]:
    response = client.post(
        "/search", json={"query": query, "limit": limit}, headers={"Origin": ORIGIN}
    )
    assert response.status_code == 200, response.status_code
    return list(response.json()["results"])


def test_search_finds_an_ingested_contract_by_what_its_text_says(
    pipeline: Pipeline, owner: Owner, client: Any
) -> None:
    files = [TEXT_1, TEXT_2]
    if steps.ocr_available():
        files.append(SCANNED)
    elif ENV.get("LEASE_REQUIRE_OCR_TESTS") == "1":
        pytest.fail("LEASE_REQUIRE_OCR_TESTS=1 but Tesseract with ara+eng is missing")
    assert pipeline.register(*files) == ["new_contract"] * len(files)
    assert pipeline.run() == ["succeeded"] * len(files)
    numbers = {row["source_item_id"]: row["contract_number"] for row in documents(owner)}
    login(client, "admin")  # new contracts are unassigned: the administrator sees them
    for path in files:
        expected = truth(path)
        mine = numbers[f"dev:{path.stem}"]
        # The number printed in the contract finds it, on any page (it is chunk context).
        for question, page in (
            (f"ما رقم الوحدة في العقد رقم {expected['contract_number']}؟", 1),
            (f"كم قيمة الإيجار السنوية في العقد رقم {expected['contract_number']}؟", 2),
        ):
            results = _search(client, question, limit=3)
            assert (mine, page) in [(r["contract_number"], r["page"]) for r in results], path.name
            assert results[0]["contract_number"] == mine
        (first, *_) = _search(client, expected["contract_number"], limit=1)
        assert first["highlights"] != []
        for mark in first["highlights"]:
            assert (
                0 <= mark["start"] < mark["end"] <= len(first["snippet"].encode("utf-16-le")) // 2
            )


def test_a_query_in_presentation_forms_finds_the_ingested_word(
    pipeline: Pipeline, client: Any
) -> None:
    """The query goes through the normalization ingestion uses: the presentation forms of a
    word, and the word with diacritics, find what the plain word finds."""
    assert pipeline.register(TEXT_1) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    login(client, "admin")
    plain = _search(client, "عقد")
    assert plain != []
    assert any("عقد" in result["snippet"] for result in plain)
    assert _search(client, "\ufecb\ufed8\ufeaa") == plain
    assert _search(client, "عَقْد") == plain


def test_t6_ingested_chunks_follow_the_contract_city(
    pipeline: Pipeline, owner: Owner, client: Any, app_sql: Sql
) -> None:
    """Unassigned: only who may assign cities finds it. Assigned to Dammam: its users do, and
    Riyadh's still do not."""
    assert pipeline.register(TEXT_1) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    (row,) = documents(owner)
    contract, printed = str(row["contract_id"]), truth(TEXT_1)["contract_number"]

    def found(username: str) -> bool:
        client.cookies.clear()
        login(client, username)
        return contract in [r["contract_id"] for r in _search(client, printed)]

    assert [found(user) for user in ("admin", "city_a", "city_b", "nocity")] == [
        True,
        False,
        False,
        False,
    ]
    # The city comes with the confirmed number (authz.confirm_contract), as from the queue.
    assigned = app_sql.call(
        user_id("admin"),
        "SELECT authz.confirm_contract($1, $2, $3)",
        row["contract_id"],
        city_id("DAMMAM"),
        printed,
    )
    assert assigned == "ok"
    assert [found(user) for user in ("city_a", "city_b", "nocity")] == [False, True, False]


# --- Phase 5b: the current version and run (F-97, F-88, F-89, F-95) ---------------------------

ITEM: Final = "dev:item"


def _versions(owner: Owner) -> list[tuple[int, bool, bool, str | None]]:
    """(version, is current, has a current run, attention) of the test item's versions."""
    return [
        (row["version"], row["is_current"], row["current_run_id"] is not None, row["attention"])
        for row in documents(owner)
        if row["source_item_id"] == ITEM
    ]


def _pages(client: Any, printed: str) -> list[int]:
    return sorted(r["page"] for r in _search(client, printed) if printed in r["snippet"])


def _pending(client: Any, printed: str) -> set[bool]:
    return {r["newer_version_pending"] for r in _search(client, printed)}


def _detail(client: Any, contract: UUID) -> dict[str, Any]:
    response = client.get(f"/contracts/{contract}")
    assert response.status_code == 200, response.status_code
    return dict(response.json())


def _queue_reprocess(owner: Owner, document: UUID) -> None:
    """A re-processing job for one given document version (a late run of an old version)."""
    rows = owner.run(
        ("app.ingestion_jobs", "app.contract_documents"),
        "INSERT INTO app.ingestion_jobs (contract_id, city_id, archived, document_id, "
        "content_sha256, kind, reason, submitted_by) "
        "SELECT d.contract_id, d.city_id, d.archived, d.id, d.content_sha256, 'reprocess', "
        "'other', $2 FROM app.contract_documents d WHERE d.id = $1 RETURNING id",
        document,
        SERVICE_FOLDER_SYNC,
    )
    assert len(rows) == 1


def _two_versions(pipeline: Pipeline, tmp_path: Path) -> tuple[Path, Path]:
    """Version 1 (the first synthetic contract) loaded; the file for version 2 prepared."""
    first, second = tmp_path / "v1.pdf", tmp_path / "v2.pdf"
    shutil.copyfile(TEXT_1, first)
    shutil.copyfile(TEXT_2, second)
    assert pipeline.submit(Submission(ITEM, first)) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    return first, second


def test_a_version_becomes_current_only_when_it_is_loaded_with_text(
    pipeline: Pipeline, owner: Owner, client: Any, tmp_path: Path
) -> None:
    """Registered is not current; loaded with text is. The version before it stays in search
    until then, with the notice, and leaves search afterwards without being deleted."""
    first, second = tmp_path / "v1.pdf", tmp_path / "v2.pdf"
    shutil.copyfile(TEXT_1, first)
    shutil.copyfile(TEXT_2, second)
    old, new = truth(TEXT_1)["contract_number"], truth(TEXT_2)["contract_number"]
    login(client, "admin")

    assert pipeline.submit(Submission(ITEM, first)) == ["new_contract"]
    assert _versions(owner) == [(1, False, False, None)]
    assert _pages(client, old) == []  # registered only: nothing to search
    contract = documents(owner)[0]["contract_id"]
    assert _detail(client, contract)["page_count"] == 0

    assert pipeline.run() == ["succeeded"]
    assert _versions(owner) == [(1, True, True, None)]
    assert _pages(client, old) != [] and _pending(client, old) == {False}
    detail = _detail(client, contract)
    assert detail["page_count"] > 0 and detail["newer_version_pending"] is False

    assert pipeline.register_version(second, item=ITEM, replaces=first) == "new_version"
    assert _versions(owner) == [(1, True, True, None), (2, False, False, None)]
    assert _pages(client, old) != [] and _pages(client, new) == []  # queued: nothing changes
    assert _pending(client, old) == {True}
    assert _detail(client, contract) == {**detail, "newer_version_pending": True}

    assert pipeline.run() == ["succeeded"]
    assert _versions(owner) == [(1, False, True, None), (2, True, True, None)]
    assert _pages(client, old) == [] and _pages(client, new) != []
    assert _pending(client, new) == {False}
    assert _detail(client, contract)["newer_version_pending"] is False
    # Retired from search, not deleted (OPEN-5).
    version_1 = documents(owner)[0]["id"]
    (kept,) = owner.run(
        ("app.contract_chunks",),
        "SELECT count(*) AS n FROM app.contract_chunks WHERE document_id = $1",
        version_1,
    )
    assert kept["n"] > 0


def test_a_late_run_of_an_old_version_does_not_take_the_contract_back(
    pipeline: Pipeline, owner: Owner, client: Any, tmp_path: Path
) -> None:
    first, second = _two_versions(pipeline, tmp_path)
    assert pipeline.register_version(second, item=ITEM, replaces=first) == "new_version"
    assert pipeline.run() == ["succeeded"]
    old, new = truth(TEXT_1)["contract_number"], truth(TEXT_2)["contract_number"]
    version_1 = documents(owner)[0]
    _queue_reprocess(owner, version_1["id"])
    assert pipeline.run() == ["succeeded"]
    again = documents(owner)[0]
    # Version 1 has a new current run of its own, and version 2 is still the current version.
    assert again["current_run_id"] not in (None, version_1["current_run_id"])
    assert _versions(owner) == [(1, False, True, None), (2, True, True, None)]
    login(client, "admin")
    assert _pages(client, old) == [] and _pages(client, new) != []


# This contract's lock only (class 5022 and the contract's hash, as the loader takes it), in this
# database; pg_locks also lists other databases of the cluster. $1 contract, $2 backend.
_HOLDS_LOCK: Final = (
    "SELECT EXISTS (SELECT 1 FROM pg_locks l WHERE l.locktype = 'advisory' AND l.classid = 5022 "
    "AND l.objsubid = 2 AND l.objid::bigint = (hashtext($1::text)::bigint & 4294967295) "
    "AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
    "AND l.granted AND l.pid = $2)"
)
# Whether backend $2 waits for that lock, and how many transaction IDs it holds (one that has
# written holds its own; one that has only read holds none).
_WAITS_FOR_LOCK: Final = (
    "SELECT EXISTS (SELECT 1 FROM pg_locks l WHERE l.locktype = 'advisory' AND l.classid = 5022 "
    "AND l.objsubid = 2 AND l.objid::bigint = (hashtext($1::text)::bigint & 4294967295) "
    "AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
    "AND NOT l.granted AND l.pid = $2) AS waits, "
    "(SELECT count(*) FROM pg_locks x WHERE x.pid = $2 AND x.locktype = 'transactionid' "
    "AND x.granted) AS written"
)


def test_a_load_waits_for_the_contracts_lock_before_it_writes_anything(
    pipeline: Pipeline, owner: Owner
) -> None:
    """Two loads of one contract are serialized, and the one that waits holds no row yet: a
    loader that waited with its document row locked could deadlock with the one that retires
    that row (review of #21)."""
    assert pipeline.register(TEXT_1) == ["new_contract"]
    contract = str(documents(owner)[0]["contract_id"])
    loader_pid = pipeline._ingest._connection.get_server_pid()
    held = threading.Event()
    failures: list[BaseException] = []
    # Per poll: (the loader waits for this contract's lock, transaction IDs the loader holds).
    seen: list[tuple[bool, int]] = []

    async def hold_async() -> None:
        connection = await asyncpg.connect(
            host=ENV["LEASE_DB_HOST"],
            port=int(ENV.get("LEASE_DB_PORT", "5432")),
            database=ENV.get("LEASE_DB_NAME", "lease_rag"),
            user="lease_ingest",
            password=ENV["LEASE_DB_INGEST_PASSWORD"],
            ssl="disable",
        )
        try:
            async with connection.transaction():
                await connection.execute(loader_module._PROMOTION_LOCK, contract)
                holder = connection.get_server_pid()
                assert await connection.fetchval(_HOLDS_LOCK, contract, holder)
                held.set()
                for _ in range(400):
                    row = await connection.fetchrow(_WAITS_FOR_LOCK, contract, loader_pid)
                    if row["waits"]:
                        seen.append((True, int(row["written"])))
                        break
                    await asyncio.sleep(0.05)
        except BaseException as error:  # reported to the test thread, never swallowed
            failures.append(error)
        finally:
            held.set()
            await connection.close()

    threads: list[threading.Thread] = []

    def hold() -> None:
        if threads:  # the hook runs at every poll; one holder is enough
            return
        thread = threading.Thread(target=lambda: asyncio.run(hold_async()))
        thread.start()
        threads.append(thread)
        assert held.wait(timeout=30)

    pipeline.during_job = hold
    assert pipeline.run() == ["succeeded"]
    for thread in threads:
        thread.join(timeout=30)
    if failures:
        raise failures[0]
    # The loader of this contract waited for the holder, and had written nothing when it did.
    assert seen == [(True, 0)]


def test_a_newer_version_that_fails_keeps_the_current_one_and_needs_attention(
    pipeline: Pipeline, owner: Owner, client: Any, tmp_path: Path
) -> None:
    first, _ = _two_versions(pipeline, tmp_path)
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.7 synthetic file that is not a PDF")
    assert pipeline.register_version(bad, item=ITEM, replaces=first) == "new_version"
    assert pipeline.run() == ["failed:a0_unreadable"]
    assert _versions(owner) == [(1, True, True, None), (2, False, False, "a0_unreadable")]
    old = truth(TEXT_1)["contract_number"]
    login(client, "admin")
    assert _pages(client, old) != []  # the version before it still answers
    assert _pending(client, old) == {True}


def test_a_run_without_searchable_text_is_not_current_and_needs_attention(
    pipeline: Pipeline,
    owner: Owner,
    client: Any,
    app_sql: Sql,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = _two_versions(pipeline, tmp_path)
    assert pipeline.register_version(second, item=ITEM, replaces=first) == "new_version"
    with monkeypatch.context() as patched:
        patched.setattr(loader_module, "chunk_document", lambda texts: [])  # nothing to index
        assert pipeline.run() == ["succeeded"]
    assert _versions(owner) == [(1, True, True, None), (2, False, False, "no_searchable_text")]
    old, new = truth(TEXT_1)["contract_number"], truth(TEXT_2)["contract_number"]
    login(client, "admin")
    assert _pages(client, old) != [] and _pending(client, old) == {True}

    # The database refuses it too, whoever writes: a run without searchable text, the run of
    # another document, and removing a current run.
    version_1, version_2 = documents(owner)
    (empty_run,) = owner.run(
        ("app.extraction_runs",),
        "SELECT id FROM app.extraction_runs WHERE document_id = $1",
        version_2["id"],
    )
    set_run = "UPDATE app.contract_documents SET current_run_id = $2 WHERE id = $1 RETURNING 1"
    with pytest.raises(asyncpg.CheckViolationError):
        owner.run(ALL, set_run, version_2["id"], empty_run["id"])
    with pytest.raises(asyncpg.CheckViolationError):  # the guard; the foreign key would too
        owner.run(ALL, set_run, version_1["id"], empty_run["id"])
    with pytest.raises(asyncpg.CheckViolationError):
        owner.run(ALL, set_run, version_1["id"], None)
    # A later run of version 2 that does write text makes it current and clears the mark.
    reprocess = app_sql.call(
        user_id("admin"),
        "SELECT authz.request_reprocess($1, $2)",
        version_1["contract_id"],
        "extraction_error",
    )
    assert reprocess == "ok"  # the highest version is the one re-processed
    assert pipeline.run() == ["succeeded"]
    assert _versions(owner) == [(1, False, True, None), (2, True, True, None)]
    assert _pages(client, old) == [] and _pages(client, new) != []
    with pytest.raises(asyncpg.UniqueViolationError):  # one current version per contract
        owner.run(
            ALL,
            "UPDATE app.contract_documents SET is_current = true WHERE id = $1 RETURNING 1",
            version_1["id"],
        )


def test_a_first_version_without_text_leaves_the_contract_without_a_current_version(
    pipeline: Pipeline, owner: Owner, client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loader_module, "chunk_document", lambda texts: [])
    assert pipeline.submit(Submission(ITEM, TEXT_1)) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    assert _versions(owner) == [(1, False, False, "no_searchable_text")]
    login(client, "admin")
    assert _search(client, truth(TEXT_1)["contract_number"]) == []
    detail = _detail(client, documents(owner)[0]["contract_id"])
    assert (detail["page_count"], detail["newer_version_pending"]) == (0, True)


def test_a_job_that_ends_dead_marks_its_version(
    pipeline: Pipeline, owner: Owner, ingest_sql: Sql
) -> None:
    """The lease expired with no attempt left: ``claim_job`` ends the job and marks the
    version, although no loader holds it."""
    assert pipeline.submit(Submission(ITEM, TEXT_1)) == ["new_contract"]
    owner.run(
        ("app.ingestion_jobs",),
        "UPDATE app.ingestion_jobs SET status = 'running', claimed_by = 'gone', attempts = 3, "
        "lease_expires_at = now() - interval '1 minute' WHERE status = 'queued' RETURNING id",
    )
    claimed = ingest_sql.call(SERVICE_FOLDER_SYNC, "SELECT ingest.claim_job('test-loader', 300)")
    assert claimed is None
    assert _versions(owner) == [(1, False, False, "lease_expired")]
    assert documents(owner)[0]["status"] == "dead"


def test_reprocessing_replaces_the_current_run_and_the_pages_follow_it(
    pipeline: Pipeline, owner: Owner, client: Any, app_sql: Sql
) -> None:
    """F-97: each passage is found once, from the new run. F-89: the page rows carry the text
    source and confidence of the current run, not of the first one."""
    assert pipeline.submit(Submission(ITEM, TEXT_1)) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    (row,) = documents(owner)
    login(client, "admin")
    printed = truth(TEXT_1)["contract_number"]
    before = _search(client, printed)
    assert before != []
    # What an earlier run left behind: other page evidence, and an attention mark.
    changed = owner.run(
        ("app.contract_pages",),
        "UPDATE app.contract_pages SET text_source = 'ocr', ocr_confidence = 0.5 "
        "WHERE document_id = $1 RETURNING 1",
        row["id"],
    )
    assert len(changed) > 0
    owner.run(
        ("app.contract_documents",),
        "UPDATE app.contract_documents SET attention = 'load_failed', attention_at = now() "
        "WHERE id = $1 RETURNING 1",
        row["id"],
    )
    reprocess = app_sql.call(
        user_id("admin"), "SELECT authz.request_reprocess($1, $2)", row["contract_id"], "other"
    )
    assert reprocess == "ok"
    assert pipeline.run() == ["succeeded"]
    (again,) = documents(owner)
    assert again["current_run_id"] not in (None, row["current_run_id"])
    assert _versions(owner) == [(1, True, True, None)]
    assert counts(owner, row["contract_id"])["runs"] == 2
    chunks = counts(owner, row["contract_id"])["chunks"]
    after = _search(client, printed)
    assert len(after) == len(before) == chunks // 2  # each passage once, not once per run
    assert [(r["page"], r["snippet"]) for r in after] == [(r["page"], r["snippet"]) for r in before]
    pages = owner.run(
        ("app.contract_pages",),
        "SELECT DISTINCT text_source, ocr_confidence FROM app.contract_pages "
        "WHERE document_id = $1",
        row["id"],
    )
    assert [(page["text_source"], page["ocr_confidence"]) for page in pages] == [
        ("text_layer_repaired", None)
    ]


def test_f95_the_backfill_fills_search_text_and_records_the_current_run(
    pipeline: Pipeline, owner: Owner, client: Any, loop: asyncio.AbstractEventLoop
) -> None:
    """Chunks as they were before migration 0020 (no search text, nothing current): one run of
    the backfill makes them searchable again with the same text; a second run changes nothing."""
    assert pipeline.submit(Submission(ITEM, TEXT_1)) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    (row,) = documents(owner)
    login(client, "admin")
    printed = truth(TEXT_1)["contract_number"]
    before = _search(client, printed)
    texts = "SELECT id, search_text FROM app.contract_chunks WHERE document_id = $1 ORDER BY id"
    stored = owner.run(("app.contract_chunks",), texts, row["id"])
    assert before != [] and all(chunk["search_text"] for chunk in stored)
    with owner._sql.transaction(commit=True):
        owner._sql.execute("SET LOCAL ROLE lease_db_owner")
        for statement in (
            "ALTER TABLE app.contract_documents NO FORCE ROW LEVEL SECURITY",
            "ALTER TABLE app.contract_chunks NO FORCE ROW LEVEL SECURITY",
            "ALTER TABLE app.contract_documents DISABLE TRIGGER contract_documents_guard_current",
            "UPDATE app.contract_documents SET is_current = false, current_run_id = NULL "
            "WHERE source_item_id = 'dev:item'",
            "UPDATE app.contract_chunks SET search_text = '' WHERE document_id IN "
            "(SELECT id FROM app.contract_documents WHERE source_item_id = 'dev:item')",
            "ALTER TABLE app.contract_documents ENABLE TRIGGER contract_documents_guard_current",
            "ALTER TABLE app.contract_chunks FORCE ROW LEVEL SECURITY",
            "ALTER TABLE app.contract_documents FORCE ROW LEVEL SECURITY",
        ):
            owner._sql.execute(statement)
    assert _versions(owner) == [(1, False, False, None)]
    assert _search(client, printed) == []

    connection = owner._sql._connection
    assert loop.run_until_complete(backfill(connection)) == (len(stored), 1, 1)
    assert _versions(owner) == [(1, True, True, None)]
    assert documents(owner)[0]["current_run_id"] == row["current_run_id"]
    assert owner.run(("app.contract_chunks",), texts, row["id"]) == stored  # the loader's text
    assert _search(client, printed) == before
    assert loop.run_until_complete(backfill(connection)) == (0, 0, 0)  # idempotent
    # Row level security is forced again on every table the job touched.
    forced = owner.run(
        (),
        "SELECT count(*) AS n FROM pg_class WHERE relnamespace = 'app'::regnamespace "
        "AND relkind = 'r' AND NOT relforcerowsecurity",
    )
    assert forced[0]["n"] == 0


def test_a_repeated_seed_does_not_take_the_current_version_back(owner: Owner) -> None:
    """The seed can be repeated: it leaves a contract whose current version is a later one."""
    number = "SYN-0001"
    owner.run(
        ("app.contract_documents", "app.contracts"),
        "INSERT INTO app.contract_documents (contract_id, city_id, archived, version, "
        "source_item_id, source_etag, source_path, source_modified_at, source_modified_by, "
        "content_sha256) SELECT d.contract_id, d.city_id, d.archived, 2, d.source_item_id, "
        "'dev-etag-2', d.source_path, now(), d.source_modified_by, sha256('second'::bytea) "
        "FROM app.contract_documents d WHERE d.id = $1",
        document_id(number),
    )
    # Version 2 becomes current with the seeded run's sibling: a run of its own with a chunk.
    owner.run(
        (
            "app.contract_documents",
            "app.extraction_runs",
            "app.contract_chunks",
            "app.ingestion_jobs",
        ),
        "WITH v2 AS (SELECT id, contract_id, city_id, archived, content_sha256 "
        "            FROM app.contract_documents WHERE contract_id = $1 AND version = 2), "
        "job AS (INSERT INTO app.ingestion_jobs (contract_id, city_id, archived, document_id, "
        "          content_sha256, kind, status, attempts, submitted_by) "
        "        SELECT contract_id, city_id, archived, id, content_sha256, 'sync', 'succeeded', "
        "               1, $2 FROM v2 RETURNING id), "
        "run AS (INSERT INTO app.extraction_runs (contract_id, city_id, archived, job_id, "
        "          document_id, stage, status, finished_at) "
        "        SELECT v2.contract_id, v2.city_id, v2.archived, job.id, v2.id, 'stage_a', "
        "               'succeeded', now() FROM v2, job RETURNING id) "
        "INSERT INTO app.contract_chunks (contract_id, city_id, archived, document_id, "
        "  extraction_run_id, chunk_index, text, page_from, page_to, char_start, char_end, "
        "  search_text) "
        "SELECT v2.contract_id, v2.city_id, v2.archived, v2.id, run.id, 0, 'second', 1, 1, 0, 6, "
        "       'second' FROM v2, run",
        contract_id(number),
        SERVICE_FOLDER_SYNC,
    )
    owner.run(
        ("app.contract_documents", "app.extraction_runs", "app.contract_chunks"),
        "UPDATE app.contract_documents SET is_current = false WHERE id = $1",
        document_id(number),
    )
    owner.run(
        ("app.contract_documents", "app.extraction_runs", "app.contract_chunks"),
        "UPDATE app.contract_documents d SET is_current = true, current_run_id = "
        "  (SELECT r.id FROM app.extraction_runs r WHERE r.document_id = d.id) "
        "WHERE d.contract_id = $1 AND d.version = 2",
        contract_id(number),
    )
    owner._sql._run(seed(owner._sql._connection))
    rows = owner.run(
        ("app.contract_documents",),
        "SELECT version, is_current FROM app.contract_documents WHERE contract_id = $1 "
        "ORDER BY version",
        contract_id(number),
    )
    assert [tuple(row) for row in rows] == [(1, False), (2, True)]


# ------------------------------------------------------------------ embeddings (P-16, 0025)
class _DownEmbedder:
    """An embedder that does not answer (the service is down)."""

    name = "fake"
    dimension = EMBEDDING_DIMENSION

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        raise EmbedderUnavailable("ConnectionRefusedError")

    async def embed_query(self, text: str) -> list[float]:
        raise EmbedderUnavailable("ConnectionRefusedError")


def test_every_loaded_chunk_has_one_embedding_with_its_lineage(
    pipeline: Pipeline, owner: Owner
) -> None:
    assert pipeline.register(TEXT_1) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    rows = owner.run(
        ("app.contract_chunks", "app.chunk_embeddings"),
        "SELECT ch.id, e.chunk_id, e.contract_id = ch.contract_id AS same_contract, "
        "e.city_id = ch.city_id AS same_city, e.archived = ch.archived AS same_archived, "
        "e.document_id = ch.document_id AS same_document, "
        "e.extraction_run_id = ch.extraction_run_id AS same_run, e.model, "
        "ext.vector_dims(e.embedding) AS dims "
        "FROM app.contract_chunks ch LEFT JOIN app.chunk_embeddings e ON e.chunk_id = ch.id "
        "WHERE ch.document_id = $1",
        documents(owner)[0]["id"],
    )
    assert rows
    for row in rows:
        assert row["chunk_id"] == row["id"]
        assert all(row[f"same_{c}"] for c in ("contract", "city", "archived", "document", "run"))
        assert (row["model"], row["dims"]) == ("fake", EMBEDDING_DIMENSION)


def test_without_the_embedder_a_new_version_waits_and_the_old_one_stays_current(
    pipeline: Pipeline, owner: Owner, tmp_path: Path
) -> None:
    first, second = _two_versions(pipeline, tmp_path)
    pipeline.embedder = _DownEmbedder()
    assert pipeline.register_version(second, item=ITEM, replaces=first) == "new_version"
    owner.run(  # one attempt, so the run ends here
        ("app.ingestion_jobs",),
        "UPDATE app.ingestion_jobs SET max_attempts = 1 WHERE status = 'queued' RETURNING id",
    )
    (outcome,) = pipeline.run()
    assert outcome.endswith(":embedder_unavailable")
    assert [v[:3] for v in _versions(owner)] == [(1, True, True), (2, False, False)]
    version_2 = next(r["id"] for r in documents(owner) if r["version"] == 2)
    (written,) = owner.run(
        ("app.contract_chunks", "app.chunk_embeddings"),
        "SELECT (SELECT count(*) FROM app.contract_chunks WHERE document_id = $1) AS chunks, "
        "(SELECT count(*) FROM app.chunk_embeddings WHERE document_id = $1) AS embeddings",
        version_2,
    )
    assert (written["chunks"], written["embeddings"]) == (0, 0)


class _FailingAfter:
    """The fake embedder that stops answering after ``calls`` batches (a stopped run)."""

    name = "fake"
    dimension = EMBEDDING_DIMENSION

    def __init__(self, calls: int) -> None:
        self._inner = FakeProvider(EMBEDDING_DIMENSION)
        self._left = calls

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if self._left == 0:
            raise EmbedderUnavailable("ConnectionRefusedError")
        self._left -= 1
        return await self._inner.embed(texts)

    async def embed_query(self, text: str) -> list[float]:
        return await self._inner.embed_query(text)


def test_the_embedding_backfill_writes_what_the_loader_writes_resumes_and_repeats(
    pipeline: Pipeline, owner: Owner, loop: asyncio.AbstractEventLoop
) -> None:
    assert pipeline.submit(Submission(ITEM, TEXT_1)) == ["new_contract"]
    assert pipeline.run() == ["succeeded"]
    tables = ("app.chunk_embeddings", "app.contract_chunks", "app.contract_documents")
    vectors = (
        "SELECT e.chunk_id, e.embedding::text AS v FROM app.chunk_embeddings e ORDER BY e.chunk_id"
    )
    loaded = owner.run(tables, vectors)
    owner.run(tables, "DELETE FROM app.chunk_embeddings WHERE true RETURNING chunk_id")
    (missing,) = owner.run(
        tables,
        "SELECT count(*) AS n FROM app.contract_chunks ch JOIN app.contract_documents d "
        "ON d.id = ch.document_id WHERE d.is_current AND d.current_run_id = ch.extraction_run_id",
    )
    assert missing["n"] > 2 * 2

    connection = owner._sql._connection
    # Stopped after two batches of two: complete batches stay, nothing half-written.
    with pytest.raises(EmbedderUnavailable):
        loop.run_until_complete(embedding_backfill(connection, _FailingAfter(2), batch=2))
    assert len(owner.run(tables, vectors)) == 4
    written = loop.run_until_complete(
        embedding_backfill(connection, FakeProvider(EMBEDDING_DIMENSION), batch=2)
    )
    assert written == missing["n"] - 4
    assert (
        loop.run_until_complete(embedding_backfill(connection, FakeProvider(EMBEDDING_DIMENSION)))
        == 0
    )  # idempotent
    after = {row["chunk_id"]: row["v"] for row in owner.run(tables, vectors)}
    # The loaded contract's vectors come back identical: the backfill embeds the same text.
    assert {row["chunk_id"]: row["v"] for row in loaded}.items() <= after.items()
    forced = owner.run(
        (),
        "SELECT count(*) AS n FROM pg_class WHERE relnamespace = 'app'::regnamespace "
        "AND relkind = 'r' AND NOT relforcerowsecurity",
    )
    assert forced[0]["n"] == 0
