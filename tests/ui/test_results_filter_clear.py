"""An accepted results filter can always be undone."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from sqlit.domains.query.app.multi_statement import MultiStatementResult, StatementResult
from sqlit.domains.query.app.query_service import QueryResult
from sqlit.domains.shell.app.main import SSMSTUI
from sqlit.shared.ui.widgets import ContextFooter

from .mocks import MockConnectionStore, MockSettingsStore, build_test_services

ROWS = [("apple",), ("banana",), ("cherry",)]


@asynccontextmanager
async def _app_with_results(rows: list[tuple[Any, ...]], *, stacked: bool = False) -> AsyncIterator[tuple[SSMSTUI, Any]]:
    app = SSMSTUI(
        services=build_test_services(
            connection_store=MockConnectionStore(),
            settings_store=MockSettingsStore({"theme": "tokyo-night"}),
        )
    )
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        if stacked:
            result = QueryResult(columns=["fruit"], rows=rows, row_count=len(rows), truncated=False)
            statements = [StatementResult(statement=f"select {n}", result=result, success=True) for n in (1, 2)]
            app._display_multi_statement_results(MultiStatementResult(results=statements, completed=True), 0)
        else:
            await app._display_query_results(["fruit"], rows, len(rows), False, 0)
        await pilot.pause()
        app.action_focus_results()
        await pilot.pause()
        yield app, pilot


def _visible(app: SSMSTUI) -> tuple[int, int]:
    """Rows on screen, and rows that copy and export would use."""
    table, _columns, rows, _stacked = app._get_active_results_context()
    assert table is not None
    return table.row_count, len(rows)


async def _press(pilot: Any, *keys: str) -> None:
    for key in keys:
        await pilot.press(key)
        await pilot.pause()


@pytest.mark.asyncio
@pytest.mark.parametrize("stacked", [False, True], ids=["single", "stacked"])
@pytest.mark.parametrize(("search", "matches"), [("ban", 1), ("zzz", 0)], ids=["some-matches", "no-matches"])
async def test_escape_shows_every_row_again(stacked: bool, search: str, matches: int) -> None:
    async with _app_with_results(ROWS, stacked=stacked) as (app, pilot):
        await _press(pilot, "slash", *search, "enter")
        assert _visible(app) == (matches, matches)

        await _press(pilot, "escape")
        assert _visible(app) == (3, 3)


@pytest.mark.asyncio
@pytest.mark.parametrize("stacked", [False, True], ids=["single", "stacked"])
async def test_filtering_again_searches_every_row(stacked: bool) -> None:
    async with _app_with_results(ROWS, stacked=stacked) as (app, pilot):
        await _press(pilot, "slash", *"ban", "enter", "slash")
        assert _visible(app) == (3, 3)

        await _press(pilot, *"cherry", "enter")
        assert _visible(app) == (1, 1)

        await _press(pilot, "escape")
        assert _visible(app) == (3, 3)


@pytest.mark.asyncio
async def test_enter_right_after_typing_keeps_the_filter() -> None:
    rows = [(f"row {n}",) for n in range(2000)]
    async with _app_with_results(rows) as (app, pilot):
        app.action_results_filter()
        app._results_filter_text = "row 1999"
        app._schedule_filter_update()
        app.action_results_filter_accept()
        await pilot.pause(0.3)
        assert _visible(app) == (1, 1)

        await _press(pilot, "escape")
        assert _visible(app) == (2000, 2000)


@pytest.mark.asyncio
async def test_new_results_forget_the_old_filter() -> None:
    async with _app_with_results(ROWS) as (app, pilot):
        await _press(pilot, "slash", *"ban", "enter")
        await app._display_query_results(["n"], [(1,)], 1, False, 0)
        await _press(pilot, "escape")
        assert _visible(app) == (1, 1)
        assert not app._get_input_context().results_filtered


@pytest.mark.asyncio
async def test_escape_still_cancels_a_running_query(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _app_with_results(ROWS) as (app, pilot):
        await _press(pilot, "slash", *"ban", "enter")
        cancelled: list[bool] = []
        monkeypatch.setattr(app, "action_cancel_operation", lambda: cancelled.append(True))
        app.query_executing = True
        await _press(pilot, "escape")
        app.query_executing = False
        assert cancelled
        assert _visible(app) == (1, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("stacked", [False, True], ids=["single", "stacked"])
async def test_footer_offers_show_all_only_while_filtered(stacked: bool) -> None:
    async with _app_with_results(ROWS, stacked=stacked) as (app, pilot):
        for keys, offered in ((["slash", *"ban", "enter"], True), (["escape"], False)):
            await _press(pilot, *keys)
            actions = [binding.action for binding in app.query_one(ContextFooter)._left_bindings]
            assert ("results_filter_clear" in actions) is offered


@pytest.mark.asyncio
async def test_accepting_only_the_fuzzy_prefix_keeps_every_row() -> None:
    async with _app_with_results(ROWS) as (app, pilot):
        await _press(pilot, "slash", "~", "enter")
        assert _visible(app) == (3, 3)
