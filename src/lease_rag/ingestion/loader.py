"""Stage B loader: ``python -m lease_rag.ingestion.loader`` (docs/design/phase4-plan.md section 5).

Runs as ``lease_ingest`` with the service principal as ``app.user_id``; every row it reads or
writes is reachable only through the job-scoped policies (0014), i.e. only for the contract of
the job it has claimed. For each job:

1. ``ingest.claim_job`` with a lease.
2. A scratch directory of this attempt (mode 0700, a new name per claim) gets a read-only copy
   of the stored file and a request; the Stage A sandboxes (no credentials, no network) write
   their results there. The loader heartbeats while it waits, with a deadline.
3. Cross-check: A0 and A1 page counts and the pages produced must agree, A0's SHA-256 must be
   the job's, and every page must have its view image (checked without decoding it);
   otherwise ``integrity_mismatch`` and nothing is loaded (T22, F-141).
4. One transaction: extraction run, pages, page count, page images, fields, chunks, city
   suggestion, run succeeded, ``finish_job``. A failure rolls it back and fails the job.
5. The scratch directory is deleted in every case; one left by a loader that was stopped hard
   is removed by the next loader once no attempt can still own it.

Logs carry job IDs, counts, and result codes only, never contract text.
"""

import asyncio
import contextlib
import logging
import secrets
import shutil
import signal
import sys
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from pydantic import ValidationError

from lease_rag.domain.permissions import SERVICE_FOLDER_SYNC
from lease_rag.infrastructure.pg import IngestSettings, connect, principal_transaction
from lease_rag.infrastructure.vectors import vector_literal
from lease_rag.ingestion.fields import chunk_document, extract_fields, suggest_city
from lease_rag.ingestion.stage_a import (
    INPUT_NAME,
    MAX_FILE_BYTES,
    REQUEST_NAME,
    A0Result,
    A1Result,
    A2Result,
    Request,
    read_result,
    real_directories,
    write_atomic,
)
from lease_rag.ingestion.store_check import check_store
from lease_rag.ingestion.view_image import ViewRefused, check_view, view_name
from lease_rag.log import configure_logging
from lease_rag.ports.llm import EmbeddingProvider
from lease_rag.providers.embedding import EmbeddingSettings, build_embedder
from lease_rag.providers.local_embedder import EmbedderUnavailable
from lease_rag.search.text import CONTEXT_FIELDS, chunk_search_text, index_text

logger = logging.getLogger(__name__)

UNASSIGNED_CITY: Final = UUID("00000000-0000-0000-0000-000000000001")
TEXT_FIELD_CONFIDENCE: Final = 0.9

_CLAIM: Final = "SELECT ingest.claim_job($1, $2)"
_HEARTBEAT: Final = "SELECT ingest.heartbeat_job($1, $2, $3)"
_FINISH: Final = "SELECT ingest.finish_job($1, $2)"
_FAIL: Final = "SELECT ingest.fail_job($1, $2, $3, $4)"
_JOB: Final = (
    "SELECT id, contract_id, document_id, content_sha256 FROM app.ingestion_jobs WHERE id = $1"
)
_CONTRACT: Final = "SELECT id, city_id, archived FROM app.contracts WHERE id = $1"
_CITIES: Final = "SELECT id, name_ar FROM app.cities WHERE NOT is_system"
_VARIANTS: Final = "SELECT city_id, variant FROM app.city_variants"
_RUN: Final = (
    "INSERT INTO app.extraction_runs (contract_id, city_id, archived, job_id, document_id, stage) "
    "VALUES ($1, $2, $3, $4, $5, 'stage_b') RETURNING id"
)
_RUN_DONE: Final = (
    "UPDATE app.extraction_runs SET status = 'succeeded', finished_at = now() WHERE id = $1"
)
# Pages are per document version and follow its current run (F-89): a run that becomes current
# rewrites the text source and the OCR confidence; a run that does not leaves them as they are.
_PAGE_INSERT: Final = (
    "INSERT INTO app.contract_pages (contract_id, city_id, archived, document_id, page_number, "
    "text_source, ocr_confidence) VALUES ($1, $2, $3, $4, $5, $6, $7) "
    "ON CONFLICT (document_id, page_number) "
)
_PAGE_KEEP: Final = _PAGE_INSERT + "DO NOTHING"
_PAGE_FOLLOW: Final = _PAGE_INSERT + (
    "DO UPDATE SET text_source = EXCLUDED.text_source, ocr_confidence = EXCLUDED.ocr_confidence"
)
# The current run and version (phase5b-plan.md section 3.1), in the transaction of the chunks.
# $1 document, $2 run. A database trigger refuses a run without searchable text.
_CURRENT_RUN: Final = (
    "UPDATE app.contract_documents SET current_run_id = $2, attention = NULL, "
    "attention_at = NULL WHERE id = $1"
)
# One load per contract at a time: without it two loaders that finish two versions of one
# contract together could both look before either commits, and the lower version would stay
# current. A transaction-scoped advisory lock (class 5022, the contract's hash), taken before
# the load writes anything: a loader that already held its own document row and then waited
# here could deadlock with the loader of a higher version that retires that row.
# Under READ COMMITTED the statements after the lock see what the loader before it committed.
_PROMOTION_LOCK: Final = "SELECT pg_advisory_xact_lock(5022, hashtext($1::text))"
# $1 contract, $2 document: lower versions stop being current; this one becomes current unless
# a higher version is (a late re-processing of an old version does not take the contract back).
# P-23 (0037): a version that waits for the administrator's decision (an uploaded version of an
# existing contract), or that an administrator rejected, retires nothing and never becomes
# current here, also when it is processed again. Only authz.accept_upload makes a waiting
# version current. The table's check constraints refuse it for any other writer.
_RETIRE_LOWER: Final = (
    "UPDATE app.contract_documents SET is_current = false "
    "WHERE contract_id = $1 AND is_current AND version < "
    "  (SELECT d.version FROM app.contract_documents d WHERE d.id = $2 "
    "   AND NOT d.awaiting_decision AND d.rejected_at IS NULL)"
)
_CURRENT_VERSION: Final = (
    "UPDATE app.contract_documents SET is_current = true "
    "WHERE id = $2 AND NOT is_current AND NOT awaiting_decision AND rejected_at IS NULL "
    "AND NOT EXISTS "
    "  (SELECT 1 FROM app.contract_documents o WHERE o.contract_id = $1 AND o.is_current)"
)
NO_SEARCHABLE_TEXT: Final = "no_searchable_text"
_ATTENTION: Final = (
    "UPDATE app.contract_documents SET attention = $2, attention_at = now() WHERE id = $1"
)
_PAGE_COUNT: Final = "UPDATE app.contract_documents SET page_count = $2 WHERE id = $1"
_FIELD: Final = (
    "INSERT INTO app.contract_fields (contract_id, city_id, archived, document_id, "
    "extraction_run_id, field_name, value_text, page_number, char_start, char_end, confidence, "
    "source, verified) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, false)"
)
_CHUNK: Final = (
    "INSERT INTO app.contract_chunks (contract_id, city_id, archived, document_id, "
    "extraction_run_id, chunk_index, text, page_from, page_to, char_start, char_end, search_text) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)"
)
# The embeddings of the run's chunks (migration 0025), matched by chunk index; $6 the vectors in
# the text form of pgvector, in chunk-index order ($5).
_EMBEDDINGS: Final = (
    "INSERT INTO app.chunk_embeddings (chunk_id, contract_id, city_id, archived, document_id, "
    "extraction_run_id, model, embedding) "
    "SELECT ch.id, ch.contract_id, ch.city_id, ch.archived, ch.document_id, ch.extraction_run_id, "
    "$4, v.embedding::ext.vector "
    "FROM unnest($5::integer[], $6::text[]) AS v(chunk_index, embedding) "
    "JOIN app.contract_chunks ch ON ch.extraction_run_id = $3 AND ch.chunk_index = v.chunk_index "
    "WHERE ch.contract_id = $1 AND ch.document_id = $2"
)
# The picture of a page (0035): per document page, not per run. A reprocessing of the same
# file renders the same bytes and changes nothing; other bytes (changed render settings)
# replace the stored ones.
_PAGE_IMAGE: Final = (
    "INSERT INTO app.page_images (contract_id, city_id, archived, document_id, page_number, "
    "sha256, byte_size, width, height, image) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) "
    # The parameters again, not EXCLUDED: reading EXCLUDED.image would need SELECT on the
    # image column, which the loader does not have.
    "ON CONFLICT (document_id, page_number) DO UPDATE SET sha256 = $6, byte_size = $7, "
    "width = $8, height = $9, image = $10 WHERE page_images.sha256 IS DISTINCT FROM $6"
)
# Table, TOAST and indexes: what the images take in the database.
_PAGE_IMAGE_BYTES: Final = "SELECT pg_total_relation_size('app.page_images'::regclass)"
_ALERT_EVERY_SECONDS: Final = 3600.0
_SUGGESTION: Final = (
    "INSERT INTO app.city_suggestions (contract_id, city_id, archived, suggested_city_id, method, "
    "source, confidence) VALUES ($1, $2, $3, $4, 'label_anchored', $5, $6)"
)


class JobFailure(Exception):
    """A job ends with this error class; ``retryable`` decides between queue and failed."""

    def __init__(self, error_class: str, retryable: bool) -> None:
        super().__init__(error_class)
        self.error_class = error_class
        self.retryable = retryable


@dataclass(frozen=True)
class PageText:
    number: int
    source: str  # text_layer_repaired | ocr
    text: str
    confidence: float | None


Hook = Callable[[], object]


class Loader:
    def __init__(
        self,
        connection: Any,
        settings: IngestSettings,
        *,
        embedder: EmbeddingProvider,
        between_polls: Hook | None = None,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        self._db = connection
        self._settings = settings
        self._embedder = embedder
        self._between_polls = between_polls
        self._sleep = sleep
        self._last_beat = 0.0  # one heartbeat clock per claimed job, across the Stage A waits
        self._last_size_check: float | None = None

    async def _in_context(self, statement: str, *arguments: object) -> Any:
        async with principal_transaction(self._db, SERVICE_FOLDER_SYNC):
            return await self._db.fetchval(statement, *arguments)

    # --- one job ---------------------------------------------------------------------------

    async def run_once(self) -> str | None:
        """Claim and process one job. Returns its outcome, or ``None`` when the queue is empty."""
        s = self._settings
        self._sweep()
        job_id = await self._in_context(_CLAIM, s.ingest_worker, s.ingest_lease_seconds)
        if job_id is None:
            return None
        # One directory per ATTEMPT: a step process left over from an earlier attempt of this
        # job cannot publish into this one, and this attempt's cleanup removes only its own.
        job_dir = s.scratch_dir / f"{job_id}.{secrets.token_hex(8)}"
        self._last_beat = time.monotonic()  # the claim started the lease
        try:
            async with principal_transaction(self._db, SERVICE_FOLDER_SYNC):
                job = await self._db.fetchrow(_JOB, job_id)
            sha256 = bytes(job["content_sha256"]).hex()
            self._prepare(job_dir, job_id, sha256)
            pages, a0_pages = await self._wait_for_stage_a(job_dir, job_id, sha256)
            self._cross_check(a0_pages, pages)
            views = self._check_views(job_dir, pages)
            await self._load(job, pages, job_dir, views)
            outcome = "succeeded"
            await self._warn_when_images_are_large()
        except JobFailure as failure:
            outcome = (
                await self._in_context(
                    _FAIL, job_id, s.ingest_worker, failure.error_class, failure.retryable
                )
                or "lost"
            )
            outcome = f"{outcome}:{failure.error_class}"
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)
        logger.info("job %s: %s", job_id, outcome)
        return str(outcome)

    async def _warn_when_images_are_large(self) -> None:
        """A log line, at most once an hour, while the page images take more than the
        configured size. It is a log line only: nothing is notified by it."""
        now = time.monotonic()
        if self._last_size_check is not None and now - self._last_size_check < _ALERT_EVERY_SECONDS:
            return
        self._last_size_check = now
        try:
            size = int(await self._in_context(_PAGE_IMAGE_BYTES))
        except Exception as error:  # the job is done; a failed measurement must not undo it
            logger.warning("page image size not measured: %s", type(error).__name__)
            return
        if size > self._settings.ingest_page_image_alert_bytes:
            logger.warning(
                "page images take %d MB, over the alert size of %d MB",
                size // 2**20,
                self._settings.ingest_page_image_alert_bytes // 2**20,
            )

    def _sweep(self) -> None:
        """Remove directories no attempt can still own: left by a loader that was stopped hard
        (also after its job was finished or dead). An attempt lives at most the Stage A time
        limit plus one lease, so anything older belongs to nobody."""
        s = self._settings
        limit = s.ingest_stage_a_timeout_seconds + s.ingest_lease_seconds
        oldest = datetime.now(UTC).timestamp() - limit
        for entry, modified in real_directories(s.scratch_dir):
            if modified < oldest:
                shutil.rmtree(entry, ignore_errors=True)
                logger.info("removed an abandoned scratch directory")

    def _prepare(self, job_dir: Path, job_id: UUID, sha256: str) -> None:
        source = self._settings.store_dir / f"{sha256}.pdf"
        if not source.is_file():
            raise JobFailure("stored_file_missing", retryable=False)
        if source.stat().st_size > MAX_FILE_BYTES:  # refused here, before a copy is made
            raise JobFailure("input_too_large", retryable=False)
        job_dir.mkdir(mode=0o700, parents=False)
        job_dir.chmod(0o700)
        target = job_dir / INPUT_NAME
        shutil.copyfile(source, target)
        target.chmod(0o400)
        write_atomic(job_dir / REQUEST_NAME, Request(job_id=str(job_id)))

    async def _wait(self, job_dir: Path, job_id: UUID, step: str, deadline: float) -> Any:
        s = self._settings
        renew_after = s.ingest_lease_seconds / 3
        while True:
            if self._between_polls is not None:
                self._between_polls()
            try:
                result = read_result(job_dir, step)
            except (ValueError, ValidationError) as error:
                raise JobFailure("invalid_stage_a_output", retryable=False) from error
            if result is not None:
                return result
            now = time.monotonic()
            if now > deadline:
                raise JobFailure("stage_a_timeout", retryable=True)
            if now - self._last_beat > renew_after:
                alive = await self._in_context(
                    _HEARTBEAT, job_id, s.ingest_worker, s.ingest_lease_seconds
                )
                if not alive:
                    raise JobFailure("lease_lost", retryable=True)
                self._last_beat = now
            # Never sleep past the next renewal, whatever the poll interval is.
            await self._sleep(min(s.ingest_poll_seconds, renew_after))

    async def _wait_for_stage_a(
        self, job_dir: Path, job_id: UUID, expected_sha256: str
    ) -> tuple[list[PageText], int]:
        deadline = time.monotonic() + self._settings.ingest_stage_a_timeout_seconds
        a0 = await self._wait(job_dir, job_id, "a0", deadline)
        if not isinstance(a0, A0Result):
            raise JobFailure("invalid_stage_a_output", retryable=False)
        if not a0.ok:
            raise JobFailure(
                f"a0_{a0.reason or 'failed'}", retryable=a0.reason in ("timeout", "crashed")
            )
        if a0.sha256 != expected_sha256:  # the stored file is not the registered content
            raise JobFailure("integrity_mismatch", retryable=False)
        a1 = await self._wait(job_dir, job_id, "a1", deadline)
        if not isinstance(a1, A1Result):
            raise JobFailure("invalid_stage_a_output", retryable=False)
        if not a1.ok:
            raise JobFailure(
                f"a1_{a1.reason or 'failed'}", retryable=a1.reason in ("timeout", "crashed")
            )
        if a1.page_count != a0.page_count:
            raise JobFailure("integrity_mismatch", retryable=False)
        ocr_text: dict[int, tuple[str, float]] = {}
        if any(page.source == "ocr" for page in a1.pages):
            a2 = await self._wait(job_dir, job_id, "a2", deadline)
            if not isinstance(a2, A2Result):
                raise JobFailure("invalid_stage_a_output", retryable=False)
            if not a2.ok:
                raise JobFailure(
                    f"a2_{a2.reason or 'failed'}",
                    retryable=a2.reason in ("timeout", "crashed", "ocr_unavailable"),
                )
            ocr_text = {page.number: (page.text, page.confidence) for page in a2.pages}
        pages: list[PageText] = []
        for page in a1.pages:
            if page.view != view_name(page.number):  # the loader reads by number only
                raise JobFailure("integrity_mismatch", retryable=False)
            if page.source == "ocr":
                if page.number not in ocr_text:
                    raise JobFailure("integrity_mismatch", retryable=False)
                text, confidence = ocr_text.pop(page.number)
                pages.append(PageText(page.number, "ocr", text, confidence))
            else:
                pages.append(PageText(page.number, page.source, page.text, None))
        if ocr_text:  # OCR text for a page A1 did not send to OCR
            raise JobFailure("integrity_mismatch", retryable=False)
        return pages, a0.page_count

    @staticmethod
    def _cross_check(a0_pages: int, pages: list[PageText]) -> None:
        """A0 count = pages produced, numbered 1..n exactly once (ADR-0004, T22)."""
        if sorted(page.number for page in pages) != list(range(1, a0_pages + 1)):
            raise JobFailure("integrity_mismatch", retryable=False)

    @staticmethod
    def _check_views(job_dir: Path, pages: list[PageText]) -> dict[int, bytes]:
        """The SHA-256 of every page's view image. A page without an acceptable image fails
        the job: a contract is never loaded with a page that cannot be shown (F-141). The
        bytes are read again at the insert, one page at a time, and must still be these."""
        try:
            return {page.number: check_view(job_dir, page.number).sha256 for page in pages}
        except ViewRefused as error:
            raise JobFailure("integrity_mismatch", retryable=False) from error

    async def _store_views(
        self, key: tuple[Any, Any, Any], document: UUID, job_dir: Path, views: dict[int, bytes]
    ) -> None:
        for number, expected in sorted(views.items()):
            try:
                view = check_view(job_dir, number)
            except ViewRefused as error:
                raise JobFailure("integrity_mismatch", retryable=False) from error
            if view.sha256 != expected:  # replaced since it was checked
                raise JobFailure("integrity_mismatch", retryable=False)
            await self._db.execute(
                _PAGE_IMAGE,
                *key,
                document,
                number,
                view.sha256,
                len(view.data),
                view.width,
                view.height,
                view.data,
            )

    async def _load(
        self, job: Any, pages: list[PageText], job_dir: Path, views: dict[int, bytes]
    ) -> None:
        texts = [(page.number, page.text) for page in pages]
        by_number = {page.number: page for page in pages}
        fields = extract_fields(texts)
        chunks = chunk_document(texts)
        # Every chunk is also findable by what identifies its contract (the number and the
        # parties as read), because a clause on page 3 does not repeat them.
        # In a fixed order (name, place), so that the backfill job writes the same text.
        # Indexed once per run, not once per chunk.
        context = index_text(
            " ".join(
                f.value
                for f in sorted(fields, key=lambda f: (f.name, f.page, f.char_start))
                if f.name in CONTEXT_FIELDS
            )
        )
        search_texts = [chunk_search_text(c.text, context) for c in chunks]
        # Only a run that wrote searchable text may become current; without it the version
        # (and run) that was current stays, and the version is marked for an administrator.
        searchable = any(search_texts)
        # The vectors are computed before the transaction (no network call while it holds the
        # contract lock). A version becomes current only with its chunks AND their embeddings
        # (phase6-plan section 4): without the embedder the job is retried and the version that
        # was current stays current.
        vectors = await self._embed(job["id"], fields, chunks) if searchable else []
        s = self._settings
        try:
            async with principal_transaction(self._db, SERVICE_FOLDER_SYNC):
                # The lock first, then the contract: an administrator may move the contract
                # while this load waits, and the city read after the wait is the one that holds.
                await self._db.execute(_PROMOTION_LOCK, str(job["contract_id"]))
                contract = await self._db.fetchrow(_CONTRACT, job["contract_id"])
                if contract is None:
                    raise JobFailure("contract_not_reachable", retryable=True)
                key = (contract["id"], contract["city_id"], contract["archived"])
                document = job["document_id"]
                run = await self._db.fetchval(_RUN, *key, job["id"], document)
                await self._db.executemany(
                    _PAGE_FOLLOW if searchable else _PAGE_KEEP,
                    [
                        (
                            *key,
                            document,
                            page.number,
                            page.source,
                            None if page.confidence is None else round(page.confidence, 3),
                        )
                        for page in pages
                    ],
                )
                await self._db.execute(_PAGE_COUNT, document, len(pages))
                await self._store_views(key, document, job_dir, views)
                await self._db.executemany(
                    _FIELD,
                    [
                        (
                            *key,
                            document,
                            run,
                            f.name,
                            f.value,
                            f.page,
                            f.char_start,
                            f.char_end,
                            self._confidence(by_number[f.page]),
                            by_number[f.page].source,
                        )
                        for f in fields
                    ],
                )
                await self._db.executemany(
                    _CHUNK,
                    [
                        (
                            *key,
                            document,
                            run,
                            c.index,
                            c.text,
                            c.page_from,
                            c.page_to,
                            c.char_start,
                            c.char_end,
                            search_text,
                        )
                        for c, search_text in zip(chunks, search_texts, strict=True)
                    ],
                )
                if vectors:
                    await self._db.execute(
                        _EMBEDDINGS,
                        contract["id"],
                        document,
                        run,
                        self._embedder.name,
                        [c.index for c in chunks],
                        [vector_literal(vector) for vector in vectors],
                    )
                if contract["city_id"] == UNASSIGNED_CITY:
                    await self._suggest(key, texts, by_number)
                await self._db.execute(_RUN_DONE, run)
                if searchable:
                    await self._db.execute(_CURRENT_RUN, document, run)
                    await self._db.execute(_RETIRE_LOWER, contract["id"], document)
                    await self._db.execute(_CURRENT_VERSION, contract["id"], document)
                else:
                    await self._db.execute(_ATTENTION, document, NO_SEARCHABLE_TEXT)
                if not await self._db.fetchval(_FINISH, job["id"], s.ingest_worker):
                    raise JobFailure("lease_lost", retryable=True)
        except JobFailure:
            raise
        except Exception as error:  # a database refusal: the whole load is rolled back
            logger.warning("load failed for job %s: %s", job["id"], type(error).__name__)
            raise JobFailure("load_failed", retryable=True) from error

    async def _embed(
        self, job_id: UUID, fields: Sequence[Any], chunks: Sequence[Any]
    ) -> list[list[float]]:
        """One vector per chunk: the values that identify the contract (as read, in the order of
        the search context), then the chunk text, so a clause found by meaning still names its
        contract. Logs the failure class only. The job's lease is renewed while the embedder
        works (review of #24)."""
        context = " ".join(
            f.value
            for f in sorted(fields, key=lambda f: (f.name, f.page, f.char_start))
            if f.name in CONTEXT_FIELDS
        )
        try:
            vectors = await self._renewing(
                job_id, self._embedder.embed([f"{context}\n{c.text}" for c in chunks])
            )
        except EmbedderUnavailable as error:
            logger.warning("embedder unavailable: %s", error)
            raise JobFailure("embedder_unavailable", retryable=True) from None
        if len(vectors) != len(chunks) or any(
            len(vector) != self._embedder.dimension for vector in vectors
        ):
            raise JobFailure("embedder_unavailable", retryable=True)
        return vectors

    async def _renewing(
        self, job_id: UUID, work: Awaitable[list[list[float]]]
    ) -> list[list[float]]:
        """Await ``work`` while renewing the job's lease on the same schedule as the Stage A
        wait. The renewal stops before the result is returned, so it never overlaps the load
        transaction. A lost lease stops the job before anything is written."""
        s = self._settings
        renew_after = s.ingest_lease_seconds / 3
        task: asyncio.Future[list[list[float]]] = asyncio.ensure_future(work)
        try:
            while True:
                left = renew_after - (time.monotonic() - self._last_beat)
                done, _ = await asyncio.wait({task}, timeout=max(left, 0.0))
                if done:
                    return task.result()
                # The lease is renewed from the start of the heartbeat transaction (now()), so
                # the next renewal is counted from before the call, as in the Stage A wait.
                beat = time.monotonic()
                alive = await self._in_context(
                    _HEARTBEAT, job_id, s.ingest_worker, s.ingest_lease_seconds
                )
                if not alive:
                    raise JobFailure("lease_lost", retryable=True)
                self._last_beat = beat
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    @staticmethod
    def _confidence(page: PageText) -> float:
        return round(page.confidence if page.confidence is not None else TEXT_FIELD_CONFIDENCE, 3)

    async def _suggest(
        self,
        key: tuple[Any, Any, Any],
        texts: list[tuple[int, str]],
        by_number: dict[int, PageText],
    ) -> None:
        names: dict[str, list[str]] = {}
        for row in await self._db.fetch(_CITIES):
            names.setdefault(str(row["id"]), []).append(row["name_ar"])
        # The list holds the active cities only (the loader's policy, F-104); a spelling of a
        # city that is not in it suggests nothing.
        for row in await self._db.fetch(_VARIANTS):
            if str(row["city_id"]) in names:
                names[str(row["city_id"])].append(row["variant"])
        suggestion = suggest_city(texts, names)
        if suggestion is None:
            return
        page = by_number[suggestion.page]
        confidence = round(0.6 * (page.confidence if page.confidence is not None else 1.0), 3)
        await self._db.execute(_SUGGESTION, *key, UUID(suggestion.city_id), page.source, confidence)


async def run_forever(settings: IngestSettings, stop: asyncio.Event) -> None:
    embedder = build_embedder(EmbeddingSettings())
    if embedder is None:
        # Without vectors no version could become current: refuse to start (phase6-plan 4).
        raise SystemExit(
            "the loader needs LEASE_EMBEDDING_PROVIDER (local, or fake in development)"
        )
    connection = await connect(
        settings,
        user=settings.db_ingest_user,
        password=settings.db_ingest_password,
        application_name="lease-loader",
    )
    try:
        loader = Loader(connection, settings, embedder=embedder)
        while not stop.is_set():
            try:
                outcome = await loader.run_once()
            # Keep the loop alive; the job's lease expires and it is retried.
            except Exception as error:
                logger.warning("loader error: %s", type(error).__name__)
                outcome = None
                if connection.is_closed():
                    # A dead connection cannot be used again: end the process, so that its
                    # supervisor (compose: restart) starts a new one.
                    raise ConnectionError("the database connection is closed") from error
            if outcome is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=settings.ingest_poll_seconds * 5)
    finally:
        await connection.close()


def unique_worker(label: str) -> str:
    """The configured label plus a random part, new for every process: the job functions
    compare the worker label, so a loader that was replaced (or a second loader started with
    the same configuration) cannot renew, fail or finish another process's claim."""
    return f"{label[:55]}:{secrets.token_hex(4)}"


def main() -> int:
    configure_logging("INFO")
    configured = IngestSettings()
    settings = configured.model_copy(
        update={"ingest_worker": unique_worker(configured.ingest_worker)}
    )
    # Before a job is claimed: a store this user cannot read would end every job as dead.
    store = check_store(settings.store_dir, write=False)
    if not store.usable:
        logger.error(store.line("loader", "read"))
        return 1
    logger.info(store.line("loader", "read"))

    async def serve() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop.set)
        logger.info("loader started: worker=%s", settings.ingest_worker)
        await run_forever(settings, stop)
        logger.info("loader stopped")

    try:
        asyncio.run(serve())
    except ConnectionError:
        logger.error("loader stopped: database connection lost")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
