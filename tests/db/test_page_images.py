"""Page images (F-141, migration 0035; docs/design/page-images-plan.md section 7).

The loader stores a picture of every page; the API serves it under the contract's own access
rule; a contract without them cannot be confirmed. Seed: every seeded page has a placeholder
picture. SYN-0003 is in Riyadh (city_a), SYN-0006 in Dammam (city_b), SYN-0009 waits.
Synthetic PDFs only."""

import asyncio
import hashlib
import logging
import os
import struct
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid4

import asyncpg
import pytest
from dbsupport import (
    Owner,
    Sql,
    city_id,
    contract_id,
    document_id,
    error_without_request_id,
    login,
    role_id,
    user_id,
)
from fastapi.testclient import TestClient
from test_confirm_terms import CONTRACT, HEAD, PENDING, confirm, put, terms
from test_ingest_pipeline import SCANNED, TEXT_1, Pipeline, documents, truth

from lease_rag.ingestion.view_image import MAX_VIEW_BYTES, view_name

IMAGES: Final = ("app.page_images",)
PNG: Final = b"\x89PNG\r\n\x1a\n"
NOT_FOUND: Final = {"error": {"code": "not_found", "message": "Not Found"}}
DAMMAM_CONTRACT: Final = contract_id("SYN-0006")


@pytest.fixture
def pipeline(
    tmp_path: Path, loop: asyncio.AbstractEventLoop, ingest_sql: Sql, owner: Owner
) -> Iterator[Pipeline]:
    yield Pipeline(tmp_path, loop, ingest_sql)


def image_url(contract: Any, page: Any = 1) -> str:
    return f"/contracts/{contract}/pages/{page}/image"


def stored(owner: Owner, contract: UUID) -> list[dict[str, Any]]:
    rows = owner.run(
        IMAGES,
        "SELECT document_id, page_number, city_id, archived, sha256, byte_size, width, height, "
        "image, created_at FROM app.page_images WHERE contract_id = $1 ORDER BY page_number",
        contract,
    )
    return [dict(row) for row in rows]


def drop_images(owner: Owner, contract: UUID) -> None:
    owner.run(IMAGES, "DELETE FROM app.page_images WHERE contract_id = $1 RETURNING 1", contract)


def as_user(client: TestClient, username: str) -> TestClient:
    client.cookies.clear()
    login(client, username)
    return client


# ------------------------------------------------------------------ the loader stores them
def test_the_loader_stores_a_picture_of_every_page_with_the_lineage_of_the_page(
    pipeline: Pipeline, owner: Owner
) -> None:
    assert pipeline.register(TEXT_1, SCANNED) == ["new_contract"] * 2
    assert pipeline.run() == ["succeeded"] * 2
    for row in documents(owner):
        images = stored(owner, row["contract_id"])
        # A text-layer page has a picture too, not only a page that went to OCR.
        assert [image["page_number"] for image in images] == list(range(1, row["page_count"] + 1))
        for image in images:
            data = bytes(image["image"])
            assert data.startswith(PNG)
            assert bytes(image["sha256"]) == hashlib.sha256(data).digest()
            assert image["byte_size"] == len(data)
            assert (image["width"], image["height"]) == (1241, 1754)  # A4 at 150 dpi
            assert (image["document_id"], image["city_id"], image["archived"]) == (
                row["id"],
                row["city_id"],
                False,
            )


def test_the_same_file_processed_again_leaves_the_stored_pictures_as_they_are(
    pipeline: Pipeline, owner: Owner, app_sql: Sql
) -> None:
    pipeline.register(TEXT_1)
    assert pipeline.run() == ["succeeded"]
    (row,) = documents(owner)
    before = stored(owner, row["contract_id"])
    assert (
        app_sql.call(
            user_id("admin"), "SELECT authz.request_reprocess($1, 'other')", row["contract_id"]
        )
        == "ok"
    )
    assert pipeline.run() == ["succeeded"]
    assert stored(owner, row["contract_id"]) == before


def chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))


def with_a_text_chunk(path: Path) -> None:
    data = path.read_bytes()
    path.write_bytes(data[:33] + chunk(b"tEXt", b"a\x00b") + data[33:])


def too_wide(path: Path) -> None:
    data = bytearray(path.read_bytes())
    data[16:20] = struct.pack(">I", 4001)
    path.write_bytes(bytes(data))


def too_large(path: Path) -> None:
    with path.open("r+b") as handle:
        handle.truncate(MAX_VIEW_BYTES + 1)


def a_link(path: Path) -> None:
    kept = path.with_name("kept.png")
    path.rename(kept)
    path.symlink_to(kept)


def a_second_name(path: Path) -> None:
    os.link(path, path.with_name("other.png"))


@pytest.mark.parametrize(
    "tamper",
    [Path.unlink, with_a_text_chunk, too_wide, too_large, a_link, a_second_name],
    ids=["missing", "extra_chunk", "dimensions", "over_the_cap", "link", "second_name"],
)
def test_a_page_without_an_acceptable_picture_loads_nothing(
    pipeline: Pipeline, owner: Owner, tamper: Any
) -> None:
    done: set[Path] = set()

    def after(job_dir: Path) -> None:
        if job_dir not in done:
            done.add(job_dir)
            tamper(job_dir / view_name(2))

    pipeline.after_stage_a = after
    pipeline.register(TEXT_1)
    assert pipeline.run() == ["integrity_mismatch:integrity_mismatch"]
    (row,) = documents(owner)
    assert (row["page_count"], row["is_current"]) == (None, False)
    assert stored(owner, row["contract_id"]) == []
    pages = owner.run(
        ("app.contract_pages",),
        "SELECT 1 FROM app.contract_pages WHERE contract_id = $1",
        row["contract_id"],
    )
    assert pages == []
    assert list(pipeline.scratch.iterdir()) == []


def test_the_loader_login_writes_a_picture_only_inside_its_running_job(
    ingest_sql: Sql, owner: Owner
) -> None:
    (image,) = stored(owner, DAMMAM_CONTRACT)[:1]
    drop_images(owner, DAMMAM_CONTRACT)
    insert = (
        "INSERT INTO app.page_images (contract_id, city_id, archived, document_id, page_number, "
        "sha256, byte_size, width, height, image) VALUES ($1, $2, false, $3, 1, $4, $5, $6, $7, $8)"
    )
    # No job of this contract is running: the policy refuses the row.
    error = ingest_sql.error(
        None,
        insert,
        DAMMAM_CONTRACT,
        city_id("DAMMAM"),
        document_id("SYN-0006"),
        image["sha256"],
        image["byte_size"],
        image["width"],
        image["height"],
        image["image"],
    )
    assert isinstance(error, asyncpg.InsufficientPrivilegeError)
    assert stored(owner, DAMMAM_CONTRACT) == []
    # It never reads a picture back, and it removes none.
    for statement in (
        "SELECT image FROM app.page_images",
        "SELECT * FROM app.page_images",
        "DELETE FROM app.page_images",
    ):
        assert isinstance(ingest_sql.error(None, statement), asyncpg.InsufficientPrivilegeError), (
            statement
        )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.page_images SET page_number = page_number",
        "UPDATE app.page_images SET image = image",
        "DELETE FROM app.page_images",
        "INSERT INTO app.page_images (contract_id, city_id, document_id, page_number, sha256, "
        "byte_size, width, height, image) SELECT contract_id, city_id, document_id, 99, sha256, "
        "byte_size, width, height, image FROM app.page_images LIMIT 1",
    ],
)
def test_the_runtime_login_only_reads_pictures(app_sql: Sql, statement: str) -> None:
    error = app_sql.error(user_id("admin"), statement)
    assert isinstance(error, asyncpg.InsufficientPrivilegeError)


def test_the_table_refuses_what_is_not_a_bounded_png(owner: Owner) -> None:
    for change in (
        "image = '\\x00'::bytea || image",
        "byte_size = byte_size + 1",
        "width = 4001",
        "height = 0",
        "page_number = 101",
        "sha256 = '\\x00'::bytea",
    ):
        with pytest.raises(asyncpg.CheckViolationError):
            owner.run(
                IMAGES,
                # The fixed fragments above, never input.
                "UPDATE app.page_images SET " + change + " WHERE contract_id = $1 RETURNING 1",  # noqa: S608
                DAMMAM_CONTRACT,
            )


def test_a_picture_goes_with_its_page_row(owner: Owner) -> None:
    assert stored(owner, DAMMAM_CONTRACT) != []
    owner.run(
        ("app.contract_pages", "app.page_images", "app.contract_chunks", "app.contract_fields"),
        "DELETE FROM app.contract_pages WHERE contract_id = $1 RETURNING 1",
        DAMMAM_CONTRACT,
    )
    assert stored(owner, DAMMAM_CONTRACT) == []


# ------------------------------------------------------------------ the endpoint
def test_a_reader_gets_the_picture_of_a_page_of_their_city_as_a_png(
    client: TestClient, owner: Owner
) -> None:
    (first, *_) = stored(owner, DAMMAM_CONTRACT)
    response = as_user(client, "city_b").get(image_url(DAMMAM_CONTRACT))
    assert response.status_code == 200
    assert response.content == bytes(first["image"])
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["content-disposition"] == "inline"
    assert response.headers["content-length"] == str(first["byte_size"])


def test_other_responses_keep_the_plain_no_store(client: TestClient) -> None:
    as_user(client, "city_b")
    for path in ("/me", image_url(uuid4())):
        assert client.get(path).headers["cache-control"] == "no-store"


def test_another_city_an_unknown_contract_and_a_bad_page_are_one_404(
    client: TestClient, owner: Owner
) -> None:
    pages = len(stored(owner, DAMMAM_CONTRACT))
    as_user(client, "city_a")
    marker = owner.audit_marker()
    answers = [
        client.get(path)
        for path in (
            image_url(DAMMAM_CONTRACT),  # a contract of a city the reader does not hold
            image_url(uuid4()),
            image_url("not-an-id"),
            image_url(PENDING),  # waits for its city
        )
    ]
    as_user(client, "city_b")
    answers += [
        client.get(image_url(DAMMAM_CONTRACT, page))
        for page in (0, pages + 1, 101, 1000, -1, "x", "1.0", "+1", "1e0", "٣", " 1")
    ]
    for response in answers:
        assert response.status_code == 404, response.request.url
        assert error_without_request_id(response.json()) == NOT_FOUND
        assert response.headers["cache-control"] == "no-store"
    # A 404 is not a read.
    assert [row for row in owner.audit_since(marker) if row["action"] == "contract.read"] == []


def test_a_holder_of_read_all_gets_the_picture_and_the_read_says_so(
    client: TestClient, owner: Owner
) -> None:
    marker = owner.audit_marker()
    assert as_user(client, "reader").get(image_url(DAMMAM_CONTRACT, 2)).status_code == 200
    assert as_user(client, "city_b").get(image_url(DAMMAM_CONTRACT, 1)).status_code == 200
    reads = [row for row in owner.audit_since(marker) if row["action"] == "contract.read"]
    assert [
        (row["actor_user_id"], row["outcome"], row["reason_code"], row["target_id"], row["detail"])
        for row in reads
    ] == [
        (
            user_id("reader"),
            "ok",
            "read_all",
            str(DAMMAM_CONTRACT),
            {"operation": "page_image", "page": 2},
        ),
        (
            user_id("city_b"),
            "ok",
            None,
            str(DAMMAM_CONTRACT),
            {"operation": "page_image", "page": 1},
        ),
    ]


def test_a_waiting_contract_shows_its_pages_to_the_administrator_only(client: TestClient) -> None:
    assert as_user(client, "admin").get(image_url(PENDING)).status_code == 200
    for reader in ("city_a", "city_b", "nocity"):
        assert as_user(client, reader).get(image_url(PENDING)).status_code == 404


def test_after_a_move_the_picture_follows_the_contract(
    client: TestClient, app_sql: Sql, owner: Owner
) -> None:
    assert as_user(client, "city_a").get(image_url(CONTRACT)).status_code == 200
    moved = app_sql.call(
        user_id("admin"), "SELECT authz.move_contract($1, $2)", CONTRACT, city_id("DAMMAM")
    )
    assert moved == "ok"
    assert {image["city_id"] for image in stored(owner, CONTRACT)} == {city_id("DAMMAM")}
    assert as_user(client, "city_a").get(image_url(CONTRACT)).status_code == 404
    assert as_user(client, "city_b").get(image_url(CONTRACT)).status_code == 200


def test_an_archived_contract_has_no_picture_for_its_readers(
    client: TestClient, app_sql: Sql, owner: Owner
) -> None:
    archived = app_sql.call(
        user_id("admin"), "SELECT authz.archive_contract($1, 'duplicate')", DAMMAM_CONTRACT
    )
    assert archived == "ok"
    assert {image["archived"] for image in stored(owner, DAMMAM_CONTRACT)} == {True}
    for reader in ("city_b", "reader"):
        url = f"/contracts/{DAMMAM_CONTRACT}"
        as_user(client, reader)
        assert client.get(url).status_code == client.get(image_url(DAMMAM_CONTRACT)).status_code


def test_no_session_and_no_permission_answer_as_the_other_contract_routes(
    client: TestClient, owner: Owner
) -> None:
    assert client.get(image_url(DAMMAM_CONTRACT)).status_code == 401
    owner.run(
        ("app.user_roles",),
        "DELETE FROM app.user_roles WHERE user_id = $1 RETURNING 1",
        user_id("city_b"),
    )
    assert as_user(client, "city_b").get(image_url(DAMMAM_CONTRACT)).status_code == 403


def test_only_the_current_version_is_served(client: TestClient, owner: Owner) -> None:
    owner.run(
        ("app.contract_documents",),
        "UPDATE app.contract_documents SET is_current = false WHERE contract_id = $1 RETURNING 1",
        DAMMAM_CONTRACT,
    )
    assert stored(owner, DAMMAM_CONTRACT) != []
    assert as_user(client, "city_b").get(image_url(DAMMAM_CONTRACT)).status_code == 404


# ------------------------------------------------------------------ no confirmation without
def test_terms_are_not_confirmed_or_corrected_without_the_pictures(
    client: TestClient, app_sql: Sql, owner: Owner
) -> None:
    drop_images(owner, CONTRACT)
    marker = owner.audit_marker()
    assert confirm(app_sql, "admin", CONTRACT, terms()) == "rejected:no_page_images"
    refused = [row for row in owner.audit_since(marker) if row["outcome"] == "rejected"]
    assert [(row["action"], row["reason_code"]) for row in refused] == [
        ("contract.terms_confirm", "no_page_images")
    ]
    as_user(client, "admin")
    response = put(client, CONTRACT, {"terms": terms()})
    assert response.status_code == 409
    assert error_without_request_id(response.json()) == {
        "error": {"code": "no_page_images", "message": "Conflict"}
    }
    assert client.get(f"/admin/contracts/{CONTRACT}/terms").json()["confirmed"] is None


def test_one_missing_picture_is_enough_to_refuse(app_sql: Sql, owner: Owner) -> None:
    owner.run(
        IMAGES,
        "DELETE FROM app.page_images WHERE contract_id = $1 AND page_number = 1 RETURNING 1",
        CONTRACT,
    )
    assert confirm(app_sql, "admin", CONTRACT, terms()) == "rejected:no_page_images"


def test_a_waiting_contract_is_not_confirmed_without_the_pictures(
    client: TestClient, app_sql: Sql, owner: Owner
) -> None:
    drop_images(owner, PENDING)
    for statement, arguments in (
        ("SELECT authz.confirm_contract($1, $2, $3)", (PENDING, city_id("RIYADH"), "T-0035-1")),
        (
            "SELECT authz.confirm_renewal($1, $2, $3, $4)",
            (PENDING, city_id("RIYADH"), "T-0035-1", CONTRACT),
        ),
    ):
        assert app_sql.call(user_id("admin"), statement, *arguments) == "rejected:no_page_images"
    as_user(client, "admin")
    response = client.post(
        f"/admin/pending/{PENDING}/confirm",
        json={"city_id": str(city_id("RIYADH")), "contract_number": "T-0035-1"},
        headers=HEAD,
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_page_images"
    waiting = owner.run(
        ("app.contracts",), "SELECT number_confirmed_at FROM app.contracts WHERE id = $1", PENDING
    )
    assert waiting[0]["number_confirmed_at"] is None


def test_a_reader_learns_nothing_from_the_new_refusal(app_sql: Sql, owner: Owner) -> None:
    drop_images(owner, CONTRACT)
    assert confirm(app_sql, "city_a", CONTRACT, terms()).startswith("denied:")


# ------------------------------------------------------------------ backfill
def backfill(client: TestClient, limit: int | None = None) -> Any:
    body = {} if limit is None else {"limit": limit}
    return client.post("/admin/page-images/backfill", json=body, headers=HEAD)


def open_jobs(owner: Owner) -> list[tuple[UUID, str, str, UUID]]:
    rows = owner.run(
        ("app.ingestion_jobs",),
        "SELECT contract_id, kind, reason, submitted_by FROM app.ingestion_jobs "
        "WHERE status = 'queued' ORDER BY created_at, id",
    )
    return [(r["contract_id"], r["kind"], r["reason"], r["submitted_by"]) for r in rows]


def test_the_backfill_queues_one_job_for_each_document_without_pictures(
    client: TestClient, owner: Owner
) -> None:
    as_user(client, "admin")
    assert backfill(client).json() == {"queued": 0, "missing": 0}
    drop_images(owner, CONTRACT)
    drop_images(owner, DAMMAM_CONTRACT)
    marker = owner.audit_marker()
    assert backfill(client, 1).json() == {"queued": 1, "missing": 2}
    assert backfill(client).json() == {"queued": 1, "missing": 2}
    # A document with an open job is not queued again.
    assert backfill(client).json() == {"queued": 0, "missing": 2}
    assert sorted(open_jobs(owner)) == sorted(
        (contract, "reprocess", "page_images", user_id("admin"))
        for contract in (CONTRACT, DAMMAM_CONTRACT)
    )
    audited = [row for row in owner.audit_since(marker) if row["action"] == "contract.reprocess"]
    assert [(row["outcome"], row["reason_code"], row["detail"]) for row in audited] == [
        ("ok", "page_images", {"queued": 1}),
        ("ok", "page_images", {"queued": 1}),
        ("ok", "page_images", {"queued": 0}),
    ]


@pytest.mark.parametrize("body", [{"limit": 0}, {"limit": 501}, {"limit": "x"}, {"other": 1}])
def test_the_backfill_refuses_a_malformed_body(client: TestClient, body: dict[str, Any]) -> None:
    as_user(client, "admin")
    response = client.post("/admin/page-images/backfill", json=body, headers=HEAD)
    assert response.status_code == 422


def test_the_backfill_is_for_holders_of_the_reprocess_permission(
    client: TestClient, app_sql: Sql, owner: Owner
) -> None:
    drop_images(owner, DAMMAM_CONTRACT)
    for reader in ("city_b", "reader"):
        assert backfill(as_user(client, reader)).status_code == 403
        assert app_sql.call(user_id(reader), "SELECT authz.request_page_image_backfill(10)") is None
    assert open_jobs(owner) == []
    assert client.post("/admin/page-images/backfill", json={}).status_code == 403  # no Origin
    # The function's own refusal is audited, and the API answers it without undoing that row.
    marker = owner.audit_marker()
    as_user(client, "admin")
    owner.run(
        ("app.user_roles",),
        "DELETE FROM app.user_roles WHERE user_id = $1 AND role_id = $2 RETURNING 1",
        user_id("admin"),
        role_id("administrator"),
    )
    assert app_sql.call(user_id("admin"), "SELECT authz.request_page_image_backfill(10)") is None
    denied = [row for row in owner.audit_since(marker) if row["action"] == "contract.reprocess"]
    assert [(row["outcome"], row["actor_user_id"]) for row in denied] == [
        ("denied", user_id("admin"))
    ]


def test_the_backfill_brings_the_pictures_back_through_the_loader(
    pipeline: Pipeline, client: TestClient, owner: Owner, app_sql: Sql
) -> None:
    pipeline.register(TEXT_1)
    assert pipeline.run() == ["succeeded"]
    (row,) = documents(owner)
    before = stored(owner, row["contract_id"])
    drop_images(owner, row["contract_id"])
    printed = truth(TEXT_1)["contract_number"]
    arguments = (row["contract_id"], city_id("DAMMAM"), printed)
    confirm_it = "SELECT authz.confirm_contract($1, $2, $3)"
    assert app_sql.call(user_id("admin"), confirm_it, *arguments) == "rejected:no_page_images"
    assert backfill(as_user(client, "admin")).json() == {"queued": 1, "missing": 1}
    assert pipeline.run() == ["succeeded"]
    after = stored(owner, row["contract_id"])
    assert [image["sha256"] for image in after] == [image["sha256"] for image in before]
    assert backfill(client).json() == {"queued": 0, "missing": 0}
    assert app_sql.call(user_id("admin"), confirm_it, *arguments) == "ok"


# ------------------------------------------------------------------ the size warning
def test_the_loader_warns_while_the_pictures_take_more_than_the_alert_size(
    pipeline: Pipeline, caplog: pytest.LogCaptureFixture
) -> None:
    pipeline.ingest_settings = pipeline.ingest_settings.model_copy(
        update={"ingest_page_image_alert_bytes": 1}
    )
    pipeline.register(TEXT_1)
    with caplog.at_level(logging.WARNING, logger="lease_rag.ingestion.loader"):
        assert pipeline.run() == ["succeeded"]
    assert [r.message for r in caplog.records if "page images take" in r.message] != []


def test_the_loader_does_not_warn_under_the_alert_size(
    pipeline: Pipeline, caplog: pytest.LogCaptureFixture
) -> None:
    pipeline.register(TEXT_1)
    with caplog.at_level(logging.WARNING, logger="lease_rag.ingestion.loader"):
        assert pipeline.run() == ["succeeded"]
    assert [r.message for r in caplog.records if "page image" in r.message] == []
