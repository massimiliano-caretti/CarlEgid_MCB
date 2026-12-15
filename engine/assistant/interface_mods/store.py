"""
The interface mods of each account (RG-9), off unless interface.mods is true:

    data/<account>/mods/<name>/manifest.json   {name, kind, version, title, description, enabled, updated_at}
    data/<account>/mods/<name>/theme.css       a theme's tokens, normalised (":root { ... }", theme.py)

  listing(settings, user_id)                 every mod of the account, with a theme's tokens
  save(settings, user_id, manifest, css)     validates and writes one mod (a new version replaces the files; it stays
                                             enabled if it was); ValueError with the reason
  set_enabled(settings, user_id, name, on)   only one theme is enabled at a time: enabling one disables the others
  remove(settings, user_id, name)            the mod's folder to CarlEgid's Trash (never deleted)
  enabled_theme(settings, user_id)           the enabled theme's tokens, None without one

Only the "theme" kind exists for now (panel, slash command and status-line segment are later slices of RG-9). A mod
never changes the chat bar: its tokens are not the message box's (theme.py), and the interface pins the message box's
own values (interface/js/components/interface_mods_theme.js).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from engine.assistant.interface_mods import theme
from engine.core.atomic_write import atomic_write
from engine.core.ids import utc_now_iso

KINDS = ("theme",)
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
VERSION = re.compile(r"^\d{1,4}(\.\d{1,4}){0,2}$")
MAX_MODS = 50


def on(settings: Any) -> bool:
    return getattr(getattr(settings, "interface", None), "mods", False) is True


def _account(user_id: str | None) -> str:
    return re.sub(r"[^\w-]", "_", user_id or "owner")[:80] or "owner"


def folder(settings: Any, user_id: str | None) -> Path:
    return Path(settings.paths.data_dir) / _account(user_id) / "mods"


def _manifest(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("the manifest must be an object")
    name, kind, version = str(raw.get("name") or ""), str(raw.get("kind") or ""), str(raw.get("version") or "")
    if not NAME.match(name):
        raise ValueError("name: lower-case letters, digits and dashes, at most 40")
    if kind not in KINDS:
        raise ValueError(f"kind: one of {', '.join(KINDS)}")
    if not VERSION.match(version):
        raise ValueError("version: like 1 or 1.2 or 1.2.3")
    title = str(raw.get("title") or name).strip()[:80]
    description = str(raw.get("description") or "").strip()[:300]
    return {"name": name, "kind": kind, "version": version, "title": title, "description": description}


def _read(path: Path) -> dict | None:
    try:
        record = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        tokens = theme.parse((path / "theme.css").read_text(encoding="utf-8")) if record.get("kind") == "theme" else {}
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("name") != path.name:
        return None
    return {**record, "enabled": record.get("enabled") is True, "tokens": tokens}


def listing(settings: Any, user_id: str | None) -> list[dict]:
    base = folder(settings, user_id)
    if not base.is_dir():
        return []
    found = (_read(path) for path in sorted(base.iterdir()) if path.is_dir() and NAME.match(path.name))
    return [mod for mod in found if mod]


def _write(path: Path, record: dict, css: str | None = None) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if css is not None:
        atomic_write(path / "theme.css", css)
    clean = {key: value for key, value in record.items() if key != "tokens"}
    atomic_write(path / "manifest.json", json.dumps(clean, ensure_ascii=False, indent=2))


def save(settings: Any, user_id: str | None, manifest: Any, css: str) -> dict:
    record = _manifest(manifest)
    tokens = theme.parse(css)
    problems = theme.contrast_problems(tokens)
    if problems:
        raise ValueError("contrast under 4.5:1: " + "; ".join(problems[:4]))
    path = folder(settings, user_id) / record["name"]
    before = _read(path) if path.is_dir() else None
    if before is None and len(listing(settings, user_id)) >= MAX_MODS:
        raise ValueError(f"at most {MAX_MODS} mods")
    record.update(enabled=bool(before and before["enabled"]), updated_at=utc_now_iso())
    _write(path, record, theme.render(tokens))
    return {**record, "tokens": tokens}


def _get(settings: Any, user_id: str | None, name: str) -> dict:
    mod = _read(folder(settings, user_id) / name) if NAME.match(name or "") else None
    if mod is None:
        raise KeyError(name)
    return mod


def set_enabled(settings: Any, user_id: str | None, name: str, enabled: bool) -> dict:
    mod = _get(settings, user_id, name)
    if enabled and mod["kind"] == "theme":
        for other in listing(settings, user_id):
            if other["name"] != name and other["kind"] == "theme" and other["enabled"]:
                _write(folder(settings, user_id) / other["name"], {**other, "enabled": False})
    mod["enabled"] = enabled
    _write(folder(settings, user_id) / name, mod)
    return mod


def remove(settings: Any, user_id: str | None, name: str) -> None:
    """The mod's folder to CarlEgid's Trash (restorable); OSError when the Trash cannot keep it (then it stays)."""
    from types import SimpleNamespace

    from engine.storage.trash import Trash

    path = folder(settings, user_id) / _get(settings, user_id, name)["name"]
    if Trash.for_services(SimpleNamespace(settings=settings)).keep(path, reason="interface mod removed",
                                                                   source="interface mods") is None:
        raise OSError("the mod could not be kept in the Trash")


def enabled_theme(settings: Any, user_id: str | None) -> dict[str, str] | None:
    for mod in listing(settings, user_id):
        if mod["kind"] == "theme" and mod["enabled"]:
            return mod["tokens"]
    return None
