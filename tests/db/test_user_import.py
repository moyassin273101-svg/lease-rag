"""User import from the employee sheet (feat/user-import, migration 0032, ADR-0015).

Synthetic rows only: made-up employee numbers and names. ``authz.import_users`` runs as
``lease_app`` with an administrator as the actor; it validates every row before it writes, sets
a password only for new users (or with reset), and audits counts only.
"""

import asyncio
import contextlib
import json
import logging
import stat
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid4

import pytest
from concurrency import begin, blocked_on_lock, connections
from dbsupport import ENV, ORIGIN, Owner, Sql, city_id, login, role_id, user_id

from lease_rag.infrastructure.user_import import ImportSettings, main
from lease_rag.services.passwords import hash_password

IMPORT: Final = "SELECT authz.import_users($1::jsonb, $2)"
RIYADH: Final = "\u0627\u0644\u0631\u064a\u0627\u0636"
JEDDAH: Final = "\u062c\u062f\u0629"
ALL: Final = "\u0627\u0644\u0643\u0644"


def number() -> str:
    return f"e{uuid4().hex[:8]}"


def row(
    employee: str, *, role: str = "user", cities: tuple[str, ...] = (RIYADH,)
) -> dict[str, Any]:
    return {
        "employee_number": employee,
        "name": f"Synthetic {employee}",
        "role": role,
        "all_cities": cities == (ALL,),
        "cities": [] if cities == (ALL,) else list(cities),
        "hash": hash_password("synthetic-temporary-1"),
    }


def run_import(sql: Sql, rows: list[dict[str, Any]], *, reset: bool = False) -> dict[str, Any]:
    answer = sql.call(user_id("admin"), IMPORT, json.dumps(rows), reset)
    return json.loads(answer) if isinstance(answer, str) else answer


def user_of(owner: Owner, employee: str) -> dict[str, Any] | None:
    rows = owner.run(
        ("app.users",),
        "SELECT id, display_name, email, is_active FROM app.users WHERE external_subject = $1",
        f"pw:{employee}",
    )
    return dict(rows[0]) if rows else None


def roles_of(owner: Owner, user: UUID) -> set[UUID]:
    rows = owner.run(
        ("app.user_roles",), "SELECT role_id FROM app.user_roles WHERE user_id = $1", user
    )
    return {r["role_id"] for r in rows}


def cities_of(owner: Owner, user: UUID) -> set[UUID]:
    rows = owner.run(
        ("app.user_cities",), "SELECT city_id FROM app.user_cities WHERE user_id = $1", user
    )
    return {r["city_id"] for r in rows}


def credential(owner: Owner, user: UUID) -> dict[str, Any] | None:
    rows = owner.run(
        ("app.user_credentials",),
        "SELECT login_name, password_hash, must_change FROM app.user_credentials "
        "WHERE user_id = $1",
        user,
    )
    return dict(rows[0]) if rows else None


def test_new_users_are_created_with_role_cities_and_a_temporary_password(
    app_sql: Sql, owner: Owner
) -> None:
    reader, admin = number(), number()
    answer = run_import(app_sql, [row(reader, cities=(RIYADH, JEDDAH)), row(admin, role="admin")])
    assert answer["result"] == "ok"
    assert (answer["created"], answer["updated"]) == (2, 0)
    assert sorted(answer["passwords"]) == sorted([reader, admin])
    user = user_of(owner, reader)
    assert user is not None
    assert user["email"] == f"{reader}@users.invalid"
    assert roles_of(owner, user["id"]) == {role_id("city_reader")}
    assert cities_of(owner, user["id"]) == {city_id("RIYADH"), city_id("JEDDAH")}
    stored = credential(owner, user["id"])
    assert stored is not None
    assert stored["login_name"] == reader
    assert stored["password_hash"].startswith("$argon2id$")
    assert stored["must_change"] is True
    promoted = user_of(owner, admin)
    assert promoted is not None
    assert roles_of(owner, promoted["id"]) == {role_id("administrator")}


def test_all_cities_grants_every_city_active_at_import_time(app_sql: Sql, owner: Owner) -> None:
    employee = number()
    assert run_import(app_sql, [row(employee, cities=(ALL,))])["result"] == "ok"
    user = user_of(owner, employee)
    assert user is not None
    active = owner.run(
        ("app.cities",), "SELECT id FROM app.cities WHERE is_active AND NOT is_system"
    )
    assert cities_of(owner, user["id"]) == {r["id"] for r in active}


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (
            {"cities": ["\u0645\u062f\u064a\u0646\u0629 \u0645\u062c\u0647\u0648\u0644\u0629"]},
            "unknown_city",
        ),
        ({"role": "owner"}, "invalid_role"),
        ({"employee_number": "e1"}, "invalid_row"),
        ({"all_cities": True}, "invalid_cities"),
    ],
)
def test_one_bad_row_applies_nothing(
    app_sql: Sql, owner: Owner, bad: dict[str, Any], reason: str
) -> None:
    good, wrong = number(), number()
    marker = owner.audit_marker()
    answer = run_import(app_sql, [row(good), {**row(wrong), **bad}])
    assert answer == {"result": f"rejected:{reason}", "row": 2}
    assert user_of(owner, good) is None
    assert user_of(owner, wrong) is None
    [entry] = owner.audit_since(marker)
    assert (entry["action"], entry["outcome"], entry["reason_code"]) == (
        "user.import",
        "rejected",
        reason,
    )


def test_a_duplicate_employee_number_applies_nothing(app_sql: Sql, owner: Owner) -> None:
    employee = number()
    answer = run_import(app_sql, [row(employee), row(employee)])
    assert answer == {"result": "rejected:duplicate", "row": 2}
    assert user_of(owner, employee) is None


def test_a_second_import_updates_without_a_new_password(app_sql: Sql, owner: Owner) -> None:
    employee = number()
    assert run_import(app_sql, [row(employee)])["result"] == "ok"
    user = user_of(owner, employee)
    assert user is not None
    first = credential(owner, user["id"])
    changed = {**row(employee, role="admin", cities=(JEDDAH,)), "name": "Synthetic renamed"}
    answer = run_import(app_sql, [changed])
    assert (answer["result"], answer["created"], answer["updated"]) == ("ok", 0, 1)
    assert answer["passwords"] == []
    again = user_of(owner, employee)
    assert again is not None
    assert again["id"] == user["id"]
    assert again["display_name"] == "Synthetic renamed"
    assert roles_of(owner, user["id"]) == {role_id("administrator")}
    assert cities_of(owner, user["id"]) == {city_id("JEDDAH")}
    assert credential(owner, user["id"]) == first


def test_reset_password_sets_a_new_one_and_ends_sessions(app_sql: Sql, owner: Owner) -> None:
    employee = number()
    assert run_import(app_sql, [row(employee)])["result"] == "ok"
    user = user_of(owner, employee)
    assert user is not None
    owner.run(
        ("app.user_credentials",),
        "UPDATE app.user_credentials SET must_change = false WHERE user_id = $1",
        user["id"],
    )
    owner.run(
        ("app.sessions",),
        "INSERT INTO app.sessions (token_hash, user_id, absolute_expires_at, idle_seconds, "
        "idle_expires_at) VALUES (sha256(gen_random_uuid()::text::bytea), $1, "
        "now() + interval '8 hours', 3600, now() + interval '1 hour')",
        user["id"],
    )
    answer = run_import(app_sql, [row(employee)], reset=True)
    assert answer["passwords"] == [employee]
    stored = credential(owner, user["id"])
    assert stored is not None
    assert stored["must_change"] is True
    sessions = owner.run(
        ("app.sessions",), "SELECT 1 FROM app.sessions WHERE user_id = $1", user["id"]
    )
    assert sessions == []


def test_the_audit_holds_the_importer_and_counts_only(app_sql: Sql, owner: Owner) -> None:
    employee = number()
    marker = owner.audit_marker()
    assert run_import(app_sql, [row(employee)])["result"] == "ok"
    [entry] = owner.audit_since(marker)
    assert entry["actor_user_id"] == user_id("admin")
    assert entry["action"] == "user.import"
    assert entry["detail"] == {
        "rows": 1,
        "created": 1,
        "updated": 0,
        "passwords_set": 1,
        "reset_password": False,
    }
    assert employee not in json.dumps(entry, default=str)


def test_a_reader_cannot_import(app_sql: Sql, owner: Owner) -> None:
    employee = number()
    answer = json.loads(app_sql.call(user_id("city_a"), IMPORT, json.dumps([row(employee)]), False))
    assert answer["result"].startswith("denied:")
    assert user_of(owner, employee) is None


def test_the_importer_cannot_demote_themselves(app_sql: Sql, owner: Owner) -> None:
    employee = number()
    assert run_import(app_sql, [row(employee, role="admin")])["result"] == "ok"
    imported = user_of(owner, employee)
    assert imported is not None
    answer = json.loads(
        app_sql.call(imported["id"], IMPORT, json.dumps([row(employee, role="user")]), False)
    )
    assert answer == {"result": "rejected:self", "row": 1}
    assert roles_of(owner, imported["id"]) == {role_id("administrator")}


def test_the_importer_cannot_change_their_own_cities(app_sql: Sql, owner: Owner) -> None:
    employee = number()
    assert run_import(app_sql, [row(employee, role="admin")])["result"] == "ok"
    imported = user_of(owner, employee)
    assert imported is not None
    before = cities_of(owner, imported["id"])
    for cities in ((RIYADH, JEDDAH), (JEDDAH,), (ALL,)):
        answer = json.loads(
            app_sql.call(
                imported["id"],
                IMPORT,
                json.dumps([row(employee, role="admin", cities=cities)]),
                False,
            )
        )
        assert answer == {"result": "rejected:self", "row": 1}
        assert cities_of(owner, imported["id"]) == before
    same = app_sql.call(imported["id"], IMPORT, json.dumps([row(employee, role="admin")]), False)
    assert json.loads(same)["result"] == "ok"  # their own row, unchanged, is accepted


def test_an_address_held_by_another_user_is_a_refusal_not_an_error(
    app_sql: Sql, owner: Owner
) -> None:
    employee, other = number(), number()
    owner.run(
        ("app.users",),
        "INSERT INTO app.users (external_subject, email, display_name) "
        "VALUES ($1, $2, 'Synthetic holder') RETURNING 1",
        f"synthetic:{employee}",
        f"{employee.upper()}@users.invalid",
    )
    answer = run_import(app_sql, [row(other), row(employee)])
    assert answer == {"result": "rejected:email_taken", "row": 2}
    assert user_of(owner, other) is None
    assert user_of(owner, employee) is None


@pytest.mark.parametrize("reserved", ["reader_all", "ingestion_service"])
def test_a_user_with_a_reserved_role_is_refused_and_left_untouched(
    app_sql: Sql, owner: Owner, reserved: str
) -> None:
    # The bootstrap read_all administrator (OPEN-16) or an ingestion account in the sheet.
    employee = number()
    assert run_import(app_sql, [row(employee, role="admin")])["result"] == "ok"
    user = user_of(owner, employee)
    assert user is not None
    owner.run(
        ("app.user_roles",),
        "INSERT INTO app.user_roles (user_id, role_id) VALUES ($1, $2)",
        user["id"],
        role_id(reserved),
    )
    before = (roles_of(owner, user["id"]), cities_of(owner, user["id"]))
    other = number()
    answer = run_import(app_sql, [row(other), row(employee, role="user", cities=(JEDDAH,))])
    assert answer == {"result": "rejected:reserved_role", "row": 2}
    assert (roles_of(owner, user["id"]), cities_of(owner, user["id"])) == before
    assert role_id(reserved) in roles_of(owner, user["id"])
    assert user_of(owner, other) is None  # all or nothing


# ------------------------------------------------------------------------ review of #61
def test_a_name_that_fits_two_cities_is_refused(app_sql: Sql, owner: Owner) -> None:
    """A spelling recorded for Jeddah that normalizes like Riyadh's name: the name is ambiguous,
    and the import does not pick one of the two."""
    owner.run(
        ("app.city_variants",),
        "INSERT INTO app.city_variants (city_id, variant, normalized) "
        "VALUES ($1, $2, $2) RETURNING 1",  # this name is its own normalized form
        city_id("JEDDAH"),
        RIYADH,
    )
    employee = number()
    assert run_import(app_sql, [row(employee, cities=(RIYADH,))]) == {
        "result": "rejected:unknown_city",
        "row": 1,
    }
    assert user_of(owner, employee) is None
    # A name that fits one city only still works.
    assert run_import(app_sql, [row(employee, cities=(JEDDAH,))])["result"] == "ok"


@pytest.mark.parametrize("role", ["admin", "user"])
def test_nobody_imports_a_role_that_holds_more_than_they_do(
    app_sql: Sql, owner: Owner, role: str
) -> None:
    """user:manage and user:manage_cities alone create neither an administrator nor a reader
    (as authz.grant_role: exceeds_actor)."""
    from test_api_admin import only_permissions

    only_permissions(owner, "city_b", "user:manage", "user:manage_cities")
    employee = number()
    marker = owner.audit_marker()
    answer = json.loads(
        app_sql.call(user_id("city_b"), IMPORT, json.dumps([row(employee, role=role)]), False)
    )
    assert answer == {"result": "rejected:exceeds_actor", "row": 1}
    assert user_of(owner, employee) is None
    assert [
        (entry["outcome"], entry["reason_code"])
        for entry in owner.audit_since(marker)
        if entry["action"] == "user.import"
    ] == [("rejected", "exceeds_actor")]


def test_a_grant_of_a_city_that_is_switched_off_stays(app_sql: Sql, owner: Owner) -> None:
    """F-104: a city that is switched off stays readable to those who hold it; the sheet cannot
    name it, so an import must not take it away."""
    employee, importer = number(), number()
    rows = [row(employee, cities=(ALL,)), row(importer, role="admin", cities=(ALL,))]
    assert run_import(app_sql, rows)["result"] == "ok"
    user, admin = user_of(owner, employee), user_of(owner, importer)
    assert user is not None and admin is not None
    owner.run(
        ("app.cities",),
        "UPDATE app.cities SET is_active = false WHERE id = $1 RETURNING 1",
        city_id("TAIF"),
    )
    before = cities_of(owner, user["id"])
    assert city_id("TAIF") in before
    # The second administrator imports the same sheet again: their own row («الكل») still fits
    # although they hold the city that is switched off, and nobody loses it.
    again = json.loads(app_sql.call(admin["id"], IMPORT, json.dumps(rows), False))
    assert again["result"] == "ok"
    assert cities_of(owner, user["id"]) == before
    assert city_id("TAIF") in cities_of(owner, admin["id"])
    # A list of cities replaces the active ones only.
    assert run_import(app_sql, [row(employee, cities=(RIYADH,))])["result"] == "ok"
    assert cities_of(owner, user["id"]) == {city_id("RIYADH"), city_id("TAIF")}


async def _import_while_the_importers_cities_change(
    importer: UUID, other: UUID, rows: list[dict[str, Any]]
) -> tuple[Any, bool]:
    """The seed administrator holds the row of ``other`` and changes the importer's cities; the
    import (by ``importer``) has validated its rows and waits for that row in its apply step."""
    update = "SELECT authz.update_user($1, NULL, $2::uuid[])"
    async with contextlib.AsyncExitStack() as stack:
        a, b, observer = await connections(stack, "app", 3)
        tb = await begin(b, user_id("admin"))
        assert await b.fetchval(update, other, [city_id("RIYADH")]) == "ok"
        ta = await begin(a, importer)
        pending = asyncio.ensure_future(a.fetchval(IMPORT, json.dumps(rows), False))
        waited = await blocked_on_lock(observer, a.get_server_pid(), pending)
        assert await b.fetchval(update, importer, [city_id("JEDDAH")]) == "ok"
        await tb.commit()
        answer = await pending
        await ta.commit()
        return answer, waited


def test_the_import_never_writes_the_importers_own_cities(
    loop: asyncio.AbstractEventLoop, app_sql: Sql, owner: Owner
) -> None:
    """Another administrator changes the importer's cities after the import checked the
    importer's own row: the sheet does not put the old cities back."""
    employee, importer = number(), number()
    rows = [row(employee), row(importer, role="admin")]  # both: Riyadh
    assert run_import(app_sql, rows)["result"] == "ok"
    user, admin = user_of(owner, employee), user_of(owner, importer)
    assert user is not None and admin is not None
    answer, waited = loop.run_until_complete(
        _import_while_the_importers_cities_change(admin["id"], user["id"], rows)
    )
    assert waited
    assert json.loads(answer)["result"] == "ok"
    assert cities_of(owner, admin["id"]) == {city_id("JEDDAH")}


# ------------------------------------------------------------------------ the CLI end to end
def settings() -> ImportSettings:
    return ImportSettings(
        db_host=ENV["LEASE_DB_HOST"],
        db_port=int(ENV.get("LEASE_DB_PORT", "5432")),
        db_name=ENV.get("LEASE_DB_NAME", "lease_rag"),
        db_sslmode="disable",
        db_app_password=ENV["LEASE_DB_APP_PASSWORD"],
    )


def give_admin_a_login(owner: Owner) -> str:
    login_name = f"adm{uuid4().hex[:6]}"
    owner.run(
        ("app.user_credentials",),
        "INSERT INTO app.user_credentials (user_id, login_name, password_hash, must_change) "
        "VALUES ($1, $2, $3, false)",
        user_id("admin"),
        login_name,
        hash_password("synthetic-admin-1"),
    )
    return login_name


def sheet(tmp_path: Path, *employees: str) -> Path:
    lines = ["employee_number,name,cities,role"] + [
        f"{e},Synthetic {e},{RIYADH},user" for e in employees
    ]
    path = tmp_path / "employees.csv"
    path.write_bytes(("\ufeff" + "\n".join(lines) + "\n").encode())
    return path


def test_the_cli_writes_passwords_only_to_a_private_file(
    owner: Owner,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    admin_login = give_admin_a_login(owner)
    first, second = number(), number()
    passwords = tmp_path / "out" / "passwords.csv"
    passwords.parent.mkdir()
    caplog.set_level(logging.DEBUG)
    code = main(
        [
            "import-users",
            str(sheet(tmp_path, first, second)),
            "--as",
            admin_login,
            "--password-file",
            str(passwords),
        ],
        settings(),
    )
    assert code == 0
    assert stat.S_IMODE(passwords.stat().st_mode) == 0o600
    written = passwords.read_text().splitlines()
    assert written[0] == "employee_number,temporary_password"
    temporary = [line.split(",")[1] for line in written[1:]]
    assert len(temporary) == 2
    shown = capsys.readouterr()
    logged = caplog.text
    for secret in temporary:
        assert secret not in shown.out + shown.err + logged
    for employee in (first, second):
        assert employee not in shown.out + shown.err + logged
    assert "2 created" in shown.out


def test_the_cli_refuses_an_existing_password_file_before_any_change(
    owner: Owner, tmp_path: Path
) -> None:
    admin_login = give_admin_a_login(owner)
    employee = number()
    passwords = tmp_path / "passwords.csv"
    passwords.write_text("keep me\n")
    code = main(
        [
            "import-users",
            str(sheet(tmp_path, employee)),
            "--as",
            admin_login,
            "--password-file",
            str(passwords),
        ],
        settings(),
    )
    assert code == 2
    assert passwords.read_text() == "keep me\n"
    assert user_of(owner, employee) is None


def test_a_dry_run_changes_nothing(owner: Owner, tmp_path: Path) -> None:
    admin_login = give_admin_a_login(owner)
    employee = number()
    code = main(
        ["import-users", str(sheet(tmp_path, employee)), "--as", admin_login, "--dry-run"],
        settings(),
    )
    assert code == 0
    assert user_of(owner, employee) is None


def test_a_refused_import_removes_the_empty_password_file(owner: Owner, tmp_path: Path) -> None:
    admin_login = give_admin_a_login(owner)
    path = tmp_path / "employees.csv"
    path.write_text(f"employee_number,name,cities,role\n{number()},Synthetic,Unknown city,user\n")
    passwords = tmp_path / "passwords.csv"
    code = main(
        ["import-users", str(path), "--as", admin_login, "--password-file", str(passwords)],
        settings(),
    )
    assert code == 1
    assert not passwords.exists()


def test_a_refusal_names_the_row_of_the_file_and_keeps_its_audit_row(
    owner: Owner, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    admin_login = give_admin_a_login(owner)
    path = tmp_path / "employees.csv"
    # Row 2 is blank and is skipped; the refused employee is on row 4 of the file.
    path.write_text(
        "employee_number,name,cities,role\n"
        ",,,\n"
        f"{number()},Synthetic,{RIYADH},user\n"
        f"{number()},Synthetic,Unknown city,user\n",
        encoding="utf-8",
    )
    marker = owner.audit_marker()
    code = main(
        ["import-users", str(path), "--as", admin_login, "--password-file", str(tmp_path / "p")],
        settings(),
    )
    assert code == 1
    assert "rejected:unknown_city at row 4;" in capsys.readouterr().out
    kept = [a for a in owner.audit_since(marker) if a["action"] == "user.import"]
    assert [(a["outcome"], a["reason_code"]) for a in kept] == [("rejected", "unknown_city")]


def test_a_dry_run_keeps_no_audit_row(owner: Owner, tmp_path: Path) -> None:
    admin_login = give_admin_a_login(owner)
    marker = owner.audit_marker()
    code = main(
        ["import-users", str(sheet(tmp_path, number())), "--as", admin_login, "--dry-run"],
        settings(),
    )
    assert code == 0
    assert [a for a in owner.audit_since(marker) if a["action"] == "user.import"] == []


def test_nothing_is_applied_when_the_password_file_cannot_be_written(
    owner: Owner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import lease_rag.infrastructure.user_import as cli

    def full_disk(_descriptor: int, _passwords: dict[str, str]) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cli, "write_passwords", full_disk)
    admin_login = give_admin_a_login(owner)
    employee = number()
    passwords = tmp_path / "passwords.csv"
    code = main(
        [
            "import-users",
            str(sheet(tmp_path, employee)),
            "--as",
            admin_login,
            "--password-file",
            str(passwords),
        ],
        settings(),
    )
    assert code == 2
    assert user_of(owner, employee) is None  # rolled back: no password only in the database
    assert not passwords.exists()


# ------------------------------------------------------------------------ deactivation (item 4)
def test_an_administrator_deactivates_an_imported_user_and_their_session_ends(
    app_sql: Sql, owner: Owner, make_client: Any
) -> None:
    employee = number()
    assert run_import(app_sql, [row(employee)])["result"] == "ok"
    user = user_of(owner, employee)
    assert user is not None
    owner.run(
        ("app.sessions",),
        "INSERT INTO app.sessions (token_hash, user_id, absolute_expires_at, idle_seconds, "
        "idle_expires_at) VALUES (sha256(gen_random_uuid()::text::bytea), $1, "
        "now() + interval '8 hours', 3600, now() + interval '1 hour')",
        user["id"],
    )
    with make_client() as client:
        login(client, "admin")
        response = client.patch(
            f"/admin/users/{user['id']}", json={"is_active": False}, headers={"Origin": ORIGIN}
        )
        assert response.status_code == 200
    again = user_of(owner, employee)
    assert again is not None
    assert again["is_active"] is False
    sessions = owner.run(
        ("app.sessions",), "SELECT 1 FROM app.sessions WHERE user_id = $1", user["id"]
    )
    assert sessions == []
