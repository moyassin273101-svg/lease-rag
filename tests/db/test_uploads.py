"""P-23, migration 0037: uploads in the database (docs/design/p23-uploads-design.md).

What the functions refuse, what a user can see of ``app.uploads``, the duplicate rule of
section 2.4 row by row, the three marks of a document version (waiting, rejected, current),
the administrator's decision, and the mover's reach. The files are the synthetic fixtures and
a few bytes that are no PDF; the loader that runs here is the real one.

Seed: city_a reads Riyadh and Jeddah, city_b Dammam; SYN-0003 is in Riyadh, SYN-0006 in
Dammam, SYN-0009 waits for its city and number, SYN-0010 is archived."""

import asyncio
import datetime
import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid4

import asyncpg
import pytest
from dbsupport import Owner, Sql, city_id, contract_id, document_id, login, role_id, user_id
from test_api_admin import only_permissions
from test_ingest_pipeline import TEXT_1, TEXT_2, Pipeline, _detail, enqueue, truth

from lease_rag.dev.data import CONTRACTS, UNASSIGNED_CITY_ID, USERS
from lease_rag.ingestion import register

UPLOADS: Final = ("app.uploads",)
DOCUMENTS: Final = ("app.contract_documents",)
JOBS: Final = ("app.ingestion_jobs",)
SUBMIT: Final = "SELECT authz.submit_upload($1, $2, $3, $4, $5, $6, $7)"
ADMISSION: Final = "SELECT authz.upload_admission($1, $2)"
ACCEPT: Final = "SELECT authz.accept_upload($1, $2)"
REJECT: Final = "SELECT authz.reject_upload($1, $2)"
SCANNER: Final = "ClamAV 1.4.3/27500/2026-12-27"
TARGET: Final = contract_id("SYN-0003")
RIYADH: Final = city_id("RIYADH")


@pytest.fixture
def pipeline(
    tmp_path: Path, loop: asyncio.AbstractEventLoop, ingest_sql: Sql, owner: Owner
) -> Iterator[Pipeline]:
    yield Pipeline(tmp_path, loop, ingest_sql)


@pytest.fixture(autouse=True)
def _uploaders(owner: Owner) -> None:
    """city_a, city_b and the administrator may upload (the reset takes it away again)."""
    for username in ("city_a", "city_b", "admin"):
        make_uploader(owner, username)


def make_uploader(owner: Owner, username: str) -> None:
    owner.run(
        ("app.user_roles",),
        "INSERT INTO app.user_roles (user_id, role_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
        user_id(username),
        role_id("contract_uploader"),
    )


def content(name: str) -> bytes:
    """The hash of a file that exists nowhere: enough where no loader runs."""
    return hashlib.sha256(f"p23:{name}".encode()).digest()


def submit(
    app_sql: Sql,
    username: str,
    kind: str,
    digest: bytes,
    *,
    city: UUID | None = None,
    contract: UUID | None = None,
    size: int = 1000,
    showroom: str | None = None,
    upload: UUID | None = None,
) -> tuple[UUID, str]:
    upload = upload or uuid4()
    code: str = app_sql.call(
        user_id(username), SUBMIT, upload, kind, city, contract, digest, size, showroom
    )
    return upload, code


def new_upload(app_sql: Sql, digest: bytes, username: str = "city_a") -> UUID:
    upload, code = submit(app_sql, username, "new", digest, city=RIYADH)
    assert code == "ok"
    return upload


def version_upload(app_sql: Sql, digest: bytes, username: str = "city_a") -> UUID:
    upload, code = submit(app_sql, username, "version", digest, contract=TARGET)
    assert code == "ok"
    return upload


def store(mover_sql: Sql, upload: UUID, scan: str = "ok") -> str:
    with mover_sql.transaction(commit=True):
        return str(
            mover_sql.fetchval("SELECT ingest.store_upload($1, $2, $3)", upload, scan, SCANNER)
        )


def mover_reject(mover_sql: Sql, upload: UUID, reason: str, detail: str | None = None) -> str:
    with mover_sql.transaction(commit=True):
        return str(
            mover_sql.fetchval("SELECT ingest.reject_upload($1, $2, $3)", upload, reason, detail)
        )


def own(app_sql: Sql, username: str, upload: UUID) -> dict[str, Any] | None:
    with app_sql.transaction(user_id(username)):
        row = app_sql.fetchrow("SELECT * FROM authz.get_upload($1)", upload)
    return None if row is None else dict(row)


def state(app_sql: Sql, username: str, upload: UUID) -> tuple[str, str | None]:
    row = own(app_sql, username, upload)
    assert row is not None
    return row["state"], row["reason_code"]


def decision(app_sql: Sql, username: str, upload: UUID) -> dict[str, Any] | None:
    with app_sql.transaction(user_id(username)):
        row = app_sql.fetchrow("SELECT * FROM authz.get_upload_decision($1)", upload)
    return None if row is None else dict(row)


def waiting(app_sql: Sql, username: str = "admin") -> list[UUID]:
    with app_sql.transaction(user_id(username)):
        rows = app_sql.fetch(
            "SELECT id FROM authz.list_upload_decisions('awaiting_confirmation', 50, NULL, NULL)"
        )
    return [row["id"] for row in rows]


def upload_row(owner: Owner, upload: UUID) -> dict[str, Any]:
    (row,) = owner.run(UPLOADS, "SELECT * FROM app.uploads WHERE id = $1", upload)
    return dict(row)


def versions(owner: Owner, contract: UUID) -> list[tuple[int, bool, bool, bool]]:
    """(version, is current, waits for a decision, was rejected) of a contract's documents."""
    rows = owner.run(
        DOCUMENTS,
        "SELECT version, is_current, awaiting_decision, rejected_at IS NOT NULL AS rejected "
        "FROM app.contract_documents WHERE contract_id = $1 ORDER BY version",
        contract,
    )
    return [tuple(row.values()) for row in rows]


def in_store(pipeline: Pipeline, path: Path) -> bytes:
    """The file in the store under its hash, as the mover leaves it."""
    return register.store(path, pipeline.store)


def no_pdf(pipeline: Pipeline, tmp_path: Path, name: str = "bad") -> bytes:
    path = tmp_path / f"{name}.pdf"
    path.write_bytes(b"%PDF-1.7\n" + name.encode() + b" is not a document\n")
    return in_store(pipeline, path)


def loaded_version(
    app_sql: Sql, mover_sql: Sql, pipeline: Pipeline, path: Path = TEXT_2, username: str = "city_a"
) -> UUID:
    """An uploaded version of SYN-0003, stored and loaded: it waits for the administrator."""
    upload = version_upload(app_sql, in_store(pipeline, path), username)
    assert store(mover_sql, upload) == "stored"
    assert pipeline.run() == ["succeeded"]
    assert state(app_sql, username, upload) == ("awaiting_confirmation", None)
    return upload


def audit_of(owner: Owner, marker: int, action: str) -> list[dict[str, Any]]:
    return [row for row in owner.audit_since(marker) if row["action"] == action]


# ------------------------------------------------------------------ who may upload, and where
@pytest.mark.parametrize("username", ["nocity", "reader", "inactive"])
def test_without_the_right_to_upload_everything_is_denied_and_audited(
    app_sql: Sql, owner: Owner, username: str
) -> None:
    marker = owner.audit_marker()
    assert str(app_sql.call(user_id(username), ADMISSION, 1000, None)).startswith("denied:")
    _, code = submit(app_sql, username, "new", content("a"), city=RIYADH)
    assert code.startswith("denied:")
    with app_sql.transaction(user_id(username)):
        assert app_sql.fetch("SELECT * FROM authz.list_uploads(20, NULL, NULL)") == []
    assert owner.run(UPLOADS, "SELECT 1 FROM app.uploads") == []
    assert [row["outcome"] for row in audit_of(owner, marker, "upload.submit")] == ["denied"] * 2


def test_no_user_context_is_denied(app_sql: Sql) -> None:
    assert app_sql.call(None, ADMISSION, 1000, None) == "denied:no_actor"
    assert (
        app_sql.call(None, SUBMIT, uuid4(), "new", RIYADH, None, content("a"), 1000, None)
        == "denied:no_actor"
    )


_INVALID: Final[tuple[dict[str, Any], ...]] = (
    {"kind": "other", "city": RIYADH},
    {"kind": "new"},  # a new contract names its city
    {"kind": "new", "city": RIYADH, "contract": TARGET},
    {"kind": "version"},  # a version names its contract
    {"kind": "version", "contract": TARGET, "city": RIYADH},
    {"kind": "renewal", "city": RIYADH},
    {"kind": "new", "city": RIYADH, "size": 0},
    {"kind": "new", "city": RIYADH, "size": 20971521},
    {"kind": "new", "city": RIYADH, "digest": b"short"},
)


@pytest.mark.parametrize("arguments", _INVALID)
def test_submit_refuses_values_of_the_wrong_form(
    app_sql: Sql, owner: Owner, arguments: dict[str, Any]
) -> None:
    values = {"digest": content("a"), **arguments}
    _, code = submit(app_sql, "city_a", values.pop("kind"), values.pop("digest"), **values)
    assert code == "rejected:invalid_argument"
    assert owner.run(UPLOADS, "SELECT 1 FROM app.uploads") == []


def test_the_upload_id_cannot_be_used_twice(app_sql: Sql) -> None:
    upload = new_upload(app_sql, content("a"))
    _, code = submit(app_sql, "city_a", "new", content("b"), city=RIYADH, upload=upload)
    assert code == "rejected:invalid_argument"


def test_a_city_user_uploads_into_their_own_cities_only(app_sql: Sql, owner: Owner) -> None:
    owner.run(
        ("app.cities",), "UPDATE app.cities SET is_active = false WHERE id = $1", city_id("JEDDAH")
    )
    for city in (city_id("DAMMAM"), city_id("JEDDAH"), UNASSIGNED_CITY_ID, uuid4()):
        # Another city, a city that was switched off, the reserved city, no city: one answer.
        _, code = submit(app_sql, "city_a", "new", content("a"), city=city)
        assert code == "rejected:not_found"
    upload, code = submit(app_sql, "city_a", "new", content("a"), city=RIYADH, showroom="معرض")
    assert code == "ok"
    row = upload_row(owner, upload)
    assert (row["status"], row["city_id"], row["uploaded_by"], row["showroom_suggested"]) == (
        "received",
        RIYADH,
        user_id("city_a"),
        "معرض",
    )


def test_a_target_must_be_a_confirmed_live_contract_in_the_callers_cities(app_sql: Sql) -> None:
    for kind in ("version", "renewal"):
        for target in (
            contract_id("SYN-0006"),  # Dammam
            contract_id("SYN-0009"),  # waits for its city and number
            contract_id("SYN-0010"),  # archived
            uuid4(),
        ):
            _, code = submit(app_sql, "city_a", kind, content(kind), contract=target)
            assert code == "rejected:not_found"
        _, code = submit(app_sql, "city_a", kind, content(kind), contract=TARGET)
        assert code == "ok"


def test_read_all_alone_widens_nothing_and_assign_city_does(app_sql: Sql, owner: Owner) -> None:
    # OPEN-31. reader holds contract:read_all and has no city of their own.
    make_uploader(owner, "reader")
    _, code = submit(app_sql, "reader", "new", content("a"), city=RIYADH)
    assert code == "rejected:not_found"
    _, code = submit(app_sql, "reader", "version", content("a"), contract=TARGET)
    assert code == "rejected:not_found"
    # The administrator (contract:assign_city) has no city either.
    _, code = submit(app_sql, "admin", "new", content("b"), city=city_id("DAMMAM"))
    assert code == "ok"
    _, code = submit(app_sql, "admin", "version", content("c"), contract=contract_id("SYN-0006"))
    assert code == "ok"
    _, code = submit(app_sql, "admin", "new", content("d"), city=UNASSIGNED_CITY_ID)
    assert code == "rejected:not_found"
    _, code = submit(app_sql, "admin", "version", content("e"), contract=contract_id("SYN-0009"))
    assert code == "rejected:not_found"


# ------------------------------------------------------------------ what a user sees
def test_a_user_sees_their_own_uploads_only_whatever_else_they_may_read(
    app_sql: Sql, owner: Owner
) -> None:
    mine = new_upload(app_sql, content("a"), "city_a")
    theirs = new_upload(app_sql, content("b"), "admin")
    # The administrator holds contract:read_all, contract:read_details and contract:assign_city.
    for username, visible in (("city_a", [mine]), ("admin", [theirs]), ("reader", [])):
        with app_sql.transaction(user_id(username)):
            rows = app_sql.fetch("SELECT id FROM authz.list_uploads(20, NULL, NULL)")
            assert [r["id"] for r in rows] == visible
    with app_sql.transaction():
        assert app_sql.fetch("SELECT id FROM authz.list_uploads(20, NULL, NULL)") == []
    # Missing and someone else's: the same nothing.
    assert own(app_sql, "city_a", theirs) is None
    assert own(app_sql, "city_a", uuid4()) is None
    assert own(app_sql, "city_a", mine) is not None
    # Without the right to upload a user's own earlier uploads are not shown either.
    owner.run(
        ("app.user_roles",),
        "DELETE FROM app.user_roles WHERE user_id = $1 AND role_id = $2",
        user_id("city_a"),
        role_id("contract_uploader"),
    )
    assert own(app_sql, "city_a", mine) is None


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO app.uploads (id, uploaded_by, kind, city_id, content_sha256, byte_size) "
        "SELECT gen_random_uuid(), uploaded_by, kind, city_id, content_sha256, byte_size "
        "FROM app.uploads",
        "UPDATE app.uploads SET status = 'stored' WHERE true",
        "DELETE FROM app.uploads WHERE true",
        # Not even its own rows: the table is read through the functions only.
        "SELECT id FROM app.uploads",
        "SELECT * FROM authz._upload_state(gen_random_uuid())",
        "SELECT * FROM authz._own_uploads(NULL, 10, NULL, NULL)",
        "SELECT * FROM authz._upload_decisions(NULL)",
        "SELECT * FROM ingest.received_uploads()",
        "SELECT ingest.store_upload(gen_random_uuid(), 'ok', NULL)",
        "SELECT ingest.reject_upload(gen_random_uuid(), 'malware', NULL)",
    ],
)
def test_the_runtime_role_writes_uploads_through_the_functions_only(
    app_sql: Sql, statement: str
) -> None:
    new_upload(app_sql, content("a"))
    error = app_sql.error(user_id("city_a"), statement)
    assert isinstance(error, asyncpg.InsufficientPrivilegeError)


def test_the_item_tells_a_target_and_a_contract_only_while_the_caller_can_read_them(
    app_sql: Sql, owner: Owner
) -> None:
    upload = version_upload(app_sql, content("a"))
    row = own(app_sql, "city_a", upload)
    assert row is not None
    assert (row["kind"], row["state"], row["city_code"]) == ("version", "queued", "RIYADH")
    assert row["target_contract_number"] == "SYN-0003"
    assert row["contract_id"] is None
    owner.run(
        ("app.user_cities",),
        "DELETE FROM app.user_cities WHERE user_id = $1 AND city_id = $2",
        user_id("city_a"),
        RIYADH,
    )
    row = own(app_sql, "city_a", upload)
    assert row is not None
    assert row["target_contract_number"] is None


# ------------------------------------------------------------------ limits
def _rows(
    owner: Owner,
    username: str,
    count: int,
    *,
    reason: str | None = None,
    age: datetime.timedelta = datetime.timedelta(0),
) -> None:
    """Upload rows of a user: received, or rejected with ``reason``; created ``age`` ago."""
    owner.run(
        UPLOADS,
        "INSERT INTO app.uploads (id, uploaded_by, kind, city_id, content_sha256, byte_size, "
        "status, reason_code, rejected_at, created_at) "
        "SELECT gen_random_uuid(), $1, 'new', $2, sha256(n::text::bytea), 1000, "
        "CASE WHEN $4::text IS NULL THEN 'received' ELSE 'rejected' END, $4, "
        "CASE WHEN $4::text IS NOT NULL THEN now() END, now() - $5::interval "
        "FROM generate_series(1, $3) n",
        user_id(username),
        RIYADH,
        count,
        reason,
        age,
    )


def _limit(app_sql: Sql, owner: Owner, username: str = "city_a", size: int = 1000) -> str | None:
    """The limit that refuses an upload now (from the audit row), or None when it passes."""
    marker = owner.audit_marker()
    code = app_sql.call(user_id(username), ADMISSION, size, None)
    if code == "ok":
        assert audit_of(owner, marker, "upload.submit") == []
        return None
    assert code == "rejected:upload_limit"
    (row,) = audit_of(owner, marker, "upload.submit")
    assert (row["outcome"], row["reason_code"]) == ("rejected", "upload_limit")
    return str(row["detail"]["limit"])


def test_thirty_uploads_a_day_and_one_told_to_upload_again_does_not_count(
    app_sql: Sql, owner: Owner
) -> None:
    _rows(owner, "city_a", 29, reason="damaged")
    _rows(owner, "city_a", 5, reason="upload_again")
    assert _limit(app_sql, owner) is None
    _rows(owner, "city_a", 1, reason="damaged")
    assert _limit(app_sql, owner) == "daily"
    assert _limit(app_sql, owner, "city_b") is None  # a limit of the user
    _, code = submit(app_sql, "city_a", "new", content("a"), city=RIYADH)
    assert code == "rejected:upload_limit"
    owner.run(UPLOADS, "UPDATE app.uploads SET created_at = now() - interval '25 hours' WHERE true")
    assert _limit(app_sql, owner) is None


def test_the_quarantine_the_unfinished_uploads_and_the_scan_backlog_are_limits_of_everyone(
    app_sql: Sql, owner: Owner
) -> None:
    _rows(owner, "city_b", 29)
    assert _limit(app_sql, owner) is None
    assert _limit(app_sql, owner, size=2147483648 - 29000 + 1) == "quarantine"
    _rows(owner, "city_b", 1)
    assert _limit(app_sql, owner) == "unfinished"
    owner.run(UPLOADS, "DELETE FROM app.uploads WHERE true")
    _rows(owner, "city_b", 1, age=datetime.timedelta(minutes=31))
    assert _limit(app_sql, owner) == "scan_backlog"


def test_a_refusal_of_the_api_process_is_audited_with_its_name(app_sql: Sql, owner: Owner) -> None:
    for local in ("disk_space", "in_flight"):
        marker = owner.audit_marker()
        assert app_sql.call(user_id("city_a"), ADMISSION, 1000, local) == "rejected:upload_limit"
        (row,) = audit_of(owner, marker, "upload.submit")
        assert row["detail"] == {"limit": local}
    assert app_sql.call(user_id("city_a"), ADMISSION, 1000, "x") == "rejected:invalid_argument"


# ------------------------------------------------------------------ the mover
_MOVER_DENIED: Final = (
    "SELECT count(*) FROM app.uploads",
    "SELECT count(*) FROM app.contracts",
    "SELECT count(*) FROM app.contract_documents",
    "SELECT count(*) FROM app.ingestion_jobs",
    "SELECT count(*) FROM app.audit_log",
    "SELECT count(*) FROM app.users",
    "SELECT count(*) FROM app.cities",
    "SELECT count(*) FROM app.contract_pages",
    "SELECT count(*) FROM app.page_images",
    "SELECT count(*) FROM app.contract_chunks",
    "UPDATE app.uploads SET status = 'stored' WHERE true",
    "DELETE FROM app.uploads WHERE true",
    "SELECT authz.submit_upload(gen_random_uuid(), 'new', NULL, NULL, NULL, 1, NULL)",
    "SELECT authz.upload_admission(1, NULL)",
    "SELECT authz.accept_upload(gen_random_uuid(), 1)",
    "SELECT authz.reject_upload(gen_random_uuid(), 'other')",
    "SELECT * FROM authz.list_uploads(10, NULL, NULL)",
    "SELECT ingest._upload_audit('upload.scan', 'ok', NULL, NULL, NULL)",
    "SELECT ingest.enqueue_document('a', 'b', 'c', now(), 'd', sha256('e'))",
    "SELECT app.upload_reason('a0_encrypted')",
    "CREATE TABLE public.t (a integer)",
    "SET ROLE lease_ingest_definer",
)


@pytest.mark.parametrize("statement", _MOVER_DENIED)
def test_the_mover_can_do_nothing_but_call_its_three_functions(
    mover_sql: Sql, app_sql: Sql, statement: str
) -> None:
    new_upload(app_sql, content("a"))
    error = mover_sql.error(None, statement)
    assert isinstance(error, asyncpg.InsufficientPrivilegeError), error


def test_the_mover_reads_the_received_uploads_and_nothing_about_who_or_where(
    mover_sql: Sql, app_sql: Sql
) -> None:
    upload = new_upload(app_sql, content("a"))
    done = new_upload(app_sql, content("b"))
    assert mover_reject(mover_sql, done, "upload_again") == "ok"
    with mover_sql.transaction():
        rows = [dict(row) for row in mover_sql.fetch("SELECT * FROM ingest.received_uploads()")]
    assert [set(row) for row in rows] == [{"id", "content_sha256", "byte_size", "created_at"}]
    assert (rows[0]["id"], bytes(rows[0]["content_sha256"])) == (upload, content("a"))
    # A user context set by the mover changes nothing.
    with mover_sql.transaction(user_id("admin")):
        assert len(mover_sql.fetch("SELECT * FROM ingest.received_uploads()")) == 1


def test_the_mover_rejects_a_received_upload_once_and_the_audit_row_names_no_user(
    mover_sql: Sql, app_sql: Sql, owner: Owner
) -> None:
    upload = new_upload(app_sql, content("a"))
    marker = owner.audit_marker()
    assert mover_reject(mover_sql, upload, "infected") == "rejected:invalid_argument"
    assert (
        mover_reject(mover_sql, upload, "malware", "no good; DROP") == "rejected:invalid_argument"
    )
    assert mover_reject(mover_sql, upload, "malware", "Eicar-Signature") == "ok"
    assert mover_reject(mover_sql, upload, "malware", "Eicar-Signature") == "rejected:not_received"
    assert store(mover_sql, upload) == "rejected:not_received"
    assert state(app_sql, "city_a", upload) == ("rejected", "malware")
    rows = audit_of(owner, marker, "upload.scan")
    assert {row["actor_user_id"] for row in rows} == {None}
    assert [(row["outcome"], row["reason_code"]) for row in rows] == [
        ("rejected", "invalid_argument"),
        ("rejected", "invalid_argument"),
        ("rejected", "malware"),
        ("rejected", "not_received"),
        ("rejected", "not_received"),
    ]
    assert rows[2]["detail"] == {"scanner_code": "Eicar-Signature"}


def test_storing_makes_the_document_and_one_job_of_the_uploader(
    mover_sql: Sql, app_sql: Sql, owner: Owner
) -> None:
    upload = new_upload(app_sql, content("a"))
    marker = owner.audit_marker()
    assert store(mover_sql, upload, "wrong") == "rejected:invalid_argument"
    assert store(mover_sql, upload, "skipped") == "stored"
    assert store(mover_sql, upload) == "rejected:not_received"
    row = upload_row(owner, upload)
    assert row["status"] == "stored"
    (document,) = owner.run(
        ("app.contract_documents", "app.contracts"),
        "SELECT d.version, d.is_current, d.awaiting_decision, d.source_item_id, d.city_id, "
        "c.contract_number, c.number_confirmed_at, c.archived FROM app.contract_documents d "
        "JOIN app.contracts c ON c.id = d.contract_id WHERE d.id = $1 AND c.id = $2",
        row["document_id"],
        row["contract_id"],
    )
    # A new contract waits in the reserved city like a file that sync brought.
    assert dict(document) == {
        "version": 1,
        "is_current": False,
        "awaiting_decision": False,
        "source_item_id": f"upload:{upload}",
        "city_id": UNASSIGNED_CITY_ID,
        "contract_number": "DOC-" + upload.hex[:16].upper(),
        "number_confirmed_at": None,
        "archived": False,
    }
    jobs = owner.run(
        JOBS,
        "SELECT id, kind, status, submitted_by FROM app.ingestion_jobs WHERE document_id = $1",
        row["document_id"],
    )
    assert [tuple(job.values()) for job in jobs] == [
        (row["job_id"], "upload", "queued", user_id("city_a"))
    ]
    assert state(app_sql, "city_a", upload) == ("queued", None)
    scans = audit_of(owner, marker, "upload.scan")
    # A scan that was skipped is told apart from one that ran.
    assert [(r["outcome"], r["reason_code"]) for r in scans][1] == ("ok", "skipped")
    assert scans[1]["detail"] == {"scanner": SCANNER}


# ------------------------------------------------------------------ duplicates (design 2.4)
def test_the_callers_own_earlier_upload_that_is_not_rejected_is_answered(
    mover_sql: Sql, app_sql: Sql, owner: Owner
) -> None:
    first = new_upload(app_sql, content("a"))
    marker = owner.audit_marker()
    assert submit(app_sql, "city_a", "new", content("a"), city=RIYADH)[1] == f"existing:{first}"
    # Another city of the same user is still the same file, kind and target (none).
    again = submit(app_sql, "city_a", "new", content("a"), city=city_id("JEDDAH"))[1]
    assert again == f"existing:{first}"
    assert store(mover_sql, first) == "stored"
    assert submit(app_sql, "city_a", "new", content("a"), city=RIYADH)[1] == f"existing:{first}"
    assert len(owner.run(UPLOADS, "SELECT 1 FROM app.uploads")) == 1
    rows = audit_of(owner, marker, "upload.submit")
    assert {(r["outcome"], r["reason_code"], r["target_id"]) for r in rows} == {
        ("ok", "existing", str(first))
    }


def test_another_kind_target_or_user_is_decided_when_the_file_is_stored(
    mover_sql: Sql, app_sql: Sql, owner: Owner
) -> None:
    first = new_upload(app_sql, content("a"))
    other_kind, code = submit(app_sql, "city_a", "version", content("a"), contract=TARGET)
    assert code == "ok"
    other_user, code = submit(app_sql, "admin", "new", content("a"), city=RIYADH)
    assert code == "ok"
    assert store(mover_sql, other_user) == "stored"  # whichever the mover takes first
    marker = owner.audit_marker()
    assert store(mover_sql, first) == "duplicate"
    assert store(mover_sql, other_kind) == "duplicate"
    for username, upload in (("city_a", first), ("city_a", other_kind)):
        row = own(app_sql, username, upload)
        assert row is not None
        # 'duplicate' names neither the contract nor the user.
        assert (row["state"], row["reason_code"], row["contract_id"]) == (
            "rejected",
            "duplicate",
            None,
        )
    assert {r["detail"] for r in audit_of(owner, marker, "upload.store")} == {None}
    # An upload rejected as a duplicate never counts: the user may send the file again.
    assert submit(app_sql, "city_a", "new", content("a"), city=RIYADH)[1] == "ok"


def test_the_file_of_a_document_that_was_not_rejected_is_a_duplicate_archived_or_not(
    mover_sql: Sql, app_sql: Sql, owner: Owner
) -> None:
    for number in ("SYN-0003", "SYN-0010"):  # live, archived
        (row,) = owner.run(
            DOCUMENTS,
            "SELECT content_sha256 FROM app.contract_documents WHERE id = $1",
            document_id(number),
        )
        upload = new_upload(app_sql, bytes(row["content_sha256"]))
        assert store(mover_sql, upload) == "duplicate"
        assert state(app_sql, "city_a", upload) == ("rejected", "duplicate")


def test_an_upload_the_mover_told_to_send_again_never_counts(mover_sql: Sql, app_sql: Sql) -> None:
    first = new_upload(app_sql, content("a"))
    assert mover_reject(mover_sql, first, "upload_again") == "ok"
    second, code = submit(app_sql, "city_a", "new", content("a"), city=RIYADH)
    assert (code, second != first) == ("ok", True)
    assert store(mover_sql, second) == "stored"


def test_a_file_that_failed_for_itself_counts_for_seven_days_and_blocks_nobody_else(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline, tmp_path: Path
) -> None:
    digest = no_pdf(pipeline, tmp_path)
    first = new_upload(app_sql, digest)
    assert store(mover_sql, first) == "stored"
    (outcome,) = pipeline.run()
    assert outcome.startswith("failed")
    assert state(app_sql, "city_a", first) == ("rejected", "damaged")
    # The same user is shown why at once, without a second job.
    assert submit(app_sql, "city_a", "new", digest, city=RIYADH)[1] == f"existing:{first}"
    # Another user's failed upload is not theirs to see and does not block them.
    theirs, code = submit(app_sql, "city_b", "new", digest, city=city_id("DAMMAM"))
    assert code == "ok"
    assert store(mover_sql, theirs) == "stored"
    old = upload_row(owner, first)
    (document,) = owner.run(
        DOCUMENTS,
        "SELECT rejected_at IS NOT NULL AS rejected, rejected_by, is_current, awaiting_decision "
        "FROM app.contract_documents WHERE id = $1",
        old["document_id"],
    )
    # Marked by the system (no actor): its bytes are free, and it can never become current.
    assert tuple(document.values()) == (True, None, False, False)
    assert state(app_sql, "city_a", first) == ("rejected", "damaged")
    assert state(app_sql, "city_b", theirs) == ("queued", None)


def test_after_seven_days_the_same_user_may_try_the_same_file_again(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline, tmp_path: Path
) -> None:
    digest = no_pdf(pipeline, tmp_path)
    first = version_upload(app_sql, digest)
    assert store(mover_sql, first) == "stored"
    pipeline.run()
    assert state(app_sql, "city_a", first) == ("rejected", "damaged")
    assert versions(owner, TARGET) == [(1, True, False, False), (2, False, True, False)]
    owner.run(
        JOBS,
        "UPDATE app.ingestion_jobs SET updated_at = now() - interval '6 days 23 hours' "
        "WHERE id = $1",
        upload_row(owner, first)["job_id"],
    )
    assert submit(app_sql, "city_a", "version", digest, contract=TARGET)[1] == f"existing:{first}"
    owner.run(
        JOBS,
        "UPDATE app.ingestion_jobs SET updated_at = now() - interval '7 days 1 hour' WHERE id = $1",
        upload_row(owner, first)["job_id"],
    )
    second, code = submit(app_sql, "city_a", "version", digest, contract=TARGET)
    assert code == "ok"
    assert store(mover_sql, second) == "stored"
    # The failed version does not wait any more; the new one took the next number.
    assert versions(owner, TARGET) == [
        (1, True, False, False),
        (2, False, False, True),
        (3, False, True, False),
    ]


def test_the_current_version_is_never_rejected_by_the_system_when_its_bytes_come_again(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline
) -> None:
    """A version that loaded, was accepted, and whose later reprocess failed for the file
    itself stays the current version. The same bytes from someone else are a duplicate of it;
    the lazy rejection of 2.4 is for documents that never counted."""
    digest = in_store(pipeline, TEXT_2)
    upload = loaded_version(app_sql, mover_sql, pipeline)
    assert app_sql.call(user_id("admin"), ACCEPT, upload, 1) == "ok"
    document = upload_row(owner, upload)["document_id"]
    assert versions(owner, TARGET) == [(1, False, False, False), (2, True, False, False)]
    owner.run(
        JOBS,
        "UPDATE app.ingestion_jobs SET status = 'failed', last_error_class = 'a0_unreadable' "
        "WHERE document_id = $1",
        document,
    )
    theirs, code = submit(app_sql, "city_b", "new", digest, city=city_id("DAMMAM"))
    assert code == "ok"
    assert store(mover_sql, theirs) == "duplicate"
    assert versions(owner, TARGET) == [(1, False, False, False), (2, True, False, False)]


def test_a_failure_that_is_not_the_files_fault_keeps_the_file_and_counts(
    mover_sql: Sql, app_sql: Sql, pipeline: Pipeline
) -> None:
    digest = content("never stored")  # the loader finds no such file in the store
    first = new_upload(app_sql, digest)
    assert store(mover_sql, first) == "stored"
    (outcome,) = pipeline.run()
    assert outcome.startswith("failed")
    assert state(app_sql, "city_a", first) == ("rejected", "try_again_later")
    assert submit(app_sql, "city_a", "new", digest, city=RIYADH)[1] == f"existing:{first}"
    theirs, code = submit(app_sql, "city_b", "new", digest, city=city_id("DAMMAM"))
    assert code == "ok"
    assert store(mover_sql, theirs) == "duplicate"


def test_a_reprocess_takes_a_version_whose_last_run_failed_and_else_the_current_one(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline
) -> None:
    reprocess = "SELECT authz.request_reprocess($1, 'other')"
    queued = (
        "SELECT document_id FROM app.ingestion_jobs WHERE contract_id = $1 AND status = 'queued'"
    )
    digest = in_store(pipeline, TEXT_2)
    stored = pipeline.store / f"{digest.hex()}.pdf"
    data = stored.read_bytes()
    stored.unlink()  # the loader finds no file: not the file's fault
    upload = version_upload(app_sql, digest)
    assert store(mover_sql, upload) == "stored"
    (outcome,) = pipeline.run()
    assert outcome.startswith("failed")
    assert state(app_sql, "city_a", upload) == ("rejected", "try_again_later")
    failed = upload_row(owner, upload)["document_id"]
    # The repair of that version: it is the one processed again, and only once.
    stored.write_bytes(data)
    assert app_sql.call(user_id("admin"), reprocess, TARGET) == "ok"
    (job,) = owner.run(JOBS, queued, TARGET)
    assert job["document_id"] == failed
    assert app_sql.call(user_id("admin"), reprocess, TARGET) == "rejected:no_change"
    assert pipeline.run() == ["succeeded"]
    # Loaded now, it waits for the decision like any uploaded version: not current.
    assert state(app_sql, "city_a", upload) == ("awaiting_confirmation", None)
    assert versions(owner, TARGET) == [(1, True, False, False), (2, False, True, False)]
    # Its last job did not fail any more: the contract's current version is taken.
    assert app_sql.call(user_id("admin"), reprocess, TARGET) == "ok"
    (job,) = owner.run(JOBS, queued, TARGET)
    assert job["document_id"] == document_id("SYN-0003")


@pytest.mark.parametrize(
    ("error_class", "reason"),
    [
        ("a0_encrypted", "encrypted"),
        ("a0_page_limit", "too_many_pages"),
        ("a1_page_limit", "too_many_pages"),
        ("a0_file_too_large", "too_large"),
        ("input_too_large", "too_large"),
        ("a1_page_image_too_large", "page_image_too_large"),
        ("a2_ocr_failed", "no_readable_text"),
        ("a2_ocr_text_too_long", "no_readable_text"),
        ("no_searchable_text", "no_readable_text"),
        ("a0_unreadable", "damaged"),
        ("a1_unreadable", "damaged"),
        ("a0_javascript", "damaged"),
        ("a0_embedded_files", "damaged"),
        ("a0_failed", "damaged"),
        ("a1_failed", "damaged"),
        ("a2_failed", "damaged"),
        ("invalid_stage_a_output", "damaged"),
        # Not the file's fault: the user is told to wait, never why.
        ("a0_timeout", "try_again_later"),
        ("a1_crashed", "try_again_later"),
        ("a2_no_a1_result", "try_again_later"),
        # F-144: an OCR call that failed says nothing about the page.
        ("a2_ocr_unavailable", "try_again_later"),
        ("a2_ocr_error", "try_again_later"),
        ("a2_timeout", "try_again_later"),
        ("a2_crashed", "try_again_later"),
        ("stored_file_missing", "try_again_later"),
        ("stage_a_timeout", "try_again_later"),
        ("integrity_mismatch", "try_again_later"),
        ("lease_lost", "try_again_later"),
        ("contract_not_reachable", "try_again_later"),
        ("load_failed", "try_again_later"),
        ("embedder_unavailable", "try_again_later"),
        ("something_new", "try_again_later"),
    ],
)
def test_every_error_class_of_a_job_becomes_a_code_of_the_closed_list(
    mover_sql: Sql, app_sql: Sql, owner: Owner, error_class: str, reason: str
) -> None:
    upload = new_upload(app_sql, content("a"))
    assert store(mover_sql, upload) == "stored"
    owner.run(
        JOBS,
        "UPDATE app.ingestion_jobs SET status = 'failed', attempts = 1, last_error_class = $2 "
        "WHERE id = $1",
        upload_row(owner, upload)["job_id"],
        error_class,
    )
    assert state(app_sql, "city_a", upload) == ("rejected", reason)


def test_a_job_that_is_taken_is_processing(mover_sql: Sql, app_sql: Sql, owner: Owner) -> None:
    upload = new_upload(app_sql, content("a"))
    assert state(app_sql, "city_a", upload) == ("queued", None)
    assert store(mover_sql, upload) == "stored"
    assert state(app_sql, "city_a", upload) == ("queued", None)
    owner.run(
        JOBS,
        "UPDATE app.ingestion_jobs SET status = 'running', attempts = 1, claimed_by = 'test', "
        "lease_expires_at = now() + interval '1 minute' WHERE id = $1",
        upload_row(owner, upload)["job_id"],
    )
    assert state(app_sql, "city_a", upload) == ("processing", None)


# ------------------------------------------------------------------ a new contract
def test_a_new_contract_is_confirmed_by_the_existing_path_and_rejected_by_the_new_one(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline
) -> None:
    upload = new_upload(app_sql, in_store(pipeline, TEXT_1))
    assert store(mover_sql, upload) == "stored"
    assert pipeline.run() == ["succeeded"]
    row = upload_row(owner, upload)
    contract = row["contract_id"]
    assert versions(owner, contract) == [(1, True, False, False)]
    assert state(app_sql, "city_a", upload) == ("awaiting_confirmation", None)
    assert waiting(app_sql) == [upload]
    item = decision(app_sql, "admin", upload)
    assert item is not None
    assert (item["kind"], item["uploader_id"], item["city_code"], item["has_page_images"]) == (
        "new",
        user_id("city_a"),
        "RIYADH",
        True,
    )
    assert (item["contract_id"], item["document_id"], item["current_version"]) == (
        contract,
        row["document_id"],
        None,
    )
    # accept is for versions; a new contract is confirmed with its number (P-15).
    assert app_sql.call(user_id("admin"), ACCEPT, upload, 0) == "rejected:not_found"
    number = truth(TEXT_1)["contract_number"]
    confirmed = app_sql.call(
        user_id("admin"), "SELECT authz.confirm_contract($1, $2, $3)", contract, RIYADH, number
    )
    assert confirmed == "ok"
    mine = own(app_sql, "city_a", upload)
    assert mine is not None
    assert (mine["state"], mine["contract_id"]) == ("confirmed", contract)
    assert waiting(app_sql) == []
    assert app_sql.call(user_id("admin"), REJECT, upload, "other") == "rejected:not_waiting"


def test_rejecting_a_new_contract_archives_it_and_frees_its_bytes(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline, fetch_sql: Sql
) -> None:
    digest = in_store(pipeline, TEXT_1)
    upload = new_upload(app_sql, digest)
    assert store(mover_sql, upload) == "stored"
    assert pipeline.run() == ["succeeded"]
    contract = upload_row(owner, upload)["contract_id"]
    marker = owner.audit_marker()
    assert app_sql.call(user_id("admin"), REJECT, upload, "nonsense") == "rejected:invalid_argument"
    assert app_sql.call(user_id("admin"), REJECT, uuid4(), "other") == "rejected:not_found"
    assert app_sql.call(user_id("city_a"), REJECT, upload, "other") == "denied:permission"
    assert app_sql.call(user_id("admin"), REJECT, upload, "wrong_kind") == "ok"
    assert app_sql.call(user_id("admin"), REJECT, upload, "wrong_kind") == "rejected:not_waiting"
    # The current mark is taken off; the contract is archived; nothing is deleted.
    assert versions(owner, contract) == [(1, False, False, True)]
    (row,) = owner.run(
        ("app.contracts", "app.contract_documents"),
        "SELECT c.archived, c.archived_by, d.rejected_by, d.archived AS document_archived "
        "FROM app.contracts c JOIN app.contract_documents d ON d.contract_id = c.id "
        "WHERE c.id = $1",
        contract,
    )
    assert tuple(row.values()) == (True, user_id("admin"), user_id("admin"), True)
    assert state(app_sql, "city_a", upload) == ("rejected", "rejected_by_admin")
    (audit,) = [r for r in audit_of(owner, marker, "upload.reject") if r["outcome"] == "ok"]
    assert (audit["reason_code"], audit["target_id"]) == ("wrong_kind", str(upload))
    assert audit["detail"] == {"contract_id": str(contract), "archived": True, "own_upload": False}
    item = decision(app_sql, "admin", upload)
    assert item is not None
    assert (item["state"], item["decision_reason"], item["decided_by"], item["undecided"]) == (
        "rejected",
        "wrong_kind",
        user_id("admin"),
        False,
    )
    # The same bytes again: as a version this time, and the sync path may bring them too.
    again, code = submit(app_sql, "city_a", "version", digest, contract=TARGET)
    assert code == "ok"
    assert store(mover_sql, again) == "stored"
    assert app_sql.call(user_id("admin"), REJECT, again, "other") == "rejected:not_waiting"
    assert pipeline.run() == ["succeeded"]
    assert app_sql.call(user_id("admin"), REJECT, again, "other") == "ok"
    assert enqueue(fetch_sql, "test:after-rejection", digest) == "new_contract"
    third = new_upload(app_sql, digest)
    assert store(mover_sql, third) == "duplicate"


# ------------------------------------------------------------------ a version waits
def _pending(client: Any) -> bool:
    return bool(_detail(client, TARGET)["newer_version_pending"])


def test_an_uploaded_version_is_never_current_before_it_is_accepted(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline, client: Any
) -> None:
    login(client, "admin")
    upload = version_upload(app_sql, in_store(pipeline, TEXT_2))
    assert store(mover_sql, upload) == "stored"
    assert versions(owner, TARGET) == [(1, True, False, False), (2, False, True, False)]
    assert _pending(client)  # a waiting version raises the notice
    assert pipeline.run() == ["succeeded"]
    assert versions(owner, TARGET) == [(1, True, False, False), (2, False, True, False)]
    assert _pending(client)
    # Processing the contract again takes the current version, not the one that waits; and
    # that, and filling in page pictures, change nothing about which version counts.
    assert (
        app_sql.call(user_id("admin"), "SELECT authz.request_reprocess($1, 'other')", TARGET)
        == "ok"
    )
    (job,) = owner.run(
        JOBS,
        "SELECT document_id FROM app.ingestion_jobs WHERE contract_id = $1 AND status = 'queued'",
        TARGET,
    )
    assert job["document_id"] == document_id("SYN-0003")
    assert versions(owner, TARGET) == [(1, True, False, False), (2, False, True, False)]
    document = upload_row(owner, upload)["document_id"]
    owner.run(("app.page_images",), "DELETE FROM app.page_images WHERE document_id = $1", document)
    assert app_sql.call(user_id("admin"), "SELECT authz.request_page_image_backfill(50)") == 0
    assert state(app_sql, "city_a", upload) == ("awaiting_confirmation", None)
    item = decision(app_sql, "admin", upload)
    assert item is not None
    assert (item["document_version"], item["current_version"], item["has_page_images"]) == (
        2,
        1,
        False,
    )
    # Nothing is accepted that could not be seen.
    assert app_sql.call(user_id("admin"), ACCEPT, upload, 1) == "rejected:no_page_images"
    assert versions(owner, TARGET) == [(1, True, False, False), (2, False, True, False)]


def test_accepting_a_version_makes_it_current(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline, client: Any
) -> None:
    login(client, "admin")
    upload = loaded_version(app_sql, mover_sql, pipeline)
    marker = owner.audit_marker()
    assert app_sql.call(user_id("city_a"), ACCEPT, upload, 1) == "denied:permission"
    assert app_sql.call(user_id("admin"), ACCEPT, uuid4(), 1) == "rejected:not_found"
    assert app_sql.call(user_id("admin"), ACCEPT, upload, None) == "rejected:invalid_argument"
    assert app_sql.call(user_id("admin"), ACCEPT, upload, 0) == "rejected:stale"
    assert versions(owner, TARGET) == [(1, True, False, False), (2, False, True, False)]
    assert app_sql.call(user_id("admin"), ACCEPT, upload, 1) == "ok"
    assert versions(owner, TARGET) == [(1, False, False, False), (2, True, False, False)]
    assert not _pending(client)
    assert app_sql.call(user_id("admin"), ACCEPT, upload, 2) == "rejected:not_waiting"
    assert app_sql.call(user_id("admin"), REJECT, upload, "other") == "rejected:not_waiting"
    mine = own(app_sql, "city_a", upload)
    assert mine is not None
    assert (mine["state"], mine["contract_id"]) == ("confirmed", TARGET)
    (audit,) = [r for r in audit_of(owner, marker, "upload.accept") if r["outcome"] == "ok"]
    assert audit["actor_user_id"] == user_id("admin")
    assert audit["detail"] == {
        "contract_id": str(TARGET),
        "from_version": 1,
        "to_version": 2,
        "own_upload": False,
    }
    # The accepted version is an ordinary current version from here on.
    assert (
        app_sql.call(user_id("admin"), "SELECT authz.request_reprocess($1, 'other')", TARGET)
        == "ok"
    )
    assert pipeline.run() == ["succeeded"]
    assert versions(owner, TARGET) == [(1, False, False, False), (2, True, False, False)]


def test_an_administrator_may_decide_their_own_upload_and_the_audit_row_says_so(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline
) -> None:
    upload = loaded_version(app_sql, mover_sql, pipeline, username="admin")
    marker = owner.audit_marker()
    assert app_sql.call(user_id("admin"), ACCEPT, upload, 1) == "ok"
    (audit,) = audit_of(owner, marker, "upload.accept")
    assert audit["detail"]["own_upload"] is True


def test_a_rejected_version_never_becomes_current_and_never_raises_the_notice(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline, client: Any
) -> None:
    login(client, "admin")
    digest = in_store(pipeline, TEXT_2)
    upload = loaded_version(app_sql, mover_sql, pipeline)
    assert app_sql.call(user_id("admin"), REJECT, upload, "wrong_target") == "ok"
    assert versions(owner, TARGET) == [(1, True, False, False), (2, False, False, True)]
    assert not _pending(client)
    # The contract itself is untouched.
    (row,) = owner.run(
        ("app.contracts",), "SELECT archived FROM app.contracts WHERE id = $1", TARGET
    )
    assert row["archived"] is False
    assert app_sql.call(user_id("admin"), ACCEPT, upload, 1) == "rejected:not_waiting"
    # A reprocess takes the highest version that was not rejected: version 1.
    assert (
        app_sql.call(user_id("admin"), "SELECT authz.request_reprocess($1, 'other')", TARGET)
        == "ok"
    )
    (job,) = owner.run(
        JOBS,
        "SELECT document_id FROM app.ingestion_jobs WHERE contract_id = $1 AND status = 'queued'",
        TARGET,
    )
    assert job["document_id"] == document_id("SYN-0003")
    owner.run(
        ("app.page_images",),
        "DELETE FROM app.page_images WHERE document_id = $1",
        upload_row(owner, upload)["document_id"],
    )
    assert app_sql.call(user_id("admin"), "SELECT authz.request_page_image_backfill(50)") == 0
    # The same file again: the next version number, and it waits.
    again = version_upload(app_sql, digest)
    assert store(mover_sql, again) == "stored"
    assert versions(owner, TARGET) == [
        (1, True, False, False),
        (2, False, False, True),
        (3, False, True, False),
    ]
    assert _pending(client)


def test_two_waiting_versions_the_lower_one_cannot_be_accepted_after_the_higher(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline, client: Any
) -> None:
    login(client, "admin")
    lower = loaded_version(app_sql, mover_sql, pipeline, TEXT_2)
    higher = loaded_version(app_sql, mover_sql, pipeline, TEXT_1, "admin")
    assert versions(owner, TARGET) == [
        (1, True, False, False),
        (2, False, True, False),
        (3, False, True, False),
    ]
    assert waiting(app_sql) == [lower, higher]  # oldest first
    assert app_sql.call(user_id("admin"), ACCEPT, higher, 1) == "ok"
    assert app_sql.call(user_id("admin"), ACCEPT, lower, 3) == "rejected:not_newer"
    # It stays waiting (and raises no notice: it is not higher than the current version).
    assert versions(owner, TARGET) == [
        (1, False, False, False),
        (2, False, True, False),
        (3, True, False, False),
    ]
    assert waiting(app_sql) == [lower]
    assert not _pending(client)
    assert app_sql.call(user_id("admin"), REJECT, lower, "superseded") == "ok"
    assert waiting(app_sql) == []
    assert versions(owner, TARGET)[1] == (2, False, False, True)


def test_a_version_for_a_contract_archived_meanwhile_is_told_to_upload_again(
    mover_sql: Sql, app_sql: Sql, owner: Owner
) -> None:
    upload = version_upload(app_sql, content("a"))
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET archived = true, archived_at = now(), archived_by = $2 "
        "WHERE id = $1",
        TARGET,
        user_id("admin"),
    )
    assert store(mover_sql, upload) == "rejected:target_gone"
    assert upload_row(owner, upload)["reason_code"] == "upload_again"
    assert versions(owner, TARGET) == [(1, True, False, False)]


def test_the_marks_of_a_version_exclude_each_other(owner: Owner) -> None:
    document = document_id("SYN-0003")
    for assignment in (
        "awaiting_decision = true",  # waiting and current
        "rejected_at = now()",  # rejected and current
        "is_current = false, rejected_at = now(), awaiting_decision = true",
        "is_current = false, rejected_by = '" + str(user_id("admin")) + "'",  # an actor, no time
    ):
        with pytest.raises(asyncpg.CheckViolationError):
            owner.run(
                DOCUMENTS,
                f"UPDATE app.contract_documents SET {assignment} WHERE id = $1",  # noqa: S608
                document,
            )


# ------------------------------------------------------------------ the administrator's list
def test_only_a_holder_of_assign_city_decides_and_only_for_targets_they_can_read(
    mover_sql: Sql, app_sql: Sql, owner: Owner, pipeline: Pipeline
) -> None:
    upload = loaded_version(app_sql, mover_sql, pipeline)
    for username in ("city_a", "reader", "nocity"):
        assert decision(app_sql, username, upload) is None
        assert waiting(app_sql, username) == []
    assert decision(app_sql, "admin", uuid4()) is None
    # contract:assign_city without a way to read Riyadh: the upload does not exist for them.
    only_permissions(owner, "city_b", "contract:assign_city", "contract:read")
    assert decision(app_sql, "city_b", upload) is None
    assert waiting(app_sql, "city_b") == []
    assert app_sql.call(user_id("city_b"), ACCEPT, upload, 1) == "rejected:not_found"
    assert app_sql.call(user_id("city_b"), REJECT, upload, "other") == "rejected:not_found"
    assert waiting(app_sql) == [upload]
    with app_sql.transaction(user_id("admin")):
        every = app_sql.fetch("SELECT id FROM authz.list_upload_decisions('all', 50, NULL, NULL)")
        none = app_sql.fetch("SELECT id FROM authz.list_upload_decisions('other', 50, NULL, NULL)")
    assert ([row["id"] for row in every], none) == ([upload], [])


# ------------------------------------------------------------------ renewed, once a statement
def _renewed(app_sql: Sql, owner: Owner, username: str) -> tuple[set[UUID], set[UUID]]:
    contracts = [row["id"] for row in owner.run(("app.contracts",), "SELECT id FROM app.contracts")]
    with app_sql.transaction(user_id(username)):
        one_by_one = {
            row["id"]
            for row in app_sql.fetch(
                "SELECT c AS id FROM unnest($1::uuid[]) c WHERE authz.is_renewed(c)", contracts
            )
        }
        at_once = {row["id"] for row in app_sql.fetch("SELECT authz.renewed_contracts() AS id")}
    return one_by_one, at_once


@pytest.mark.parametrize("username", [user.username for user in USERS])
def test_the_renewed_contracts_at_once_are_those_is_renewed_names_one_by_one(
    app_sql: Sql, owner: Owner, username: str
) -> None:
    # More links than the seed has: into another city, from an archived contract, from one
    # that waits, and onto an archived one.
    for new, old in (
        ("SYN-0006", "SYN-0005"),
        ("SYN-0010", "SYN-0007"),
        ("SYN-0009", "SYN-0008"),
        ("SYN-0003", "SYN-0010"),
    ):
        owner.run(
            ("app.contracts",),
            "UPDATE app.contracts SET renews_contract_id = $2 WHERE id = $1",
            contract_id(new),
            contract_id(old),
        )
    one_by_one, at_once = _renewed(app_sql, owner, username)
    assert at_once == one_by_one
    if username == "admin":
        assert contract_id("SYN-0005") in at_once
        assert len(at_once) >= 2
    owner.drop_read_all(username)
    one_by_one, at_once = _renewed(app_sql, owner, username)
    assert at_once == one_by_one


def test_the_seed_has_a_renewal_so_the_comparison_is_not_empty() -> None:
    assert any(contract.renews is not None for contract in CONTRACTS)
