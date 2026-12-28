"""P-23: the upload routes (docs/design/frontend-api-needs.md, "POST /api/uploads" and after).

The API on the real database, with a temporary directory as the quarantine. What the database
functions decide is tested in ``test_uploads``; here: the answers, what is left in the
quarantine, and that no database connection is held while a body is read. Synthetic files."""

import asyncio
import datetime
import hashlib
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

import httpx
import pytest
from dbsupport import ORIGIN, Owner, Sql, city_id, contract_id, login, user_id
from fastapi.testclient import TestClient
from test_api_admin import only_permissions
from test_ingest_pipeline import TEXT_1, TEXT_2, Pipeline, truth
from test_uploads import (
    RIYADH,
    TARGET,
    UPLOADS,
    _rows,
    audit_of,
    in_store,
    loaded_version,
    make_uploader,
    new_upload,
    store,
    submit,
    upload_row,
    version_upload,
    versions,
)

from lease_rag.api.uploads import UploadSlots

HEAD: Final = {"Origin": ORIGIN}
PDF: Final = TEXT_1.read_bytes()
NAME: Final = "معرض النخيل.pdf"
NOT_FOUND: Final = {"code": "not_found", "message": "Not Found"}
ITEM_KEYS: Final = {
    "id",
    "kind",
    "city",
    "state",
    "reason_code",
    "showroom_suggested",
    "created_at",
    "target_contract_number",
    "contract_id",
}
DECISION_KEYS: Final = {
    "id",
    "kind",
    "state",
    "reason_code",
    "created_at",
    "uploader",
    "city",
    "showroom_suggested",
    "target",
    "contract_id",
    "document",
    "current_version",
    "decision",
}


@pytest.fixture
def quarantine(tmp_path: Path) -> Path:
    directory = tmp_path / "quarantine"
    directory.mkdir()
    return directory


@pytest.fixture
def api(make_client: Any, quarantine: Path, owner: Owner) -> Iterator[TestClient]:
    """The API with a quarantine; city_a, city_b and the administrator may upload."""
    for username in ("city_a", "city_b", "admin"):
        make_uploader(owner, username)
    with make_client(upload_quarantine_dir=quarantine, upload_min_free_gb=0) as client:
        yield client


@pytest.fixture
def pipeline(
    tmp_path: Path, loop: asyncio.AbstractEventLoop, ingest_sql: Sql, owner: Owner
) -> Iterator[Pipeline]:
    yield Pipeline(tmp_path, loop, ingest_sql)


def as_user(client: TestClient, username: str) -> TestClient:
    client.cookies.clear()
    login(client, username)
    return client


def post(
    client: TestClient,
    content: bytes | None = PDF,
    *,
    kind: str | None = "new",
    city: object = RIYADH,
    contract: object = None,
    file_name: str = NAME,
    file_type: str = "application/pdf",
    extra: dict[str, str] | None = None,
) -> httpx.Response:
    data = {
        name: str(value)
        for name, value in (("kind", kind), ("city_id", city), ("contract_id", contract))
        if value is not None
    }
    data.update(extra or {})
    files = None if content is None else {"file": (file_name, content, file_type)}
    if files is None:
        # httpx sends a form without a file as urlencoded; a multipart body needs one part.
        return client.post("/uploads", files={k: (None, v) for k, v in data.items()}, headers=HEAD)
    return client.post("/uploads", data=data, files=files, headers=HEAD)


def error(response: httpx.Response) -> dict[str, Any]:
    body = dict(response.json()["error"])
    body.pop("request_id")
    return body


def invalid(response: httpx.Response) -> str:
    assert response.status_code == 422, response.status_code
    body = error(response)
    assert body["code"] == "validation_error"
    (detail,) = body["details"]
    return str(detail["field"])


def left(quarantine: Path) -> list[str]:
    return sorted(entry.name for entry in quarantine.iterdir())


def rows(owner: Owner) -> list[dict[str, Any]]:
    return [
        dict(row) for row in owner.run(UPLOADS, "SELECT * FROM app.uploads ORDER BY created_at")
    ]


# ------------------------------------------------------------------ POST /uploads
def test_an_upload_is_taken_into_the_quarantine_and_recorded(
    api: TestClient, quarantine: Path, owner: Owner
) -> None:
    marker = owner.audit_marker()
    response = post(as_user(api, "city_a"))
    assert response.status_code == 202, response.text
    item = response.json()
    assert set(item) == ITEM_KEYS
    assert (item["kind"], item["state"], item["reason_code"]) == ("new", "queued", None)
    assert item["city"] == {
        "id": str(RIYADH),
        "code": "RIYADH",
        "name": item["city"]["name"],
        "name_ar": item["city"]["name_ar"],
    }
    assert (item["target_contract_number"], item["contract_id"]) == (None, None)
    # The file name is the showroom suggestion and nothing else.
    assert item["showroom_suggested"] == "معرض النخيل"
    # The file has the upload's ID as its name; no part file is left.
    assert left(quarantine) == [item["id"]]
    assert (quarantine / item["id"]).read_bytes() == PDF
    (row,) = rows(owner)
    assert (str(row["id"]), row["status"], row["uploaded_by"]) == (
        item["id"],
        "received",
        user_id("city_a"),
    )
    assert (bytes(row["content_sha256"]), row["byte_size"]) == (
        hashlib.sha256(PDF).digest(),
        len(PDF),
    )
    (audit,) = audit_of(owner, marker, "upload.submit")
    assert (audit["outcome"], audit["target_id"]) == ("ok", item["id"])
    assert "sha" not in str(audit["detail"]) and NAME not in str(audit["detail"])


def test_the_same_file_again_answers_the_earlier_upload_and_stores_nothing(
    api: TestClient, quarantine: Path, owner: Owner
) -> None:
    first = post(as_user(api, "city_a")).json()
    again = post(api, file_name="another name.pdf")
    assert again.status_code == 200
    assert again.json() == first
    assert left(quarantine) == [first["id"]]
    assert len(rows(owner)) == 1
    # Another user's same file is a new upload (decided when it is stored).
    other = post(as_user(api, "admin"))
    assert other.status_code == 202
    assert other.json()["id"] != first["id"]


def test_a_version_names_its_target(api: TestClient, owner: Owner) -> None:
    response = post(as_user(api, "city_a"), kind="version", city=None, contract=TARGET)
    assert response.status_code == 202
    item = response.json()
    assert (item["kind"], item["target_contract_number"], item["city"]["code"]) == (
        "version",
        "SYN-0003",
        "RIYADH",
    )
    (row,) = rows(owner)
    assert row["target_contract_id"] == TARGET


def test_who_may_not_upload(api: TestClient, quarantine: Path, owner: Owner) -> None:
    api.cookies.clear()
    assert post(api).status_code == 401
    marker = owner.audit_marker()
    assert post(as_user(api, "nocity")).status_code == 403
    assert api.get("/uploads").status_code == 403
    assert api.get(f"/uploads/{uuid4()}").status_code == 403
    assert [row["reason_code"] for row in audit_of(owner, marker, "request.denied")] == [
        "permission"
    ] * 3
    # No trusted Origin: refused before anything is read.
    as_user(api, "city_a")
    refused = api.post("/uploads", files={"file": (NAME, PDF, "application/pdf")})
    assert refused.status_code == 403
    assert (left(quarantine), rows(owner)) == ([], [])


@pytest.mark.parametrize(
    ("arguments", "field"),
    [
        ({"content": None}, "file"),
        ({"content": b""}, "file"),
        ({"kind": None}, "kind"),
        ({"kind": "copy"}, "kind"),
        ({"city": None}, "city_id"),
        ({"city": "riyadh"}, "city_id"),
        ({"contract": TARGET}, "contract_id"),
        ({"kind": "version", "city": None}, "contract_id"),
        ({"kind": "renewal", "city": None, "contract": "x"}, "contract_id"),
        ({"kind": "version", "contract": TARGET}, "city_id"),
        ({"extra": {"note": "x"}}, "file"),
    ],
)
def test_a_part_that_is_missing_or_of_the_wrong_form_is_a_422_that_names_it(
    api: TestClient, quarantine: Path, owner: Owner, arguments: dict[str, Any], field: str
) -> None:
    assert invalid(post(as_user(api, "city_a"), **arguments)) == field
    assert (left(quarantine), rows(owner)) == ([], [])


def test_what_is_not_a_pdf_and_what_is_too_large(
    api: TestClient, quarantine: Path, owner: Owner
) -> None:
    as_user(api, "city_a")
    for response in (post(api, file_type="image/png"), post(api, b"GIF89a not a pdf")):
        assert response.status_code == 415
        assert error(response) == {"code": "not_a_pdf", "message": "Unsupported Media Type"}
    large = post(api, b"%PDF-1.7\n" + b"0" * (20 * 1024 * 1024))
    assert large.status_code == 413
    assert error(large)["code"] == "too_large"
    assert (left(quarantine), rows(owner)) == ([], [])


def test_a_city_or_a_target_the_caller_may_not_upload_to_is_one_404(
    api: TestClient, quarantine: Path, owner: Owner
) -> None:
    as_user(api, "city_a")
    for arguments in (
        {"city": city_id("DAMMAM")},
        {"city": uuid4()},
        {"kind": "version", "city": None, "contract": contract_id("SYN-0006")},
        {"kind": "renewal", "city": None, "contract": contract_id("SYN-0010")},
        {"kind": "version", "city": None, "contract": uuid4()},
    ):
        response = post(api, **arguments)
        assert response.status_code == 404
        assert error(response) == NOT_FOUND
    # The file was read, and is gone.
    assert (left(quarantine), rows(owner)) == ([], [])


def test_a_limit_answers_429_and_never_says_which(
    api: TestClient, make_client: Any, quarantine: Path, owner: Owner
) -> None:
    as_user(api, "city_a")
    _rows(owner, "city_a", 30, reason="damaged")
    marker = owner.audit_marker()
    daily = post(api)
    assert (daily.status_code, daily.headers["Retry-After"]) == (429, "60")
    assert error(daily) == {"code": "upload_limit", "message": "Too Many Requests"}
    # Too many bodies at once: this user's two slots are taken.
    owner.run(UPLOADS, "DELETE FROM app.uploads WHERE true")
    api.app.state.upload_slots = slots = UploadSlots(total=4, per_user=2)  # type: ignore[attr-defined]
    assert slots.take(user_id("city_a")) and slots.take(user_id("city_a"))
    busy = post(api)
    assert (busy.status_code, busy.headers["Retry-After"]) == (429, "5")
    assert error(busy) == error(daily)
    slots.release(user_id("city_a"))
    assert post(api).status_code == 202  # the slot of a finished request is free again
    assert post(api, PDF + b"\n").status_code == 202
    limits = [row["detail"]["limit"] for row in audit_of(owner, marker, "upload.submit")[:2]]
    assert limits == ["daily", "in_flight"]
    # A disk with less free space than the setting asks for.
    with make_client(upload_quarantine_dir=quarantine, upload_min_free_gb=10_000) as full:
        marker = owner.audit_marker()
        short = post(as_user(full, "city_a"), PDF + b"\n\n")
        assert (short.status_code, short.headers["Retry-After"]) == (429, "3600")
        assert error(short) == error(daily)
        (audit,) = audit_of(owner, marker, "upload.submit")
        assert audit["detail"] == {"limit": "disk_space"}


def test_without_a_quarantine_the_route_answers_503(client: TestClient, owner: Owner) -> None:
    make_uploader(owner, "city_a")
    assert post(as_user(client, "city_a")).status_code == 503
    assert rows(owner) == []


def test_a_right_taken_away_while_the_body_is_read_refuses_the_upload(
    api: TestClient, quarantine: Path, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing decided before the body is trusted after it (design 2.2, transaction B)."""
    from lease_rag.api import uploads

    real = uploads.receive_upload

    async def and_meanwhile(*arguments: Any) -> Any:
        body = await real(*arguments)
        # In a worker thread: the harness connection has an event loop of its own.
        await asyncio.to_thread(
            owner.run,
            ("app.user_roles",),
            "DELETE FROM app.user_roles WHERE user_id = $1",
            user_id("city_a"),
        )
        return body

    monkeypatch.setattr(uploads, "receive_upload", and_meanwhile)
    assert post(as_user(api, "city_a")).status_code == 403
    assert (left(quarantine), rows(owner)) == ([], [])


def test_an_upload_that_is_recorded_keeps_its_file_even_when_its_row_cannot_be_shown(
    api: TestClient, quarantine: Path, owner: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The right to upload can go between the statement that records the upload and the one
    that reads it back. The upload is committed then: its file must reach the mover."""
    from lease_rag.api import uploads

    async def not_shown(*_arguments: Any) -> None:
        return None

    monkeypatch.setattr(uploads.store, "get_upload", not_shown)
    assert post(as_user(api, "city_a")).status_code == 404
    (row,) = rows(owner)
    assert row["status"] == "received"
    assert left(quarantine) == [str(row["id"])]


# ------------------------------------------------------------------ no connection while reading
def _slow_body(app: Any, cookies: dict[str, str], pause: float, record: list[int]) -> Any:
    """Send an upload whose body pauses in the middle; ``record`` gets the number of pool
    connections in use during the pause."""
    boundary = "synthetic-boundary-slow"
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="kind"\r\n\r\nnew\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="city_id"\r\n\r\n{RIYADH}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()

    async def body() -> AsyncIterator[bytes]:
        yield head + PDF[:100]
        await asyncio.sleep(pause / 2)
        pool = app.state.database._pool
        record.append(pool.get_size() - pool.get_idle_size())
        await asyncio.sleep(pause / 2)
        yield PDF[100:] + tail

    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url=ORIGIN, cookies=cookies
        ) as client:
            return await client.post(
                "/uploads",
                content=body(),
                headers={**HEAD, "Content-Type": f"multipart/form-data; boundary={boundary}"},
            )

    return send


def test_no_database_connection_is_held_while_a_slow_body_is_read(
    api: TestClient, quarantine: Path, owner: Owner
) -> None:
    as_user(api, "city_a")
    in_use: list[int] = []
    send = _slow_body(api.app, dict(api.cookies), 0.4, in_use)
    assert api.portal is not None
    response = api.portal.call(send)
    assert response.status_code == 202, response.text
    assert in_use == [0]
    assert left(quarantine) == [response.json()["id"]]


def test_a_body_that_takes_too_long_is_a_408_and_leaves_nothing(
    make_client: Any, quarantine: Path, owner: Owner
) -> None:
    make_uploader(owner, "city_a")
    with make_client(
        upload_quarantine_dir=quarantine, upload_min_free_gb=0, upload_body_timeout_seconds=0.2
    ) as slow:
        as_user(slow, "city_a")
        in_use: list[int] = []
        response = slow.portal.call(_slow_body(slow.app, dict(slow.cookies), 1.0, in_use))
    assert response.status_code == 408
    assert error(response) == {"code": "upload_timeout", "message": "Request Timeout"}
    assert (left(quarantine), rows(owner)) == ([], [])


# ------------------------------------------------------------------ GET /uploads
def test_the_list_is_the_callers_own_newest_first_with_the_pause_before_the_next_poll(
    api: TestClient, app_sql: Sql, mover_sql: Sql, owner: Owner
) -> None:
    mine = [new_upload(app_sql, hashlib.sha256(bytes([n])).digest()) for n in range(3)]
    for position, upload in enumerate(mine):  # distinct times, oldest first
        owner.run(
            UPLOADS,
            "UPDATE app.uploads SET created_at = now() - $2::interval WHERE id = $1",
            upload,
            datetime.timedelta(minutes=10 - position),
        )
    theirs, code = submit(
        app_sql, "city_b", "new", hashlib.sha256(b"theirs").digest(), city=city_id("DAMMAM")
    )
    assert code == "ok"
    as_user(api, "city_a")
    first = api.get("/uploads", params={"limit": 2})
    assert first.status_code == 200
    assert first.headers["Retry-After"] == "5"  # something is still queued
    page = first.json()
    assert [item["id"] for item in page["items"]] == [str(mine[2]), str(mine[1])]
    assert all(set(item) == ITEM_KEYS for item in page["items"])
    rest = api.get("/uploads", params={"limit": 2, "cursor": page["next_cursor"]}).json()
    assert ([item["id"] for item in rest["items"]], rest["next_cursor"]) == ([str(mine[0])], None)
    # Nothing moves any more: a longer pause.
    for upload in mine:
        with mover_sql.transaction(commit=True):
            mover_sql.fetchval("SELECT ingest.reject_upload($1, 'damaged', NULL)", upload)
    idle = api.get("/uploads")
    assert idle.headers["Retry-After"] == "30"
    assert {item["reason_code"] for item in idle.json()["items"]} == {"damaged"}
    # One item; someone else's, an unknown and a malformed ID are the same 404.
    assert api.get(f"/uploads/{mine[0]}").json()["id"] == str(mine[0])
    for other in (theirs, uuid4(), "not-an-id"):
        response = api.get(f"/uploads/{other}")
        assert response.status_code == 404
        assert error(response) == NOT_FOUND
    for query in ({"limit": 0}, {"limit": 101}, {"cursor": "x"}, {"state": "all"}):
        assert api.get("/uploads", params=query).status_code == 422
    # A cursor of the administrator's list is not one of this list.
    assert api.get("/uploads", params={"cursor": "d3wyMDI2fHg="}).status_code == 422


# ------------------------------------------------------------------ the administrator
def test_the_administrators_routes_need_assign_city(
    api: TestClient, app_sql: Sql, mover_sql: Sql, pipeline: Pipeline, owner: Owner
) -> None:
    upload = loaded_version(app_sql, mover_sql, pipeline)
    as_user(api, "city_a")
    marker = owner.audit_marker()
    for response in (
        api.get("/admin/uploads"),
        api.get(f"/admin/uploads/{upload}"),
        api.get(f"/admin/uploads/{upload}/pages/1/image"),
        api.post(f"/admin/uploads/{upload}/accept", json={"current_version": 1}, headers=HEAD),
        api.post(f"/admin/uploads/{upload}/reject", json={"reason": "other"}, headers=HEAD),
    ):
        assert response.status_code == 403
    assert len(audit_of(owner, marker, "request.denied")) == 5
    assert versions(owner, TARGET) == [(1, True, False, False), (2, False, True, False)]
    # contract:assign_city without a way to read Riyadh: the upload does not exist.
    only_permissions(owner, "city_b", "contract:assign_city", "contract:read")
    as_user(api, "city_b")
    assert api.get("/admin/uploads").json() == {"items": [], "next_cursor": None}
    for response in (
        api.get(f"/admin/uploads/{upload}"),
        api.get(f"/admin/uploads/{upload}/pages/1/image"),
        api.post(f"/admin/uploads/{upload}/accept", json={"current_version": 1}, headers=HEAD),
        api.post(f"/admin/uploads/{upload}/reject", json={"reason": "other"}, headers=HEAD),
    ):
        assert response.status_code == 404
        assert error(response) == NOT_FOUND


def test_the_administrator_sees_what_a_waiting_version_reads_and_its_pages(
    api: TestClient, app_sql: Sql, mover_sql: Sql, pipeline: Pipeline, owner: Owner
) -> None:
    upload = loaded_version(app_sql, mover_sql, pipeline)
    document = upload_row(owner, upload)["document_id"]
    as_user(api, "admin")
    listed = api.get("/admin/uploads").json()
    (row,) = listed["items"]
    assert set(row) == DECISION_KEYS  # no readings in the list
    marker = owner.audit_marker()
    response = api.get(f"/admin/uploads/{upload}")
    assert response.status_code == 200
    item = response.json()
    assert set(item) == DECISION_KEYS | {"readings", "confirmed", "showroom"}
    assert {key: item[key] for key in DECISION_KEYS} == row
    assert (item["kind"], item["state"], item["current_version"]) == (
        "version",
        "awaiting_confirmation",
        1,
    )
    assert item["uploader"]["id"] == str(user_id("city_a"))
    assert item["target"]["contract_id"] == item["contract_id"] == str(TARGET)
    assert (item["target"]["contract_number"], item["target"]["city"]["code"]) == (
        "SYN-0003",
        "RIYADH",
    )
    expected = truth(TEXT_2)
    assert item["document"] == {
        "version": 2,
        "page_count": expected["page_count"],
        "has_page_images": True,
    }
    assert item["decision"] is None
    # What the UPLOADED version reads, not the current one; pages are pages of that document.
    readings = item["readings"]
    assert set(readings) == {"start_date", "end_date", "annual_rent", "start_hijri", "end_hijri"}
    assert any(reading is not None for reading in readings.values())
    for reading in readings.values():
        assert reading is None or 1 <= reading["page"] <= expected["page_count"]
    assert set(item["showroom"]) == {"name", "suggested"}
    (read,) = audit_of(owner, marker, "contract.read")
    assert (read["target_id"], read["detail"]) == (
        str(TARGET),
        {"operation": "upload_readings", "upload": str(upload)},
    )
    # The picture of a page of the waiting document: only this route serves it.
    marker = owner.audit_marker()
    image = api.get(f"/admin/uploads/{upload}/pages/1/image")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.headers["cache-control"] == "private, no-store"
    (stored,) = owner.run(
        ("app.page_images",),
        "SELECT image FROM app.page_images WHERE document_id = $1 AND page_number = 1",
        document,
    )
    assert image.content == bytes(stored["image"])
    assert image.content != api.get(f"/contracts/{TARGET}/pages/1/image").content
    served = [
        row
        for row in audit_of(owner, marker, "contract.read")
        if row["detail"].get("operation") == "upload_page_image"
    ]
    assert [row["detail"] for row in served] == [
        {"operation": "upload_page_image", "page": 1, "upload": str(upload)}
    ]
    for path in (
        f"/admin/uploads/{upload}/pages/0/image",
        f"/admin/uploads/{upload}/pages/{expected['page_count'] + 1}/image",
        f"/admin/uploads/{upload}/pages/x/image",
        f"/admin/uploads/{uuid4()}/pages/1/image",
        "/admin/uploads/not-an-id/pages/1/image",
        "/admin/uploads/not-an-id",
        f"/admin/uploads/{uuid4()}",
    ):
        response = api.get(path)
        assert response.status_code == 404, path
        assert error(response) == NOT_FOUND


def test_a_picture_that_is_missing_is_a_404_and_blocks_the_acceptance(
    api: TestClient, app_sql: Sql, mover_sql: Sql, pipeline: Pipeline, owner: Owner
) -> None:
    upload = loaded_version(app_sql, mover_sql, pipeline)
    owner.run(
        ("app.page_images",),
        "DELETE FROM app.page_images WHERE document_id = $1 AND page_number = 1",
        upload_row(owner, upload)["document_id"],
    )
    as_user(api, "admin")
    assert api.get(f"/admin/uploads/{upload}").json()["document"]["has_page_images"] is False
    assert api.get(f"/admin/uploads/{upload}/pages/1/image").status_code == 404
    response = api.post(
        f"/admin/uploads/{upload}/accept", json={"current_version": 1}, headers=HEAD
    )
    assert response.status_code == 409
    assert error(response) == {"code": "no_page_images", "message": "Conflict"}
    assert versions(owner, TARGET) == [(1, True, False, False), (2, False, True, False)]


def test_accept_and_reject_answers(
    api: TestClient, app_sql: Sql, mover_sql: Sql, pipeline: Pipeline, owner: Owner
) -> None:
    lower = loaded_version(app_sql, mover_sql, pipeline, TEXT_2)
    higher = loaded_version(app_sql, mover_sql, pipeline, TEXT_1)
    as_user(api, "admin")
    accept, reject = f"/admin/uploads/{higher}/accept", f"/admin/uploads/{lower}/reject"
    for body in (
        {},
        {"current_version": -1},
        {"current_version": "1"},
        {"current_version": 1.5},
        {"current_version": 1, "force": True},
    ):
        assert api.post(accept, json=body, headers=HEAD).status_code == 422
    for body in ({}, {"reason": "because"}, {"reason": "other", "note": "x"}):
        assert api.post(reject, json=body, headers=HEAD).status_code == 422
    assert api.post(accept, json={"current_version": 1}).status_code == 403  # no Origin
    for path in ("/admin/uploads/not-an-id/accept", f"/admin/uploads/{uuid4()}/accept"):
        missing = api.post(path, json={"current_version": 1}, headers=HEAD)
        assert (missing.status_code, error(missing)) == (404, NOT_FOUND)
    stale = api.post(accept, json={"current_version": 0}, headers=HEAD)
    assert (stale.status_code, error(stale)) == (409, {"code": "conflict", "message": "Conflict"})
    done = api.post(accept, json={"current_version": 1}, headers=HEAD)
    assert (done.status_code, done.content) == (204, b"")
    assert versions(owner, TARGET) == [
        (1, False, False, False),
        (2, False, True, False),
        (3, True, False, False),
    ]
    item = api.get(f"/admin/uploads/{higher}").json()
    assert (item["state"], item["decision"]["reason"]) == ("confirmed", None)
    assert item["decision"]["by"]["id"] == str(user_id("admin"))
    # The lower one still waits, is listed, and can only be rejected.
    waiting = api.get("/admin/uploads").json()["items"]
    assert [(row["id"], row["document"]["version"], row["current_version"]) for row in waiting] == [
        (str(lower), 2, 3)
    ]
    late = api.post(f"/admin/uploads/{lower}/accept", json={"current_version": 3}, headers=HEAD)
    assert (late.status_code, error(late)["code"]) == (409, "conflict")
    assert api.post(reject, json={"reason": "superseded"}, headers=HEAD).status_code == 204
    again = api.post(reject, json={"reason": "superseded"}, headers=HEAD)
    assert (again.status_code, error(again)["code"]) == (409, "conflict")
    assert api.get("/admin/uploads").json()["items"] == []
    every = api.get("/admin/uploads", params={"state": "all"}).json()["items"]
    assert [(row["id"], row["state"]) for row in every] == [
        (str(higher), "confirmed"),
        (str(lower), "rejected"),
    ]
    assert every[1]["decision"]["reason"] == "superseded"
    # The uploader sees the state and the closed code, never the reason or the name.
    mine = as_user(api, "city_a").get(f"/uploads/{lower}").json()
    assert (mine["state"], mine["reason_code"]) == ("rejected", "rejected_by_admin")
    assert set(mine) == ITEM_KEYS
    # The version list of the contract tells the three apart.
    states = as_user(api, "admin").get(f"/contracts/{TARGET}/versions").json()["items"]
    assert [(row["version"], row["state"]) for row in states] == [
        (3, "current"),
        (2, "rejected"),
        (1, "previous"),
    ]


def test_the_list_of_the_administrator_pages_and_binds_its_cursor_to_the_state(
    api: TestClient, app_sql: Sql, mover_sql: Sql, pipeline: Pipeline, owner: Owner
) -> None:
    first = loaded_version(app_sql, mover_sql, pipeline, TEXT_2)
    second = loaded_version(app_sql, mover_sql, pipeline, TEXT_1)
    queued = version_upload(app_sql, hashlib.sha256(b"queued").digest())
    assert store(mover_sql, queued) == "stored"
    as_user(api, "admin")
    page = api.get("/admin/uploads", params={"limit": 1}).json()
    assert [row["id"] for row in page["items"]] == [str(first)]  # oldest first
    rest = api.get("/admin/uploads", params={"limit": 1, "cursor": page["next_cursor"]}).json()
    assert ([row["id"] for row in rest["items"]], rest["next_cursor"]) == ([str(second)], None)
    every = api.get("/admin/uploads", params={"state": "all"}).json()["items"]
    assert [row["id"] for row in every] == [str(queued), str(second), str(first)]
    # Not loaded yet: no document, no contract, and no picture.
    assert (every[0]["state"], every[0]["document"], every[0]["contract_id"]) == (
        "queued",
        None,
        None,
    )
    assert api.get(f"/admin/uploads/{queued}/pages/1/image").status_code == 404
    item = api.get(f"/admin/uploads/{queued}").json()
    assert (item["readings"], item["confirmed"], item["showroom"]) == (None, None, None)
    for query in (
        {"state": "all", "cursor": page["next_cursor"]},
        {"state": "rejected"},
        {"limit": 0},
        {"kind": "version"},
    ):
        assert api.get("/admin/uploads", params=query).status_code == 422


def test_a_new_contract_is_shown_and_confirmed_by_the_existing_route(
    api: TestClient, app_sql: Sql, mover_sql: Sql, pipeline: Pipeline, owner: Owner
) -> None:
    upload = new_upload(app_sql, in_store(pipeline, TEXT_1))
    assert store(mover_sql, upload) == "stored"
    assert pipeline.run() == ["succeeded"]
    as_user(api, "admin")
    item = api.get(f"/admin/uploads/{upload}").json()
    assert (item["kind"], item["target"], item["current_version"]) == ("new", None, None)
    assert (item["readings"], item["confirmed"], item["showroom"]) == (None, None, None)
    assert item["city"]["code"] == "RIYADH"  # the uploader's suggestion
    contract = item["contract_id"]
    assert contract == str(upload_row(owner, upload)["contract_id"])
    assert api.get(f"/admin/uploads/{upload}/pages/1/image").status_code == 200
    refused = api.post(f"/admin/uploads/{upload}/accept", json={"current_version": 0}, headers=HEAD)
    assert refused.status_code == 404  # accept is for versions
    confirmed = api.post(
        f"/admin/pending/{contract}/confirm",
        json={"city_id": str(RIYADH), "contract_number": truth(TEXT_1)["contract_number"]},
        headers=HEAD,
    )
    assert confirmed.status_code in (200, 204), confirmed.text
    mine = as_user(api, "city_a").get(f"/uploads/{upload}").json()
    assert (mine["state"], mine["contract_id"]) == ("confirmed", contract)
