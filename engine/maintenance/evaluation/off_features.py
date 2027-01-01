"""
The registry of what is OFF (TODO.md LAUNCH PLAN rule R8, L0.4; the owner, 2026-10-26: a rejected feature is switched
off, never deleted, and "which things are off" must always have a complete answer).

Generated, never hand-written: every setting of the settings dataclasses (engine/core/settings, walked from the root
Settings, then the typed shape of every integrations.<name> section, integration_sections.py) whose DEFAULT is off --
a bool False, or a string "off" / "never" -- with what it does (its comment in
config/settings.yaml, the user-facing one, else its comment in the dataclass) and its status from eval/off_status.yaml
({setting: {status, item, result, on_when}}; a setting not listed there is "not evaluated yet"). docs/OFF_FEATURES.md
is the output; CI fails when the committed file differs from a fresh generation (scripts/dev/off_features.py
--check), so a new off setting cannot be left out.

Statuses: not evaluated yet | waiting for its A/B | waiting for its GPU run | waiting for its live check | opt-in by
design | measured, adopted (switched on in config/settings.yaml after a trial, scripts/trials/adopt.py) | measured, not
adopted | research only | off by the owner's decision | off until a dependency is installed. A setting off in the code
but on in config/settings.yaml (what an install runs with) says so in its Default cell.
"""

from __future__ import annotations

import dataclasses
import inspect
import re
from pathlib import Path

from engine.maintenance.evaluation import plans

ROOT = plans.ROOT
YAML_FILE = ROOT / "config" / "settings.yaml"
STATUS_FILE = ROOT / "eval" / "off_status.yaml"
OUTPUT = ROOT / "docs" / "OFF_FEATURES.md"
OFF_STRINGS = ("off", "never")
DEFAULT_STATUS = "not evaluated yet"
KEY = re.compile(r"^(?P<indent>\s*)(?P<key>[A-Za-z_][\w]*):(?P<value>[^#]*?)\s*(?:#\s?(?P<comment>.*))?$")
COMMENT = re.compile(r"^(?P<indent>\s*)#\s?(?P<comment>.*)$")


def _class_comments(cls: type) -> dict[str, str]:
    """{field: its inline comment and the comment lines right below it} from the dataclass's source."""
    try:
        lines = inspect.getsource(cls).splitlines()
    except (OSError, TypeError):
        return {}
    found: dict[str, str] = {}
    current = None
    for line in lines:
        match = re.match(r"^\s{4}(?P<name>[a-z_]\w*)\s*:[^#]*(?:#\s?(?P<comment>.*))?$", line)
        if match:
            current = match.group("name")
            found[current] = (match.group("comment") or "").strip()
            continue
        more = re.match(r"^\s{8,}#\s?(?P<comment>.*)$", line)
        if more and current:
            found[current] = f"{found[current]} {more.group('comment').strip()}".strip()
        else:
            current = None
    return found


def yaml_comments(path: Path = YAML_FILE) -> dict[str, str]:
    """{dotted.setting: its comment} from settings.yaml (inline comment and the aligned comment lines below it)."""
    found: dict[str, str] = {}
    stack: list[tuple[int, str]] = []
    last, above = None, []                  # above: the comment block right before a key (its description, if no inline)
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            last, above = None, []
            continue
        comment = COMMENT.match(line)
        if comment:
            text = comment.group("comment").strip()
            if last and len(comment.group("indent")) > last[1]:
                found[last[0]] = f"{found[last[0]]} {text}".strip()
            elif not text.startswith("---"):
                last = None
                above.append(text)
            continue
        match = KEY.match(line)
        if not match:
            last, above = None, []
            continue
        indent = len(match.group("indent"))
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, match.group("key")))
        dotted = ".".join(key for _, key in stack)
        found[dotted] = (match.group("comment") or "").strip() or " ".join(above)
        last, above = (dotted, indent), []
    return found


def yaml_values(path: Path = YAML_FILE) -> dict:
    """{dotted.setting: value} of every leaf of settings.yaml (what an install runs with, before settings.local.yaml)."""
    import yaml

    found: dict = {}

    def walk(node, prefix: str) -> None:
        for key, value in node.items():
            if isinstance(value, dict):
                walk(value, f"{prefix}{key}.")
            else:
                found[f"{prefix}{key}"] = value

    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None
    walk(data if isinstance(data, dict) else {}, "")
    return found


def _off(value) -> bool:
    return value is False or (isinstance(value, str) and value.strip().lower() in OFF_STRINGS)


def off_settings(root=None) -> list[dict]:
    """[{setting, default, comment}] of every default-off setting, in the order of the dataclasses."""
    if root is None:
        from engine.core.settings.loading import _construct_settings
        root = _construct_settings({})                    # every section at the code's defaults (not the YAML)
    found: list[dict] = []

    def walk(obj, prefix: str) -> None:
        comments = _class_comments(type(obj))
        for item in dataclasses.fields(obj):
            value = getattr(obj, item.name)
            dotted = f"{prefix}{item.name}"
            if dataclasses.is_dataclass(value):
                walk(value, dotted + ".")
            elif _off(value):
                found.append({"setting": dotted, "default": value, "comment": comments.get(item.name, "")})

    walk(root, "")
    from engine.core.settings.integration_sections import INTEGRATION_SECTIONS
    for name, section in INTEGRATION_SECTIONS.items():   # free mappings at run time: their typed defaults
        walk(section(), f"integrations.{name}.")
    return found


def statuses(path: Path = STATUS_FILE) -> dict:
    import yaml

    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.is_file() else {}


def status_of(setting: str, known: dict) -> dict:
    """The exact entry, else the longest matching "prefix.*" entry, else {} (not evaluated yet)."""
    if isinstance(known.get(setting), dict):
        return known[setting]
    prefixes = [key for key in known if key.endswith(".*") and setting.startswith(key[:-1])]
    return known[max(prefixes, key=len)] if prefixes else {}


def _cell(text: str) -> str:
    return " ".join(str(text or "").replace("|", "/").split())


def render() -> str:
    comments, known, shipped = yaml_comments(), statuses(), yaml_values()
    rows = off_settings()
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["setting"].split(".")[0], []).append(row)
    counted: dict[str, int] = {}
    lines = ["# What is off", "",
             "Generated by scripts/dev/off_features.py from the settings (do not edit by hand; CI checks it is",
             "current). Every setting whose default is off, what it does, and why it is off. Rule R8 of TODO.md's",
             "LAUNCH PLAN: a feature that is not accepted is switched off, never deleted, so it can be improved and",
             "switched on again. Status and evidence come from eval/off_status.yaml.", ""]
    body: list[str] = []
    for group, items in groups.items():
        body += [f"## {group}", "", "| Setting | Default | What it does | Status | Evidence / item | On when |",
                 "|---|---|---|---|---|---|"]
        for row in items:
            entry = status_of(row["setting"], known)
            status = entry.get("status") or DEFAULT_STATUS
            counted[status] = counted.get(status, 0) + 1
            what = comments.get(row["setting"]) or row["comment"] or "(no description: add one in settings.yaml)"
            default = f"`{str(row['default']).lower()}`"
            value = shipped.get(row["setting"], row["default"])
            if not _off(value) and not isinstance(value, (dict, list)):
                default += f" (`{str(value).lower()}` in settings.yaml)"
            body.append(f"| `{row['setting']}` | {default} | {_cell(what)} | {_cell(status)} | "
                        f"{_cell(entry.get('result') or entry.get('item') or '')} | {_cell(entry.get('on_when') or '')} |")
        body.append("")
    lines += [f"**{len(rows)} settings are off by default**: " +
              ", ".join(f"{count} {status}" for status, count in sorted(counted.items())) + ".", ""]
    extra = known.get("_not_settings") or []
    if extra:
        body += ["## Measured and not adopted, without a setting", "",
                 "| Name | What it does | Status | Evidence | Kept in |", "|---|---|---|---|---|"]
        body += [f"| {_cell(item.get('name'))} | {_cell(item.get('what'))} | {_cell(item.get('status'))} | "
                 f"{_cell(item.get('result'))} | {_cell(item.get('where'))} |" for item in extra]
    return "\n".join(lines + body).rstrip() + "\n"
