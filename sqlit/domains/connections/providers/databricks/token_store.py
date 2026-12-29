"""Keyring storage for Databricks browser (U2M) logins."""

from __future__ import annotations

import json
from typing import Any, NamedTuple

from sqlit.domains.connections.app.credentials import KEYRING_SERVICE_NAME


class StoredToken(NamedTuple):
    access_token: str
    refresh_token: str


class KeyringTokenStore:
    """Implements the connector's OAuthPersistence interface on the OS keyring.

    sqlit opens a connection per query, partly from a separate process, and the
    connector starts a browser login for each one unless tokens are persisted.
    Without a usable keyring nothing is stored and the browser login repeats.
    """

    def __init__(self, server_hostname: str) -> None:
        self._key = f"databricks-oauth:{server_hostname}"

    def read(self, hostname: str = "") -> StoredToken | None:
        try:
            import keyring

            data = json.loads(keyring.get_password(KEYRING_SERVICE_NAME, self._key) or "")
            return StoredToken(data["access_token"], data["refresh_token"])
        except Exception:
            return None

    def persist(self, hostname: str, oauth_token: Any) -> None:
        refresh_token = oauth_token.refresh_token
        if not refresh_token:
            # A refresh response may omit the refresh token, meaning it is unchanged.
            previous = self.read()
            refresh_token = previous.refresh_token if previous else None
        try:
            import keyring

            value = json.dumps({"access_token": oauth_token.access_token, "refresh_token": refresh_token})
            keyring.set_password(KEYRING_SERVICE_NAME, self._key, value)
        except Exception:
            pass

    def clear(self) -> None:
        try:
            import keyring

            keyring.delete_password(KEYRING_SERVICE_NAME, self._key)
        except Exception:
            pass
