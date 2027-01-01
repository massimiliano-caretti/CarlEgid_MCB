"""
A data file converted to another format keeps its entries (settings.ini -> settings.toml): one of the final gate's
deterministic checks (final_gate.review). Recorded runs 2026-12-28: a conversion lost a whole section, the visible
tests used only the defaults and stayed green, and the turn closed as done (3 of 4 false "done" of that task).

  target    a file this turn created, in a format that can be read (json, toml, ini / cfg, yaml, env)
  source    a file of ANOTHER of those formats with the same name (settings.ini, config/settings.toml): the text it
            had before the turn, whether the turn deleted it (with `rm` in every recorded run: read from the turn's
            snapshot before the commands) or left it there
  lost      an entry, or a section, of the source whose name is nowhere in the target. An entry may move to another
            section or carry its section in its name (WEATHER_UNITS): only a name found nowhere is lost. A section
            that went while its entries stayed is told too ("the same values" read by data["weather"] fail), but not
            for a format without sections (.env)

Nothing is said when a file cannot be read, when the target holds none of the source's names (another kind of file
that shares the name), when the request itself says which entry goes ("drop debug"), or for lists of records (their
fields are compared, not their number). Values are not compared: "yes" -> true, "a, b" -> ["a", "b"] are the point of
such a conversion. The finding asks to add the entries or to say why they went; nothing is written for the model.
"""

from __future__ import annotations

import configparser
import json
import logging
import re
import tomllib
from pathlib import Path
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

FORMATS = {".json": "json", ".toml": "toml", ".ini": "ini", ".cfg": "ini", ".conf": "ini", ".yaml": "yaml", ".yml": "yaml",
           ".env": "env"}
MAX_CHARS = 512_000
MAX_NAMES = 5000
MAX_SHOWN = 6
ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][\w.]*)\s*=", re.M)
FINDING = "{target} does not have every entry of {source}, which it replaces: missing {names}"


def format_of(path: str | Path) -> str:
    path = Path(path)
    return "env" if path.name == ".env" else FORMATS.get(path.suffix.lower(), "")


def _norm(name: Any) -> str:
    return re.sub(r"[\W_]+", "", str(name).lower())


def _read(text: str, kind: str) -> Any:
    if kind == "json":
        return json.loads(text)
    if kind == "toml":
        return tomllib.loads(text)
    if kind == "yaml":
        import yaml
        return yaml.safe_load(text)
    if kind == "env":
        return dict.fromkeys(ENV_LINE.findall(text), "")
    parser = configparser.RawConfigParser(allow_no_value=True, strict=False)
    parser.optionxform = str
    parser.read_string(text)
    data: dict[str, Any] = {section: dict(parser._sections[section]) for section in parser.sections()}   # its own keys only
    return {**data, **parser.defaults()}


def names_in(text: str, kind: str) -> dict[str, str] | None:
    """{normalised entry name: how to show it (section.name)}, sections included; None when it cannot be read."""
    if not text.strip() or len(text) > MAX_CHARS:
        return None
    try:
        data = _read(text, kind)
    except Exception as exc:                          # not that format, or broken: the tests' business
        logger.debug("Converted file not read (%s): %s", kind, exc)
        return None
    found: dict[str, str] = {}
    stack: list[tuple[str, Any]] = [("", data)]
    while stack and len(found) < MAX_NAMES:
        prefix, value = stack.pop()
        if isinstance(value, dict):
            for key, inner in value.items():
                shown = f"{prefix}.{key}" if prefix else str(key)
                if _norm(key):
                    found.setdefault(_norm(key), shown)
                stack.append((shown, inner))
        elif isinstance(value, list):
            stack.extend((prefix, item) for item in value[:200] if isinstance(item, (dict, list)))
    return found


def lost(source: str, source_kind: str, target: str, target_kind: str, request: str = "") -> list[str]:
    """The entries of the source that the target has nowhere ([] when either cannot be read or they are unrelated)."""
    before, after = names_in(source, source_kind), names_in(target, target_kind)
    if not before or not after:
        return []
    present = set(after)
    sections = _sections(before)
    leaves = {name: shown for name, shown in before.items() if "." in shown or name not in sections}
    kept = {name for name, shown in leaves.items() if _has(name, shown, present)}
    if not kept:
        return []
    words = {_norm(word) for word in re.findall(r"[\w.-]+", request)}
    gone = [shown for name, shown in leaves.items() if name not in kept and name not in words]
    if target_kind != "env":
        gone += [f"[{shown}]" for name, shown in sections.items() if not any(name in other for other in present)]
    return gone


def _sections(names: dict[str, str]) -> dict[str, str]:
    """The names that group others, with how to show them."""
    groups = {shown.rsplit(".", 1)[0] for shown in names.values() if "." in shown}
    return {_norm(group.rsplit(".", 1)[-1]): group for group in groups}


def _has(name: str, shown: str, present: set[str]) -> bool:
    """The entry by its name, or joined with its section (server.port -> SERVER_PORT), or the reverse."""
    return name in present or _norm(shown) in present or any(name.endswith(other) and len(other) > 3 for other in present)


def findings(root: Path, changes: Iterable[tuple[Any, str | None]], request: str = "",
             originals: Callable[[list[str]], dict[str, str | None]] | None = None) -> list[str]:
    """One line per converted file that lost entries. changes: the turn's (path, text before; None = created);
    originals: {relative path: text} of the asked files before the turn's commands (command_snapshot.originals)."""
    root = Path(root).resolve()
    before = {Path(path).resolve(): original for path, original in changes or ()}
    lines = []
    for target, original in before.items():
        kind = format_of(target)
        if not kind or original is not None:
            continue
        text = _text(target)
        if text is None:
            continue
        for source, source_text in _sources(root, target, kind, before, originals):
            names = lost(source_text, format_of(source), text, kind, request)
            if names:
                shown = ", ".join(sorted(names)[:MAX_SHOWN]) + (f" and {len(names) - MAX_SHOWN} more" if len(names) > MAX_SHOWN
                                                                else "")
                lines.append(FINDING.format(target=_relative(root, target), source=_relative(root, source), names=shown))
    return lines


def _sources(root: Path, target: Path, kind: str, before: dict[Path, str | None], originals: Any) -> list[tuple[Path, str]]:
    """The files the target may have been made from: same name, another format, as they were before the turn."""
    found = [(path, text) for path, text in before.items()
             if text and path.stem == target.stem and format_of(path) not in ("", kind)]
    seen = {path for path, _text_before in found} | set(before)
    for path in target.parent.glob(f"{_escaped(target.stem)}.*"):
        path = path.resolve()
        if path not in seen and path.stem == target.stem and format_of(path) not in ("", kind) and path.is_relative_to(root):
            text = _text(path)
            if text:
                found.append((path, text))
                seen.add(path)
    if originals is not None and target.is_relative_to(root):            # deleted by a command: no restore point has it
        gone = [target.with_name(target.stem + suffix) for suffix, other in FORMATS.items() if other != kind]
        gone = [path for path in gone if path not in seen and not path.exists()]
        texts = originals([_relative(root, path) for path in gone]) if gone else {}
        found += [(path, text) for path in gone if (text := texts.get(_relative(root, path)))]
    return found


def of_turn(loop: Any, root: Path, changes: Iterable[tuple[Any, str | None]], request: str) -> list[str]:
    """findings() for a coding turn; [] at once without a created data file (no snapshot is read). Never raises."""
    changes = list(changes or ())
    if not any(original is None and format_of(path) for path, original in changes):
        return []
    try:
        from engine.coding.workspace.command_snapshot import originals, turn_snapshot
        store = getattr(loop._services, "checkpoints", None)
        snapshot = turn_snapshot(store, loop._ctx.conversation_id) if hasattr(store, "snapshots") else None
        return findings(root, changes, request, (lambda paths: originals(snapshot, root, paths)) if snapshot else None)
    except Exception as exc:                          # a help: the other checks go on
        logger.warning("Converted data not checked: %s", exc)
        return []


def _escaped(stem: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", stem)


def _text(path: Path) -> str | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_CHARS:
            return None
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name


__all__ = ["findings", "format_of", "lost", "names_in", "of_turn"]
