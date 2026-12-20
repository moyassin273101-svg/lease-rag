"""T4, T5, T18, T19, T20, T24, T25: what a user's context shows, by plain SQL as ``lease_app``."""

from uuid import UUID, uuid4

import asyncpg
import pytest
from dbsupport import Owner, Sql, city_id, contract_id, user_id

from lease_rag.dev.data import UNASSIGNED_CITY_ID

READABLE_TABLES = (
    "SELECT count(*) FROM app.users",
    "SELECT count(*) FROM app.permissions",
    "SELECT count(*) FROM app.role_permissions",
    "SELECT count(*) FROM app.user_roles",
    "SELECT count(*) FROM app.cities",
    "SELECT count(*) FROM app.user_cities",
    "SELECT count(*) FROM app.contracts",
    "SELECT count(*) FROM app.contract_pages",
    "SELECT count(*) FROM app.city_suggestions",
    "SELECT count(*) FROM app.rate_limit_state",
    "SELECT count(*) FROM app.chat_limit_state",
)
CITY_A_NUMBERS = ["SYN-0001", "SYN-0002", "SYN-0003", "SYN-0004", "SYN-0005"]
CITY_B_NUMBERS = ["SYN-0006", "SYN-0007"]
ALL_NUMBERS = [f"SYN-{n:04d}" for n in range(1, 11)]


def numbers(sql: Sql) -> list[str]:
    rows = sql.fetch("SELECT contract_number FROM app.contracts ORDER BY contract_number")
    return [row["contract_number"] for row in rows]


def visible(sql: Sql, username: str) -> list[str]:
    with sql.transaction(user_id(username)):
        return numbers(sql)


def assert_nothing_visible(sql: Sql) -> None:
    for statement in READABLE_TABLES:
        assert sql.fetchval(statement) == 0, statement


def test_t4_no_context_shows_no_row_of_any_table(app_sql: Sql) -> None:
    with app_sql.transaction():
        assert_nothing_visible(app_sql)
    # also outside an explicit transaction
    assert_nothing_visible(app_sql)


def test_t4_no_context_after_a_transaction_that_had_one(app_sql: Sql) -> None:
    with app_sql.transaction(user_id("reader"), commit=True):
        assert numbers(app_sql) == ALL_NUMBERS
    assert app_sql.fetchval("SELECT current_setting('app.user_id', true)") in (None, "")
    assert_nothing_visible(app_sql)
    with app_sql.transaction():
        assert_nothing_visible(app_sql)


def test_t4_unknown_user_shows_nothing_and_a_malformed_context_fails_closed(app_sql: Sql) -> None:
    with app_sql.transaction(uuid4()):
        assert_nothing_visible(app_sql)
    error = app_sql.error(
        None,
        "SELECT set_config('app.user_id', 'not-a-uuid', true), "
        "(SELECT count(*) FROM app.contracts)",
    )
    assert isinstance(error, asyncpg.DataError), error


def test_t4_a_session_level_setting_is_not_used_by_the_application_path(app_sql: Sql) -> None:
    """The context is transaction-local: it is gone at COMMIT without any reset by the caller."""
    with app_sql.transaction(user_id("city_a"), commit=True):
        assert app_sql.fetchval("SELECT current_setting('app.user_id', true)") == str(
            user_id("city_a")
        )
    assert app_sql.fetchval("SELECT current_setting('app.user_id', true)") in (None, "")


def test_t5_city_user_sees_only_the_own_cities(app_sql: Sql) -> None:
    assert visible(app_sql, "city_a") == CITY_A_NUMBERS
    assert visible(app_sql, "city_b") == CITY_B_NUMBERS


@pytest.mark.parametrize("number", [*CITY_B_NUMBERS, "SYN-0008", "SYN-0009"])
def test_t5_a_contract_of_another_city_does_not_exist_for_the_user(
    app_sql: Sql, number: str
) -> None:
    with app_sql.transaction(user_id("city_a")):
        target = contract_id(number)
        assert app_sql.fetch("SELECT id FROM app.contracts WHERE id = $1", target) == []
        assert (
            app_sql.fetch("SELECT id FROM app.contracts WHERE contract_number = $1", number) == []
        )
        assert (
            app_sql.fetch("SELECT id FROM app.contract_pages WHERE contract_id = $1", target) == []
        )
        assert (
            app_sql.fetch("SELECT id FROM app.city_suggestions WHERE contract_id = $1", target)
            == []
        )


def test_t5_derived_rows_follow_the_contract(app_sql: Sql) -> None:
    with app_sql.transaction(user_id("city_a")):
        assert app_sql.fetchval("SELECT count(*) FROM app.contract_pages") == 12
        assert app_sql.fetchval("SELECT count(DISTINCT contract_id) FROM app.contract_pages") == 5
        assert app_sql.fetchval("SELECT count(*) FROM app.city_suggestions") == 0
    with app_sql.transaction(user_id("city_b")):
        assert app_sql.fetchval("SELECT count(*) FROM app.contract_pages") == 5


@pytest.mark.parametrize("username", ["city_a", "reader", "admin"])
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.contracts SET status = 'expired' WHERE id = $1",
        "DELETE FROM app.contracts WHERE id = $1",
        "UPDATE app.contract_pages SET page_number = 50 WHERE contract_id = $1",
        "DELETE FROM app.contract_pages WHERE contract_id = $1",
    ],
)
def test_t5_t19_nobody_updates_or_deletes_through_the_runtime_role(
    app_sql: Sql, username: str, statement: str
) -> None:
    error = app_sql.error(user_id(username), statement, contract_id("SYN-0006"))
    assert isinstance(error, asyncpg.InsufficientPrivilegeError), error


def test_t18_user_without_a_city_sees_no_contract(app_sql: Sql) -> None:
    with app_sql.transaction(user_id("nocity")):
        assert numbers(app_sql) == []
        assert app_sql.fetchval("SELECT count(*) FROM app.contract_pages") == 0
        assert app_sql.fetchval("SELECT count(*) FROM app.city_suggestions") == 0
        assert app_sql.fetchval("SELECT count(*) FROM app.user_cities") == 0
        # the user exists and is active: the city list itself is readable
        assert app_sql.fetchval("SELECT count(*) FROM app.cities") == 11


def test_t19_read_all_sees_everything_including_unassigned(app_sql: Sql) -> None:
    with app_sql.transaction(user_id("reader")):
        assert numbers(app_sql) == ALL_NUMBERS
        # Including the archived SYN-0010 and its 2 pages (read-only, T46).
        assert app_sql.fetchval("SELECT count(*) FROM app.contract_pages") == 23
        assert app_sql.fetchval("SELECT count(*) FROM app.city_suggestions") == 1


def test_t19_read_all_changes_nothing(app_sql: Sql) -> None:
    reader = user_id("reader")
    syn6, syn9 = contract_id("SYN-0006"), contract_id("SYN-0009")
    assert (
        app_sql.call(reader, "SELECT authz.move_contract($1, $2)", syn6, city_id("RIYADH"))
        == "denied:permission"
    )
    assert (
        app_sql.call(reader, "SELECT authz.assign_contract_city($1, $2)", syn9, city_id("RIYADH"))
        == "denied:permission"
    )
    assert (
        app_sql.call(
            reader, "SELECT authz.grant_city($1, $2)", user_id("nocity"), city_id("RIYADH")
        )
        == "denied:permission"
    )
    assert visible(app_sql, "city_b") == CITY_B_NUMBERS
    assert visible(app_sql, "nocity") == []


def test_t20_inactive_user_sees_nothing_despite_read_all_and_a_city(app_sql: Sql) -> None:
    with app_sql.transaction(user_id("inactive")):
        # The grants exist ...
        assert app_sql.fetchval("SELECT count(*) FROM app.user_cities") == 1
        assert app_sql.fetchval("SELECT count(*) FROM app.user_roles") == 1
        # ... and give nothing.
        assert numbers(app_sql) == []
        assert app_sql.fetchval("SELECT count(*) FROM app.contract_pages") == 0
        assert app_sql.fetchval("SELECT count(*) FROM app.city_suggestions") == 0
        assert app_sql.fetchval("SELECT count(*) FROM app.cities") == 0
        assert app_sql.fetchval("SELECT is_active FROM app.users") is False


def test_t20_deactivation_takes_effect_on_the_next_query(app_sql: Sql, owner: Owner) -> None:
    assert visible(app_sql, "city_a") == CITY_A_NUMBERS
    owner.run(
        ("app.users",),
        "UPDATE app.users SET is_active = false WHERE id = $1 RETURNING id",
        user_id("city_a"),
    )
    assert visible(app_sql, "city_a") == []


def test_t24_two_cities_give_exactly_the_union(app_sql: Sql) -> None:
    with app_sql.transaction(user_id("city_a")):
        cities = app_sql.fetch("SELECT DISTINCT city_id FROM app.contracts")
        assert {row["city_id"] for row in cities} == {city_id("RIYADH"), city_id("JEDDAH")}
        own = app_sql.fetch("SELECT city_id FROM app.user_cities")
        assert {row["city_id"] for row in own} == {city_id("RIYADH"), city_id("JEDDAH")}


def test_users_see_only_their_own_identity_and_grants(app_sql: Sql) -> None:
    with app_sql.transaction(user_id("city_a")):
        assert [row["id"] for row in app_sql.fetch("SELECT id FROM app.users")] == [
            user_id("city_a")
        ]
        assert {row["user_id"] for row in app_sql.fetch("SELECT user_id FROM app.user_roles")} == {
            user_id("city_a")
        }
        codes = [
            row["code"] for row in app_sql.fetch("SELECT code FROM app.permissions ORDER BY code")
        ]
        # a permission is visible only when some role carries it; none of them is a secret
        assert "contract:read" in codes
        own = app_sql.fetch(
            "SELECT p.code FROM app.user_roles ur JOIN "
            "app.role_permissions rp ON rp.role_id = ur.role_id "
            "JOIN app.permissions p ON p.id = rp.permission_id"
        )
        assert [row["code"] for row in own] == ["contract:read"]


@pytest.mark.parametrize("username", ["city_a", "city_b", "nocity", "inactive"])
def test_t25_unassigned_contract_is_invisible_to_city_users(app_sql: Sql, username: str) -> None:
    with app_sql.transaction(user_id(username)):
        assert (
            app_sql.fetch("SELECT id FROM app.contracts WHERE city_id = $1", UNASSIGNED_CITY_ID)
            == []
        )
        assert (
            app_sql.fetch("SELECT id FROM app.contracts WHERE id = $1", contract_id("SYN-0009"))
            == []
        )
        assert (
            app_sql.fetch(
                "SELECT id FROM app.contract_pages WHERE city_id = $1", UNASSIGNED_CITY_ID
            )
            == []
        )


def test_t25_unassigned_contract_is_visible_to_read_all_and_to_the_assigner(
    app_sql: Sql, owner: Owner
) -> None:
    assert "SYN-0009" in visible(app_sql, "reader")
    # Without read_all, the administrator (contract:assign_city, contract:archive, no city) sees
    # the unassigned queue and the archived contracts only.
    owner.drop_read_all("admin")
    assert visible(app_sql, "admin") == ["SYN-0009", "SYN-0010"]
    with app_sql.transaction(user_id("admin")):
        assert app_sql.fetchval("SELECT count(*) FROM app.contract_pages") == 4
        assert app_sql.fetchval("SELECT count(*) FROM app.city_suggestions") == 1


@pytest.mark.parametrize(
    ("value", "error"),
    [(None, asyncpg.NotNullViolationError), (UUID(int=12345), asyncpg.ForeignKeyViolationError)],
)
def test_t25_a_contract_always_has_an_existing_city(
    owner: Owner, value: UUID | None, error: type
) -> None:
    with pytest.raises(error):
        owner.run(
            ("app.contracts", "app.contract_pages"),
            "UPDATE app.contracts SET city_id = $1 WHERE id = $2 RETURNING id",
            value,
            contract_id("SYN-0008"),
        )


def test_t25_a_derived_row_cannot_name_a_city_other_than_its_contract(owner: Owner) -> None:
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        owner.run(
            ("app.contract_pages",),
            "UPDATE app.contract_pages SET city_id = $1 WHERE contract_id = $2 RETURNING id",
            city_id("RIYADH"),
            contract_id("SYN-0006"),
        )
