"""Autocomplete indexes other databases when a query first references them."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from sqlit.domains.query.ui.mixins.autocomplete import AutocompleteMixin
from sqlit.domains.query.ui.mixins.autocomplete_schema import MAX_EAGER_INDEX_DATABASES
from sqlit.domains.query.ui.mixins.autocomplete_suggestions import LOADING_PLACEHOLDER

SALES = [("PUBLIC", "ORDERS"), ("PUBLIC", "CUSTOMERS"), ("STAGING", "ORDERS")]
EVENTS = [("RAW", "ORDERS"), ("RAW", "CLICKS")]


class _Inspector:
    def __init__(self, databases: list[str]) -> None:
        self.databases = databases
        self.calls: list[tuple[str, str | None]] = []
        self.failing: set[str] = set()

    def get_databases(self, _conn: Any) -> list[str]:
        self.calls.append(("databases", None))
        return self.databases

    def get_tables(self, _conn: Any, database: str | None = None) -> list[tuple[str, str]]:
        self.calls.append(("tables", database))
        if database in self.failing:
            raise RuntimeError("not authorized")
        return {"SALES": SALES, "EVENTS": EVENTS}.get(database or "", [])

    def get_views(self, _conn: Any, database: str | None = None) -> list[tuple[str, str]]:
        self.calls.append(("views", database))
        return [("RAW", "CLICKS_V")] if database == "EVENTS" else []

    def get_procedures(self, _conn: Any, _database: str | None = None) -> list[str]:
        return []

    def get_columns(self, _conn: Any, table: str, database: str | None, schema: str | None) -> list[Any]:
        self.calls.append(("columns", f"{database}.{schema}.{table}"))
        return [SimpleNamespace(name=f"{database}_{schema}_{table}_ID")]


class _Host(AutocompleteMixin):
    """Runs workers inline, or queues them when ``deferred`` is set."""

    def __init__(self, databases: list[str], active: str | None = None, *, deferred: bool = False) -> None:
        self.inspector = _Inspector(databases)
        self.current_connection = object()
        self.current_config = object()
        self.current_provider = SimpleNamespace(
            schema_inspector=self.inspector,
            metadata=SimpleNamespace(db_type="snowflake"),
            capabilities=SimpleNamespace(
                supports_multiple_databases=True,
                supports_cross_database_queries=True,
                supports_stored_procedures=False,
                system_databases=frozenset({"SNOWFLAKE"}),
                default_schema="PUBLIC",
            ),
            dialect=SimpleNamespace(
                format_table_name=lambda schema, table: table if schema == "PUBLIC" else f"{schema}.{table}",
                qualified_name=lambda *parts: ".".join(f'"{part}"' for part in parts),
            ),
        )
        self.active = active
        self.deferred = deferred
        self.queue: list[Any] = []
        self.log = MagicMock()
        self.query_input = SimpleNamespace(text="", cursor_location=(0, 0))
        self._autocomplete_visible = False
        self.shown: list[str] = []

    def _get_effective_database(self) -> str | None:
        return self.active

    def _get_metadata_db_arg(self, database: str | None) -> str | None:
        return database

    def run_worker(self, work: Any, **_kwargs: Any) -> None:
        if self.deferred:
            self.queue.append(work)
        else:
            work()

    def call_from_thread(self, fn: Any, *args: Any) -> None:
        fn(*args)

    def set_timer(self, _delay: float, fn: Any) -> None:
        fn()

    def _start_schema_spinner(self) -> None:
        self._schema_indexing = True

    def _stop_schema_spinner(self) -> None:
        self._schema_indexing = False

    def _show_autocomplete(self, suggestions: list[str], _filter: str) -> None:
        self._autocomplete_visible = True
        self.shown = suggestions

    def _hide_autocomplete(self) -> None:
        self._autocomplete_visible = False

    def drain(self) -> None:
        while self.queue:
            self.queue.pop(0)()

    def type(self, text: str, cursor: int | None = None) -> list[str]:
        cursor = len(text) if cursor is None else cursor
        self.query_input = SimpleNamespace(text=text, cursor_location=(0, cursor))
        self._index_referenced_databases(text)
        suggestions = self._get_autocomplete_suggestions(text, cursor)
        if suggestions:
            self._show_autocomplete(suggestions, "")
        return suggestions

    def loaded(self) -> set[str | None]:
        return {database for kind, database in self.inspector.calls if kind == "tables"}


@pytest.fixture(autouse=True)
def _no_idle_scheduler(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sqlit.domains.shell.app.idle_scheduler.get_idle_scheduler", lambda: None)


def _many(*names: str) -> list[str]:
    return [*names, *(f"FILLER_{i}" for i in range(MAX_EAGER_INDEX_DATABASES + 1))]


def test_large_server_indexes_nothing_until_referenced() -> None:
    host = _Host(_many("SALES", "EVENTS"))
    host._load_schema_cache()

    assert host.loaded() == set()
    assert host._schema_indexing is False
    assert "SALES" in host.type("SELECT * FROM SAL")
    assert host.loaded() == set()

    assert host.type("SELECT * FROM SALES.") == ["PUBLIC", "STAGING"]
    assert host.loaded() == {"SALES"}


def test_small_server_is_still_indexed_up_front() -> None:
    host = _Host(["SALES", "EVENTS", "SNOWFLAKE"])
    host._load_schema_cache()

    assert host.loaded() == {"SALES", "EVENTS"}


def test_active_database_is_indexed_and_others_are_known() -> None:
    host = _Host(_many("SALES", "EVENTS"), active="SALES")
    host._load_schema_cache()

    assert host.loaded() == {"SALES"}
    assert host.type("SELECT * FROM STAGING.") == ["ORDERS"]
    assert host.type("SELECT * FROM SALES.STAGING.") == ["ORDERS"]
    assert host.type("SELECT * FROM events.raw.CL") == ["CLICKS", "CLICKS_V"]
    assert host.loaded() == {"SALES", "EVENTS"}


def test_each_database_is_loaded_once() -> None:
    host = _Host(_many("EVENTS"))
    host._load_schema_cache()
    for text in ("SELECT * FROM EVENTS.", "SELECT * FROM EVENTS.R", "SELECT * FROM EVENTS.RAW."):
        host.type(text)

    assert host.inspector.calls.count(("tables", "EVENTS")) == 1


def test_name_without_a_dot_does_not_trigger_loading() -> None:
    host = _Host(_many("SALES"))
    host._load_schema_cache()
    host.type("SELECT * FROM SALES")

    assert host.loaded() == set()


def test_on_demand_tables_stay_out_of_the_unqualified_list() -> None:
    host = _Host(_many("SALES", "EVENTS"), active="SALES")
    host._load_schema_cache()
    host.type("SELECT * FROM EVENTS.RAW.CLICKS")

    assert not any("CLICKS" in name for name in host.type("SELECT * FROM CLIC"))


def test_loading_placeholder_is_replaced_when_the_database_arrives() -> None:
    host = _Host(_many("EVENTS"), deferred=True)
    host._load_schema_cache()
    host.drain()

    assert host.type("SELECT * FROM EVENTS.") == ["Loading..."]
    host.drain()
    assert host.shown == ["RAW"]


def test_result_for_a_previous_schema_load_is_dropped() -> None:
    host = _Host(_many("EVENTS"), deferred=True)
    host._load_schema_cache()
    host.drain()
    host.type("SELECT * FROM EVENTS.")
    stale = host.queue.pop()
    host._load_schema_cache()
    stale()

    assert "EVENTS" not in host._db_object_cache


def test_failed_load_is_not_retried_and_does_not_stick() -> None:
    host = _Host(_many("EVENTS"))
    host.inspector.failing.add("EVENTS")
    host._load_schema_cache()

    assert host.type("SELECT * FROM EVENTS.") != ["Loading..."]
    host.type("SELECT * FROM EVENTS.R")
    assert host.inspector.calls.count(("tables", "EVENTS")) == 1


def test_join_across_databases_keeps_same_named_tables_apart() -> None:
    host = _Host(_many("SALES", "EVENTS"), active="SALES")
    host._load_schema_cache()
    sql = "SELECT  FROM ORDERS o JOIN EVENTS.RAW.ORDERS e ON o.id = e."

    host.type(sql)
    assert host.type(sql) == ["EVENTS_RAW_ORDERS_ID"]

    prefix = sql + "x AND o."
    host.type(prefix)
    [column] = host.type(prefix)
    assert column.startswith("SALES_")


def test_database_names_are_dropped_with_the_connection() -> None:
    host = _Host(_many("SALES"), deferred=True)
    host._load_schema_cache()
    host.drain()
    assert host._database_names

    host.current_connection = object()
    host._load_schema_cache()
    assert host._database_names == {}


def test_refresh_fetches_database_names_again() -> None:
    host = _Host(_many("SALES"), active="SALES")
    host._load_schema_cache()
    host._load_schema_cache()
    assert host.inspector.calls.count(("databases", None)) == 1

    host._database_names_connection = None  # what refreshing the explorer does
    host._load_schema_cache()
    assert host.inspector.calls.count(("databases", None)) == 2


def test_loading_placeholder_ignores_typed_text_and_is_never_inserted() -> None:
    host = _Host([])
    dropdown = MagicMock()
    dropdown.get_selected.return_value = LOADING_PLACEHOLDER
    host.autocomplete_dropdown = dropdown
    host.query_input = SimpleNamespace(text="SELECT * FROM EVENTS.RAW.CL", cursor_location=(0, 27))

    AutocompleteMixin._show_autocomplete(host, [LOADING_PLACEHOLDER], "CL")
    dropdown.set_items.assert_called_once_with([LOADING_PLACEHOLDER], "")

    host._apply_autocomplete()
    assert host.query_input.text == "SELECT * FROM EVENTS.RAW.CL"
