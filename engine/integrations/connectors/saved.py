"""
The connectors' settings chosen in Settings > Connectors (data/connectors.json, mode 600), over settings.yaml.

    {"todoist": {"enabled": true, "writes": false, "permission": "auto"},
     "nextcloud": {"enabled": true, "url": "https://cloud.example.org", "account": "max", "options": {}}}

load_saved(settings) runs once when the services are built (container.build_services): each saved connector's
values replace the same keys of integrations.connectors.services.<name> in memory, so hub.py reads one section.
save(settings, name, changes) checks the values, applies them at once and writes the file. A secret is never here:
it goes to data/secrets/connector_<name> (config.Credential). `secret_env_var`, `timeout_s` and `ca_file` stay
settings.yaml's (they name files and variables of this computer), and so do the options the panel does not edit
(the named profiles of S3, profiles.py; an option the entry's form does not show): a save never drops them.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.integrations.connectors import catalog
from engine.integrations.connectors.config import PERMISSIONS
from engine.integrations.connectors.spec import NATIVE

FILE_NAME = "connectors.json"
SECTION = "connectors"
EDITABLE = ("enabled", "url", "account", "writes", "permission", "verify_tls", "options")
OPTION_NAME = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
MAX_TEXT = 500
MAX_OPTIONS = 20
STRUCTURED = ("profiles",)


def saved_path(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / FILE_NAME


def _read(path: Path) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(name).lower(): values for name, values in data.items()
            if isinstance(values, dict) and catalog.get(str(name)) is not None}


def _services(settings: Any) -> dict[str, Any]:
    section = settings.integrations.setdefault(SECTION, {})
    services = section.get("services")
    if not isinstance(services, dict):
        services = section["services"] = {}
    return services


def merged(name: str, current: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """
    A connector's settings with saved values over them. The saved options replace only the options the panel edits
    (panel.option_names); the others stay settings.yaml's: the structured ones (the S3 profiles) and the plain ones
    the panel does not show (an S3 endpoint, style or account_id), so a save from the panel never drops them.
    """
    from engine.integrations.connectors.panel import option_names

    result = {**current, **values}
    old = current.get("options") if isinstance(current.get("options"), dict) else {}
    spec = catalog.get(name)
    if isinstance(values.get("options"), dict) and old:
        editable = set(option_names(spec)) if spec is not None else set()
        kept = {key: value for key, value in old.items() if isinstance(value, dict) or key not in editable}
        result["options"] = {**kept, **values["options"]}
    return result


def load_saved(settings: Any) -> int:
    """The connectors saved from the interface over the configuration; how many there were (0: nothing changed)."""
    saved = _read(saved_path(settings))
    if not saved:
        return 0
    services = _services(settings)
    for name, values in saved.items():
        current = services.get(name) if isinstance(services.get(name), dict) else {}
        services[name] = merged(name, current, {key: values[key] for key in EDITABLE if key in values})
    return len(saved)


def _text(name: str, value: Any) -> str:
    if not isinstance(value, str) or len(value) > MAX_TEXT or any(ord(char) < 32 for char in value):
        raise ValueError(msg("Invalid value for {field}", field=name))
    return value.strip()


def check(name: str, changes: dict[str, Any]) -> dict[str, Any]:
    """The checked values of a change (ValueError naming the field when one is wrong)."""
    spec = catalog.get(name)
    if spec is None:
        raise LookupError(name)
    values: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in EDITABLE or value is None:
            continue
        if key in ("enabled", "writes", "verify_tls"):
            if not isinstance(value, bool):
                raise ValueError(msg("Invalid value for {field}", field=key))
            values[key] = value
        elif key == "permission":
            if value not in PERMISSIONS:
                raise ValueError(msg("Invalid value for {field}", field=key))
            values[key] = value
        elif key == "options":
            if not isinstance(value, dict) or len(value) > MAX_OPTIONS:
                raise ValueError(msg("Invalid value for {field}", field=key))
            options = {}
            for option, item in value.items():
                if option in STRUCTURED:                     # settings.yaml's (the panel shows them, never edits)
                    continue
                if not OPTION_NAME.match(str(option)) or not isinstance(item, (str, int, float, bool)):
                    raise ValueError(msg("Invalid value for {field}", field=f"options.{option}"))
                options[str(option)] = _text(f"options.{option}", item) if isinstance(item, str) else item
            values[key] = {option: item for option, item in options.items() if item != ""}
        else:
            values[key] = _text(key, value)
    url = values.get("url", "")
    if url and not re.match(r"^(https?|unix)://", url):
        raise ValueError(msg("Invalid value for {field}", field="url"))
    if values.get("writes") and spec.read_only:
        raise ValueError(msg("{name} is read-only in CarlEgid: its writes cannot be turned on", name=spec.label))
    if values.get("enabled") and spec.status != NATIVE:
        raise ValueError(msg("{name} is planned, not written yet", name=spec.label))
    return values


def save(settings: Any, name: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Checks a change, applies it now (settings in memory) and keeps it for the next starts; the values saved."""
    name = str(name or "").strip().lower()
    values = check(name, changes)
    path = saved_path(settings)
    saved = _read(path)
    saved[name] = {**saved.get(name, {}), **values}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(saved, indent=1, sort_keys=True))
    os.replace(temporary, path)
    services = _services(settings)
    current = services.get(name) if isinstance(services.get(name), dict) else {}
    services[name] = merged(name, current, values)
    return saved[name]
