"""P-16 (migration 0025): embeddings follow the chunk policy, lineage and city moves.

CLAUDE.md rule 8: embeddings are as sensitive as the text. A city user never reads another
city's vectors, not in a count and not in a nearest-neighbour query; the runtime role cannot
write them; the loader writes them only under a running job; a city move or an archiving moves
them with the contract.
"""

from typing import Any

import asyncpg
import pytest
from dbsupport import Owner, Sql, contract_id, user_id

from lease_rag.domain.permissions import SERVICE_FOLDER_SYNC
from lease_rag.providers.embedding import EMBEDDING_DIMENSION

TABLES = ("app.contract_chunks", "app.chunk_embeddings")
CITY_A_NUMBERS = {"SYN-0001", "SYN-0002", "SYN-0003", "SYN-0004", "SYN-0005"}
CITY_B_NUMBERS = {"SYN-0006", "SYN-0007"}


@pytest.fixture
def embedded(owner: Owner) -> int:
    """An embedding for every seeded chunk (the seed writes none; the backfill job would)."""
    rows = owner.run(
        TABLES,
        "INSERT INTO app.chunk_embeddings (chunk_id, contract_id, city_id, archived, "
        "document_id, extraction_run_id, model, embedding) "
        "SELECT ch.id, ch.contract_id, ch.city_id, ch.archived, ch.document_id, "
        "ch.extraction_run_id, 'test', array_fill(1.0::real, ARRAY[$1::int])::ext.vector "
        "FROM app.contract_chunks ch RETURNING chunk_id",
        EMBEDDING_DIMENSION,
    )
    assert rows
    return len(rows)


def _numbers(sql: Sql, username: str, statement: str, *arguments: Any) -> set[str]:
    with sql.transaction(user_id(username)):
        return {row["contract_number"] for row in sql.fetch(statement, *arguments)}


_VISIBLE = (
    "SELECT DISTINCT c.contract_number FROM app.chunk_embeddings e "
    "JOIN app.contracts c ON c.id = e.contract_id"
)
# The same shape as the search: nearest rows first, the policy filters what the index returns.
_NEAREST = (
    "SELECT c.contract_number FROM (SELECT e.contract_id FROM app.chunk_embeddings e "
    "ORDER BY e.embedding OPERATOR(ext.<=>) array_fill(1.0::real, ARRAY[$1::int])::ext.vector "
    "LIMIT 100) n JOIN app.contracts c ON c.id = n.contract_id"
)


@pytest.mark.usefixtures("embedded")
def test_a_city_user_reads_the_vectors_of_the_own_cities_only(app_sql: Sql) -> None:
    assert _numbers(app_sql, "city_a", _VISIBLE) == CITY_A_NUMBERS
    assert _numbers(app_sql, "city_b", _VISIBLE) == CITY_B_NUMBERS
    assert _numbers(app_sql, "city_a", _NEAREST, EMBEDDING_DIMENSION) <= CITY_A_NUMBERS
    assert _numbers(app_sql, "city_b", _NEAREST, EMBEDDING_DIMENSION) <= CITY_B_NUMBERS
    with app_sql.transaction(user_id("city_a")):
        # The vector of a city B chunk does not exist for a city A user, even by its ID.
        assert (
            app_sql.fetchval(
                "SELECT count(*) FROM app.chunk_embeddings WHERE contract_id = $1",
                contract_id("SYN-0006"),
            )
            == 0
        )


def test_read_all_reads_every_vector_and_no_context_reads_none(app_sql: Sql, embedded: int) -> None:
    with app_sql.transaction(user_id("reader")):
        assert app_sql.fetchval("SELECT count(*) FROM app.chunk_embeddings") == embedded
    assert app_sql.fetchval("SELECT count(*) FROM app.chunk_embeddings") == 0
    with app_sql.transaction(user_id("inactive")):
        assert app_sql.fetchval("SELECT count(*) FROM app.chunk_embeddings") == 0


@pytest.mark.usefixtures("embedded")
@pytest.mark.parametrize("username", ["city_a", "reader", "admin"])
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.chunk_embeddings SET model = 'x' WHERE contract_id = $1",
        "DELETE FROM app.chunk_embeddings WHERE contract_id = $1",
        "INSERT INTO app.chunk_embeddings (chunk_id, contract_id, city_id, document_id, "
        "extraction_run_id, model, embedding) SELECT chunk_id, contract_id, city_id, "
        "document_id, extraction_run_id, 'x', embedding FROM app.chunk_embeddings "
        "WHERE contract_id = $1",
    ],
)
def test_the_runtime_role_never_writes_vectors(app_sql: Sql, username: str, statement: str) -> None:
    error = app_sql.error(user_id(username), statement, contract_id("SYN-0001"))
    assert isinstance(error, asyncpg.InsufficientPrivilegeError), error


def test_the_loader_writes_no_vector_without_a_running_job(owner: Owner, ingest_sql: Sql) -> None:
    (chunk,) = owner.run(
        TABLES,
        "SELECT id, contract_id, city_id, document_id, extraction_run_id "
        "FROM app.contract_chunks ORDER BY id LIMIT 1",
    )
    error = ingest_sql.error(
        SERVICE_FOLDER_SYNC,
        "INSERT INTO app.chunk_embeddings (chunk_id, contract_id, city_id, document_id, "
        "extraction_run_id, model, embedding) "
        "VALUES ($1, $2, $3, $4, $5, 'x', array_fill(0.5::real, ARRAY[$6::int])::ext.vector)",
        *(chunk[c] for c in ("id", "contract_id", "city_id", "document_id", "extraction_run_id")),
        EMBEDDING_DIMENSION,
    )
    assert isinstance(error, asyncpg.InsufficientPrivilegeError), error


def test_vectors_move_with_the_contract_and_go_with_the_chunk(
    owner: Owner, app_sql: Sql, embedded: int
) -> None:
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET city_id = (SELECT city_id FROM app.contracts WHERE id = $2) "
        "WHERE id = $1",
        contract_id("SYN-0001"),
        contract_id("SYN-0006"),
    )
    assert "SYN-0001" in _numbers(app_sql, "city_b", _VISIBLE)
    assert "SYN-0001" not in _numbers(app_sql, "city_a", _VISIBLE)
    owner.run(
        ("app.contracts",),
        "UPDATE app.contracts SET archived = true, archived_at = now(), archived_by = $2 "
        "WHERE id = $1",
        contract_id("SYN-0002"),
        user_id("admin"),
    )
    assert "SYN-0002" not in _numbers(app_sql, "city_a", _VISIBLE)
    (row,) = owner.run(
        (*TABLES, "app.contracts"),
        "SELECT (SELECT bool_and(e.city_id = c.city_id AND e.archived = c.archived) "
        "        FROM app.chunk_embeddings e JOIN app.contracts c ON c.id = e.contract_id) AS same",
    )
    assert row["same"] is True
