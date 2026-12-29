"""Built-in themes with their own syntax colors apply them to the query editor."""

from __future__ import annotations

import pytest

from sqlit.domains.shell.app.main import SSMSTUI
from sqlit.domains.shell.app.themes import SQLIT_TEXTAREA_THEMES
from sqlit.domains.shell.ui.screens.theme import THEME_LABELS

from .mocks import MockConnectionStore, MockSettingsStore, build_test_services


@pytest.mark.asyncio
@pytest.mark.parametrize("name", SQLIT_TEXTAREA_THEMES)
async def test_editor_uses_the_syntax_colors_of_the_theme(name: str) -> None:
    app = SSMSTUI(
        services=build_test_services(
            connection_store=MockConnectionStore(),
            settings_store=MockSettingsStore({"theme": name}),
        )
    )
    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.theme == name
        assert app.query_input.theme == name
    assert name in THEME_LABELS
