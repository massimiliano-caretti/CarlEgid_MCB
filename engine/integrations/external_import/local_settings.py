"""
agent.permission_rules written into the owner's config/settings.local.yaml (never the versioned settings.yaml).

The file is the owner's own, with their comments: it is edited as TEXT, only the `permission_rules:` block under
the top-level `agent:` is replaced (or added, or the `agent:` section appended), everything else stays byte for
byte. The result is parsed again and must equal the old file's values with exactly that one key changed;
anything else (a flow-style `agent: {...}`, an anchor, a file that is not a mapping) refuses the write and leaves
the file untouched. The write is atomic (a temporary file moved over the old one) and locked against every other
writer of the file (engine/core/settings/local_edit.rewrite).
"""

from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from typing import Any

import yaml

from engine.core.i18n import msg

SECTION = "agent"
KEY = "permission_rules"
TOP_KEY = re.compile(r"^[^\s#]")
SECTION_LINE = re.compile(rf"^{SECTION}:\s*(#.*)?$")


def local_settings_path() -> Path:
    """config/settings.local.yaml next to the configuration the engine reads (CARLEGID_LOCAL_CONFIG wins)."""
    from engine.core.settings.config_files import DEFAULT_CONFIG_PATH, local_config_path

    return local_config_path(Path(os.environ.get("CARLEGID_CONFIG") or DEFAULT_CONFIG_PATH))


# --------------------------------------------------------------------------- #
# The text edit
# --------------------------------------------------------------------------- #

def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _content(line: str) -> bool:
    """A line that holds a value (not blank, not only a comment)."""
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def _block(rules: dict[str, list[str]], indent: int) -> list[str]:
    dumped = yaml.safe_dump({KEY: rules}, default_flow_style=False, sort_keys=False, allow_unicode=True, width=1000)
    return [" " * indent + line + "\n" for line in dumped.splitlines()]


def with_rules(text: str, rules: dict[str, list[str]]) -> str:
    """`text` with agent.permission_rules set to `rules` (the rest of the text unchanged)."""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    start = next((i for i, line in enumerate(lines) if SECTION_LINE.match(line)), None)
    if start is None:                                   # no agent section: appended at the end
        return "".join(lines + (["\n"] if lines else []) + [f"{SECTION}:\n"] + _block(rules, 2))
    end = next((i for i in range(start + 1, len(lines)) if TOP_KEY.match(lines[i])), len(lines))
    children = [i for i in range(start + 1, end) if _content(lines[i])]
    indent = _indent(lines[children[0]]) if children else 2
    key_line = re.compile(rf"^ {{{indent}}}{KEY}:(\s|$)")
    found = next((i for i in children if key_line.match(lines[i])), None)
    if found is None:                                   # first key of the section
        return "".join(lines[:start + 1] + _block(rules, indent) + lines[start + 1:])
    stop = next((i for i in children if i > found and _indent(lines[i]) <= indent), end)
    while stop > found + 1 and not _content(lines[stop - 1]):
        stop -= 1                                       # blank lines and comments before the next key stay
    return "".join(lines[:found] + _block(rules, indent) + lines[stop:])


# --------------------------------------------------------------------------- #
# The write
# --------------------------------------------------------------------------- #

def write_permission_rules(rules: dict[str, list[str]], path: Path | None = None) -> Path:
    """Sets agent.permission_rules in the local file (created when missing); ValueError when it cannot be done safely.
    The same locked read-modify-write as every other writer of the file (local_edit.rewrite, CRIT-3)."""
    from engine.core.settings.local_edit import rewrite

    path = path or local_settings_path()

    def edited(text: str) -> str:
        try:
            old = yaml.safe_load(text) if text.strip() else {}
        except yaml.YAMLError as exc:
            raise ValueError(msg("{file} could not be read: {error}", file=path.name, error=str(exc)[:200])) from None
        if not isinstance(old, dict) or not isinstance(old.get(SECTION, {}), (dict, type(None))):
            raise ValueError(msg("{file} is not in a shape CarlEgid can edit safely: nothing was written",
                                 file=path.name))
        expected = copy.deepcopy(old)
        expected[SECTION] = {**(expected.get(SECTION) or {}), KEY: rules}
        updated = with_rules(text, rules)
        try:
            parsed = yaml.safe_load(updated)
        except yaml.YAMLError:
            parsed = None
        if parsed != expected:
            raise ValueError(msg("{file} is not in a shape CarlEgid can edit safely: nothing was written",
                                 file=path.name))
        return updated

    rewrite(path, edited, None, "permission_rules")
    return path


def merged_rules(current: Any, imported: dict[str, list[str]]) -> dict[str, list[str]]:
    """The settings' rules with the imported ones added after them (each list without repeats)."""
    current = current if isinstance(current, dict) else {}
    merged = {}
    for effect in ("allow", "deny", "ask"):
        entries = current.get(effect) or []
        entries = [entries] if isinstance(entries, str) else entries     # one entry, as the rule parser reads it
        values = [item for item in entries if isinstance(item, str)] if isinstance(entries, list) else []
        merged[effect] = values + [item for item in imported.get(effect) or [] if item not in values]
    return merged
