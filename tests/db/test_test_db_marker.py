"""The test database is marked at database level (F-127), and lease_app can see that marker."""

from dbsupport import DATABASE_SETTINGS_QUERY, Sql, database_is_marked


def test_the_suite_database_carries_the_marker_at_database_level(app_sql: Sql) -> None:
    rows = app_sql.fetch(DATABASE_SETTINGS_QUERY)
    assert database_is_marked(rows)
    assert any(row["setrole"] == 0 for row in rows)
