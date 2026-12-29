"""Statements outside the SELECT keyword list still show the rows they return."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from sqlit.domains.connections.providers.databricks.adapter import DatabricksAdapter
from sqlit.domains.query.app.cancellable import CancellableQuery
from sqlit.domains.query.app.query_service import (
    KeywordQueryAnalyzer,
    NonQueryResult,
    QueryResult,
    format_rows_affected,
    returns_rows,
)
from sqlit.domains.query.app.transaction import TransactionExecutor
from tests.helpers import ConnectionConfig


class _Cursor:
    rowcount = -1

    def __init__(self, columns: list[str], rows: list[tuple]) -> None:
        self.description = [(name,) for name in columns]
        self.rows = rows

    def execute(self, _sql: str) -> None:
        pass

    def fetchmany(self, size: int) -> list[tuple]:
        return self.rows[:size]


def _run(runner: str, sql: str, columns: list[str], rows: list[tuple]) -> Any:
    adapter = DatabricksAdapter()
    connection = SimpleNamespace(cursor=lambda: _Cursor(columns, rows), commit=lambda: None, close=lambda: None)
    provider = SimpleNamespace(
        dialect=adapter,
        query_executor=adapter,
        connection_factory=SimpleNamespace(connect=lambda _config: connection),
        post_connect=lambda _conn, _config: None,
    )
    options = {"http_path": "/sql/1.0/warehouses/x", "auth_type": "oauth-u2m"}
    config = ConnectionConfig(name="t", db_type="databricks", server="host", options=options)
    if runner == "worker":
        return CancellableQuery(sql=sql, config=config, provider=provider).execute(max_rows=10)
    return TransactionExecutor(config=config, provider=provider).execute(sql, 10)


@pytest.mark.parametrize("runner", ["worker", "in-process"])
@pytest.mark.parametrize(
    ("sql", "columns", "rows"),
    [
        ("ANALYZE TABLE t COMPUTE STORAGE METRICS", ["metric_name", "metric_value"], [("total_bytes", "10")]),
        ("DELETE FROM t", ["num_affected_rows"], [(3,)]),
    ],
)
def test_databricks_shows_rows_from_any_statement(runner: str, sql: str, columns: list, rows: list) -> None:
    result = _run(runner, sql, columns, rows)
    assert isinstance(result, QueryResult)
    assert (result.columns, result.rows) == (columns, rows)


@pytest.mark.parametrize("runner", ["worker", "in-process"])
def test_databricks_placeholder_result_is_a_plain_success(runner: str) -> None:
    result = _run(runner, "CREATE TABLE t (id INT)", ["Result"], [])
    assert isinstance(result, NonQueryResult)
    assert format_rows_affected(result.rows_affected) == "Query executed successfully"


def test_empty_select_keeps_its_columns() -> None:
    result = _run("worker", "SELECT id FROM t", ["id"], [])
    assert isinstance(result, QueryResult)
    assert result.columns == ["id"]


def test_dialect_can_only_add_statements_that_return_rows() -> None:
    analyzer = KeywordQueryAnalyzer()
    never = SimpleNamespace(classify_query=lambda _sql: False)
    assert returns_rows("SELECT 1", analyzer, never)
    assert returns_rows("UPDATE t SET a = 1 RETURNING a", analyzer, never)
    assert not returns_rows("UPDATE t SET a = 1", analyzer, never)
    assert not returns_rows("UPDATE t SET a = 1", analyzer, None)


def test_known_row_counts_are_still_reported() -> None:
    assert format_rows_affected(0) == "0 row(s) affected"
    assert format_rows_affected(3) == "3 row(s) affected"
