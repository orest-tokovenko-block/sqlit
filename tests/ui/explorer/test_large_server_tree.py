"""The explorer stays usable on servers with thousands of databases."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from sqlit.domains.explorer.domain.tree_nodes import FolderNode, TableNode
from sqlit.domains.explorer.ui.tree import loaders
from sqlit.domains.shell.app.main import SSMSTUI

from ..mocks import MockConnectionStore, MockSettingsStore, build_test_services, create_test_connection


def _connected_app() -> SSMSTUI:
    from sqlit.domains.connections.providers.catalog import get_provider

    connection = create_test_connection("server", "mysql")
    app = SSMSTUI(
        services=build_test_services(
            connection_store=MockConnectionStore([connection]),
            settings_store=MockSettingsStore({"theme": "tokyo-night"}),
        )
    )
    provider = get_provider("mysql")
    app._session = SimpleNamespace(provider=provider, connection=object(), config=connection, close=lambda: None)
    app.current_provider = provider
    app.current_config = connection
    app._load_schema_cache = lambda: None
    return app


def _add_databases(app: SSMSTUI, names: list[str]):
    app.current_connection = object()
    connection = app.object_tree.root.children[0]
    connection.remove_children()
    databases = connection.add("Databases", data=FolderNode(folder_type="databases"))
    loaders.on_folder_loaded(app, databases, None, "databases", names)
    connection.expand()
    databases.expand()
    return databases


@pytest.mark.asyncio
async def test_object_folders_are_added_when_a_database_is_expanded() -> None:
    app = _connected_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        databases = _add_databases(app, ["app", "logs"])
        await pilot.pause()
        app_db, logs_db = databases.children
        assert app_db.allow_expand
        assert not app_db.children

        app_db.expand()
        await pilot.pause()
        labels = [str(child.label) for child in app_db.children]
        assert "Tables" in labels
        assert not logs_db.children

        app_db.collapse()
        await pilot.pause()
        app_db.expand()
        await pilot.pause()
        assert [str(child.label) for child in app_db.children] == labels


@pytest.mark.asyncio
async def test_previously_expanded_folder_is_restored_and_loaded() -> None:
    app = _connected_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        requested: list[tuple[str | None, str]] = []
        app._load_folder_async = lambda _node, data: requested.append((data.database, data.folder_type))
        databases = _add_databases(app, ["app"])
        await pilot.pause()
        app_db = databases.children[0]
        path = loaders.expansion_state.get_node_path(app, app_db)
        app._expanded_paths = {path, f"{path}/folder:tables"}

        app_db.expand()
        await pilot.pause()
        await pilot.pause()
        assert requested == [("app", "tables")]


@pytest.mark.asyncio
async def test_filter_keeps_loaded_tables_and_restores_everything() -> None:
    app = _connected_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        databases = _add_databases(app, ["app", "logs", "metrics"])
        await pilot.pause()
        databases.children[0].expand()
        await pilot.pause()
        databases.children[0].children[0].add_leaf("orders", data=TableNode(database="app", schema="", name="orders"))
        app.action_focus_explorer()
        await pilot.pause()

        await pilot.press("slash", *"orderz", "backspace", "s")
        await pilot.pause()
        assert app.object_tree.cursor_node.label.plain == "orders"

        await pilot.press("escape")
        await pilot.pause()
        databases = app.object_tree.root.children[0].children[0]
        assert [child.data.name for child in databases.children] == ["app", "logs", "metrics"]
        assert str(databases.children[0].children[0].children[0].label) == "orders"


@pytest.mark.asyncio
async def test_filter_without_matches_does_not_reload_databases() -> None:
    app = _connected_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        requested: list[str] = []
        app._load_folder_async = lambda _node, data: requested.append(data.folder_type)
        _add_databases(app, ["app", "logs"])
        app.action_focus_explorer()
        await pilot.pause()
        requested.clear()

        await pilot.press("slash", *"zz", "backspace", "backspace", *"lo", "enter", "escape")
        await pilot.pause()
        assert requested == []
        databases = app.object_tree.root.children[0].children[0]
        assert [child.data.name for child in databases.children] == ["app", "logs"]


@pytest.mark.asyncio
async def test_opening_a_match_expands_it() -> None:
    app = _connected_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        _add_databases(app, ["app", "logs"])
        app.action_focus_explorer()
        await pilot.pause()

        await pilot.press("slash", *"logs", "enter")
        await pilot.pause()
        assert not app.object_tree.cursor_node.children

        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        node = app.object_tree.cursor_node
        assert node.data.name == "logs"
        assert node.is_expanded
        assert "Tables" in [str(child.label) for child in node.children]
