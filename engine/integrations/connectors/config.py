"""
One connector's configuration (settings integrations.connectors.services.<name>) and its credential.

    integrations:
      connectors:
        services:
          todoist:
            enabled: true                 # off (the default) = no tool, no connection, no name lookup
            writes: false                 # true = the operations that change something are offered too (each one
                                          # confirmed in a dialog every time); false = read-only
            permission: ask               # ask | auto: the reads' permission policy (the writes always ask)
            secret_env_var: ""            # "" = CARLEGID_CONNECTOR_TODOIST; else data/secrets/connector_todoist
          nextcloud:
            enabled: true
            url: https://cloud.example.org   # a self-hosted service: the address the owner typed
            account: max                  # the user name (basic sign-in, WebDAV paths)

The credential is read when a call needs it, from the environment variable or the protected file (mode 600), never
from settings.yaml. It is either the token itself (a personal access token, an API key, an app password) or an OAuth
refresh record, JSON {"client_id": ..., "client_secret": ..., "refresh_token": ...}: the connector then asks the
service's token endpoint for short-lived access tokens, kept in memory only.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.integrations.channels.common import SecretStore

ENV_PREFIX = "CARLEGID_CONNECTOR_"
PERMISSIONS = ("ask", "auto")


@dataclass(frozen=True)
class ServiceConfig:
    name: str
    enabled: bool = False
    url: str = ""
    account: str = ""
    secret_env_var: str = ""
    writes: bool = False
    permission: str = "ask"
    timeout_s: float = 30.0
    verify_tls: bool = True
    ca_file: str = ""
    options: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_settings(cls, name: str, values: Any) -> "ServiceConfig":
        values = values if isinstance(values, dict) else {}
        permission = str(values.get("permission") or "ask").strip().lower()
        try:
            timeout = float(values.get("timeout_s") or 30.0)
        except (TypeError, ValueError):
            timeout = 30.0
        return cls(name=name, enabled=values.get("enabled") is True, url=str(values.get("url") or "").strip(),
                   account=str(values.get("account") or "").strip(),
                   secret_env_var=str(values.get("secret_env_var") or "").strip(),
                   writes=values.get("writes") is True,
                   permission=permission if permission in PERMISSIONS else "ask",
                   timeout_s=min(max(timeout, 1.0), 300.0), verify_tls=values.get("verify_tls") is not False,
                   ca_file=str(values.get("ca_file") or "").strip(),
                   options=dict(values.get("options") or {}) if isinstance(values.get("options"), dict) else {})

    @property
    def env_var(self) -> str:
        return self.secret_env_var or ENV_PREFIX + re.sub(r"[^A-Z0-9]", "_", self.name.upper())

    def oauth_endpoint(self, template: str) -> str:
        """
        An OAuth endpoint of the catalogue with its placeholders filled: {tenant} (default common) and the other
        options (plain names only: they sit in a host or a path), {url} = the owner's address of a self-hosted service
        (Salesforce's My Domain). ConnectorError when an option is not a plain name or the result is not https.
        """
        from engine.integrations.connectors.spec import ConnectorError, option_value

        names = set(re.findall(r"\{(\w+)\}", template))
        values = {"tenant": "common", **{key: value for key, value in self.options.items() if value not in (None, "")}}
        filled = {name: self.url.rstrip("/") if name == "url" else option_value(name, values.get(name, ""))
                  for name in names}
        endpoint = template.format(**filled)
        if not endpoint.startswith("https://"):
            raise ConnectorError(f"{self.name}: the OAuth endpoint is not an https address", kind="refused")
        return endpoint


class Credential:
    """The secret of one connector: the token, or an OAuth refresh record (see the module docstring)."""

    def __init__(self, config: ServiceConfig, secrets_dir: Path):
        self.store = SecretStore(Path(secrets_dir), f"connector_{config.name}", config.env_var)

    def configured(self) -> bool:
        return self.store.source() is not None

    def raw(self) -> str:
        return self.store.token()

    def refresh_record(self) -> dict[str, str] | None:
        """The OAuth refresh record, None when the secret is a plain token."""
        value = self.raw()
        if not value.startswith("{"):
            return None
        try:
            data = json.loads(value)
        except ValueError:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("refresh_token"), str):
            return None
        return {key: str(data.get(key) or "") for key in ("client_id", "client_secret", "refresh_token")}

    def source(self) -> str:
        """Where the secret comes from, for the status (never its value): env | file | none."""
        return self.store.source() or "none"
