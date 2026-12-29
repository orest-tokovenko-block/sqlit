"""Databricks browser logins are remembered between connections."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from sqlit.domains.connections.providers.databricks.token_store import KeyringTokenStore
from tests.helpers import ConnectionConfig
from tests.unit.test_databricks_adapter import _fake_databricks_sql


@pytest.fixture
def secrets(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    stored: dict[tuple[str, str], str] = {}
    fake = SimpleNamespace(
        get_password=lambda service, key: stored.get((service, key)),
        set_password=lambda service, key, value: stored.__setitem__((service, key), value),
        delete_password=lambda service, key: stored.pop((service, key)),
    )
    monkeypatch.setitem(sys.modules, "keyring", fake)
    return stored


def _token(access: str, refresh: str | None) -> SimpleNamespace:
    return SimpleNamespace(access_token=access, refresh_token=refresh)


def _connect(connect: MagicMock, modules: dict) -> None:
    with patch.dict(sys.modules, modules):
        from sqlit.domains.connections.providers.databricks.adapter import DatabricksAdapter

        options = {"http_path": "/sql/1.0/warehouses/x", "auth_type": "oauth-u2m"}
        DatabricksAdapter().connect(ConnectionConfig(name="t", db_type="databricks", server="host", options=options))


def test_login_is_shared_between_stores_for_one_host(secrets: dict) -> None:
    KeyringTokenStore("host").persist("https://host/", _token("a", "r"))

    assert KeyringTokenStore("host").read("https://host/") == ("a", "r")
    assert KeyringTokenStore("other").read() is None


def test_refresh_without_a_new_refresh_token_keeps_the_old_one(secrets: dict) -> None:
    store = KeyringTokenStore("host")
    store.persist("", _token("a", "r"))
    store.persist("", _token("b", None))

    assert store.read() == ("b", "r")


def test_unusable_keyring_does_not_break_login(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "keyring", None)
    store = KeyringTokenStore("host")

    store.persist("", _token("a", "r"))
    store.clear()
    assert store.read() is None


def test_rejected_login_is_cleared_and_retried_once(secrets: dict) -> None:
    KeyringTokenStore("host").persist("", _token("a", "revoked"))
    connect, modules = _fake_databricks_sql()
    connect.side_effect = [KeyError("access_token"), MagicMock()]

    _connect(connect, modules)

    assert connect.call_count == 2
    assert secrets == {}


@pytest.mark.parametrize("error", [KeyError("access_token"), OSError("offline")])
def test_other_failures_are_not_retried(secrets: dict, error: Exception) -> None:
    if isinstance(error, OSError):
        KeyringTokenStore("host").persist("", _token("a", "r"))
    before = dict(secrets)
    connect, modules = _fake_databricks_sql()
    connect.side_effect = error

    with pytest.raises(type(error)):
        _connect(connect, modules)
    assert connect.call_count == 1
    assert secrets == before
