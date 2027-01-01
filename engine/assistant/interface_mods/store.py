"""
The interface mods of each account (RG-9), off unless interface.mods is true:

    data/<account>/mods/<name>/manifest.json   {name, kind, version, title, description, enabled, updated_at} and,
                                               by kind: reads (a panel), command and template (a command),
                                               template (a status segment)
    data/<account>/mods/<name>/theme.css       a theme's tokens, normalised (":root { ... }", theme.py)
    data/<account>/mods/<name>/panel.html      a panel's page (panel.py)

  listing(settings, user_id)                 every mod of the account, with a theme's tokens
  get(settings, user_id, name)               one of them; KeyError when there is none of that name
  save(settings, user_id, manifest, css, html)   validates and writes one mod (a new version replaces the files; it
                                             stays enabled if it was); ValueError with the reason
  set_enabled(settings, user_id, name, on)   one theme at a time (enabling one disables the others), at most
                                             MAX_PANELS panels and MAX_STATUS status segments; ValueError beyond
  remove(settings, user_id, name)            the mod's folder to CarlEgid's Trash (never deleted)
  enabled_theme(settings, user_id)           the enabled theme's tokens, None without one

The kinds: "theme" (theme.py), "panel" (panel.py), "command" (command.py), "status" (status.py, a status-line
segment). A mod never changes the chat bar: a theme's tokens are not the message box's (theme.py) and the interface
pins the box's own values (interface_mods_theme.js); a panel has its own column beside the chat; a command only adds
an entry to the "/" menu's list; a status segment is a line of text in the top bar.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from engine.assistant.interface_mods import command, panel, status, theme
from engine.core.atomic_write import atomic_write
from engine.core.ids import utc_now_iso

KINDS = ("theme", "panel", "command", "status")
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
VERSION = re.compile(r"^\d{1,4}(\.\d{1,4}){0,2}$")
MAX_MODS = 50
MAX_PANELS = 4                          # enabled at once: each one is a frame beside the chat
MAX_STATUS = 3                          # enabled at once: the top bar's line has room for a few short segments
LIMITS = {"panel": (MAX_PANELS, "panels"), "status": (MAX_STATUS, "status segments")}


def on(settings: Any) -> bool:
    return getattr(getattr(settings, "interface", None), "mods", False) is True


def account(user_id: str | None) -> str:
    return re.sub(r"[^\w-]", "_", user_id or "owner")[:80] or "owner"


def folder(settings: Any, user_id: str | None) -> Path:
    return Path(settings.paths.data_dir) / account(user_id) / "mods"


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
    record = {"name": name, "kind": kind, "version": version, "title": title, "description": description}
    if kind == "panel":
        record["reads"] = panel.check_reads(raw.get("reads"))
    elif kind == "command":
        record["command"], record["template"] = command.check(raw)
    elif kind == "status":
        record["template"] = status.check(raw)
    return record


def read_manifest(path: Path) -> dict:
    record = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(record, dict) or record.get("name") != path.name or record.get("kind") not in KINDS:
        raise ValueError("not a mod's manifest")
    return record


def _read(path: Path) -> dict | None:
    try:
        record = read_manifest(path)
        tokens = theme.parse((path / "theme.css").read_text(encoding="utf-8")) if record["kind"] == "theme" else {}
        if record["kind"] == "panel" and not (path / panel.FILE).is_file():
            return None
    except (OSError, ValueError):
        return None
    return {**record, "enabled": record.get("enabled") is True, "tokens": tokens}


def listing(settings: Any, user_id: str | None) -> list[dict]:
    base = folder(settings, user_id)
    if not base.is_dir():
        return []
    found = (_read(path) for path in sorted(base.iterdir()) if path.is_dir() and NAME.match(path.name))
    return [mod for mod in found if mod]


def _write(path: Path, record: dict, files: dict[str, str] | None = None) -> None:
    path.mkdir(parents=True, exist_ok=True)
    for file, text in (files or {}).items():
        atomic_write(path / file, text)
    clean = {key: value for key, value in record.items() if key != "tokens"}
    atomic_write(path / "manifest.json", json.dumps(clean, ensure_ascii=False, indent=2))


def _files(record: dict, css: str, html: str) -> tuple[dict[str, str], dict[str, str]]:
    """(the kind's files, a theme's tokens); ValueError when they are not valid."""
    if record["kind"] == "theme":
        tokens = theme.parse(css)
        problems = theme.contrast_problems(tokens)
        if problems:
            raise ValueError("contrast under 4.5:1: " + "; ".join(problems[:4]))
        return {"theme.css": theme.render(tokens)}, tokens
    if record["kind"] == "panel":
        return {panel.FILE: panel.check_html(html)}, {}
    return {}, {}


def save(settings: Any, user_id: str | None, manifest: Any, css: str = "", html: str = "") -> dict:
    record = _manifest(manifest)
    files, tokens = _files(record, css, html)
    mods = listing(settings, user_id)
    if record["kind"] == "command":
        other = command.clash(mods, record["name"], record["command"])
        if other:
            raise ValueError(f"/{record['command']} is already the command of the mod {other}")
    path = folder(settings, user_id) / record["name"]
    before = _read(path) if path.is_dir() else None
    if before is None and len(mods) >= MAX_MODS:
        raise ValueError(f"at most {MAX_MODS} mods")
    if before is not None and before["kind"] != record["kind"]:
        raise ValueError(f"{record['name']} is already a mod of the kind {before['kind']}")
    record.update(enabled=bool(before and before["enabled"]), updated_at=utc_now_iso())
    _write(path, record, files)
    return {**record, "tokens": tokens}


def get(settings: Any, user_id: str | None, name: str) -> dict:
    """One mod of the account; KeyError when there is none of that name."""
    mod = _read(folder(settings, user_id) / name) if NAME.match(name or "") else None
    if mod is None:
        raise KeyError(name)
    return mod


def set_enabled(settings: Any, user_id: str | None, name: str, enabled: bool) -> dict:
    mod = get(settings, user_id, name)
    others = [other for other in listing(settings, user_id) if other["name"] != name and other["enabled"]]
    if enabled and mod["kind"] == "theme":
        for other in others:
            if other["kind"] == "theme":
                _write(folder(settings, user_id) / other["name"], {**other, "enabled": False})
    limit, what = LIMITS.get(mod["kind"], (0, ""))
    if enabled and limit and len([o for o in others if o["kind"] == mod["kind"]]) >= limit:
        raise ValueError(f"at most {limit} {what} at once: disable one first")
    mod["enabled"] = enabled
    _write(folder(settings, user_id) / name, mod)
    return mod


def remove(settings: Any, user_id: str | None, name: str) -> None:
    """The mod's folder to CarlEgid's Trash (restorable); OSError when the Trash cannot keep it (then it stays)."""
    from types import SimpleNamespace

    from engine.storage.trash import Trash

    path = folder(settings, user_id) / get(settings, user_id, name)["name"]
    if Trash.for_services(SimpleNamespace(settings=settings)).keep(path, reason="interface mod removed",
                                                                   source="interface mods") is None:
        raise OSError("the mod could not be kept in the Trash")


def enabled_theme(settings: Any, user_id: str | None) -> dict[str, str] | None:
    for mod in listing(settings, user_id):
        if mod["kind"] == "theme" and mod["enabled"]:
            return mod["tokens"]
    return None
