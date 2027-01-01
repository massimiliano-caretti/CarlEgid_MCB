"""
The address and API key of each remote model endpoint (remote_models.endpoints.<name>) live in the secret store, never
in a versioned file.

Where they are read from (the first one set wins, per field):
    1. the environment variables CARLEGID_REMOTE_MODEL_<NAME>_URL and CARLEGID_REMOTE_MODEL_<NAME>_KEY;
    2. the protected file data/secrets/remote_model_<name> (mode 600 / an owner-only ACL on Windows), JSON
       {"base_url": ..., "api_key": ...}, written by PUT /api/models/remote/<name>/secret;
    3. for the address only: remote_models.endpoints.<name>.base_url (config/settings.local.yaml).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable

ENV_PREFIX = "CARLEGID_REMOTE_MODEL_"


def _env_name(endpoint: str, field: str) -> str:
    return f"{ENV_PREFIX}{re.sub(r'[^A-Z0-9]', '_', endpoint.upper())}_{field}"


def store(settings: Any, endpoint: str):
    """The protected file of one endpoint (the environment variables are read by read())."""
    from engine.integrations.channels.common import SecretStore

    return SecretStore(Path(settings.paths.data_dir) / "secrets", f"remote_model_{endpoint}", "")


def _record(settings: Any, endpoint: str) -> dict[str, str]:
    try:
        data = json.loads(store(settings, endpoint).token() or "{}")
    except ValueError:
        return {}
    return {key: str(data.get(key) or "") for key in ("base_url", "api_key")} if isinstance(data, dict) else {}


def read(settings: Any, endpoint: str) -> tuple[str, str]:
    """(base_url, api_key) of the endpoint; "" for what is not stored."""
    record = _record(settings, endpoint)
    base_url = os.environ.get(_env_name(endpoint, "URL"), "").strip() or record.get("base_url", "")
    api_key = os.environ.get(_env_name(endpoint, "KEY"), "").strip() or record.get("api_key", "")
    return base_url.strip(), api_key.strip()


def reader(settings: Any) -> Callable[[str], tuple[str, str]]:
    """The `credentials` callable of the backend."""
    return lambda endpoint: read(settings, endpoint)


def save(settings: Any, endpoint: str, base_url: str | None = None, api_key: str | None = None) -> None:
    """Stores the fields given (None = kept as stored; "" = removed)."""
    record = _record(settings, endpoint)
    if base_url is not None:
        record["base_url"] = base_url.strip()
    if api_key is not None:
        record["api_key"] = api_key.strip()
    record = {key: value for key, value in record.items() if value}
    if record:
        store(settings, endpoint).save(json.dumps(record))
    else:
        store(settings, endpoint).delete()


def delete(settings: Any, endpoint: str) -> None:
    store(settings, endpoint).delete()


def sources(settings: Any, endpoint: str) -> dict[str, str | None]:
    """Where each field comes from: "env", "file" or None (shown in the status, never the values)."""
    record = _record(settings, endpoint)
    return {field: "env" if os.environ.get(_env_name(endpoint, env), "").strip() else ("file" if record.get(field) else None)
            for field, env in (("base_url", "URL"), ("api_key", "KEY"))}


__all__ = ["ENV_PREFIX", "delete", "read", "reader", "save", "sources", "store"]
