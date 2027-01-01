"""
The files of the owner's Claude Code and Cursor setup, READ ONLY (nothing here writes or runs anything):

  ~/.claude/settings.json      "permissions" {allow, deny, ask} (checked with CarlEgid's rule parser) and "hooks"
                               (converted with engine/coding/workspace/claude_hooks.py, only to be shown)
  ~/.claude/agents, commands, skills   the names of the files / folders CarlEgid already reads
  ~/.claude/CLAUDE.md          read as user-level instructions when agent.read_claude_home is on
  ~/.cursor/rules/*.mdc|*.md, ~/.cursorrules   Cursor's user rules (front matter dropped)
The chat transcripts (~/.claude/projects/*/*.jsonl, Cursor's state.vscdb) are read by claude_history.py and
cursor_history.py.
A malformed file is skipped with a problem named; the others are still read.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.integrations.mcp_project_file import read_json_file

MAX_RULE_FILE_CHARS = 8000
MAX_LISTED = 200
FRONT_MATTER = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.S)


# --------------------------------------------------------------------------- #
# ~/.claude/settings.json
# --------------------------------------------------------------------------- #

def claude_settings(home: Path, problems: list[str]) -> dict[str, Any]:
    """The parsed ~/.claude/settings.json ({} when absent or malformed)."""
    data, _ = read_json_file(home / ".claude" / "settings.json", problems)
    if data is not None and not isinstance(data, dict):
        problems.append(msg("{file}: the top level is not an object", file="~/.claude/settings.json"))
        return {}
    return data or {}


def permission_rules(settings: dict[str, Any], problems: list[str]) -> dict[str, list[str]]:
    """{allow, deny, ask} entries CarlEgid's parser accepts (the refused ones named in problems)."""
    from engine.security.permissions.permission_rules import parse_rule

    block = settings.get("permissions")
    if block is None:
        return {}
    if not isinstance(block, dict):
        problems.append(msg("~/.claude/settings.json: \"permissions\" is not an object, ignored"))
        return {}
    rules: dict[str, list[str]] = {}
    for effect in ("allow", "deny", "ask"):
        entries = block.get(effect)
        if entries is None:
            continue
        if not isinstance(entries, list):
            problems.append(msg("~/.claude/settings.json: \"{effect}\" is not a list, ignored", effect=effect))
            continue
        kept = []
        for entry in entries:
            if parse_rule(entry, effect, "~/.claude/settings.json") is not None:
                if entry not in kept:
                    kept.append(entry)
            else:
                problems.append(msg("~/.claude/settings.json: the rule {rule} is not understood, left out",
                                    rule=str(entry)[:120]))
        if kept:
            rules[effect] = kept
    return rules


def hook_rows(settings: dict[str, Any]) -> list[dict[str, str]]:
    """The hooks as CarlEgid would read them: event, tool pattern, command (shown, never enabled)."""
    from engine.coding.workspace.claude_hooks import hooks_from_claude

    raw = settings.get("hooks")
    if not isinstance(raw, dict):
        return []
    return [{"event": hook.event, "pattern": hook.pattern, "command": hook.command}
            for hook in hooks_from_claude(raw, "~/.claude/settings.json")]


# --------------------------------------------------------------------------- #
# Folders CarlEgid reads itself, Cursor rules, transcripts
# --------------------------------------------------------------------------- #

def listed_entries(home: Path) -> list[dict[str, str]]:
    """The agents, commands and skills of ~/.claude with the folder that holds them."""
    rows = []
    for kind, folder, pattern in (("agent", "agents", "*.md"), ("command", "commands", "**/*.md"),
                                  ("skill", "skills", "*/SKILL.md")):
        base = home / ".claude" / folder
        try:
            found = sorted(base.glob(pattern)) if base.is_dir() else []
        except OSError:
            found = []
        for path in found[:MAX_LISTED]:
            name = path.parent.name if kind == "skill" else path.relative_to(base).with_suffix("").as_posix()
            rows.append({"kind": kind, "name": name, "path": f"~/.claude/{folder}/{path.relative_to(base).as_posix()}"})
    claude_md = home / ".claude" / "CLAUDE.md"
    if claude_md.is_file():
        rows.append({"kind": "instructions", "name": "CLAUDE.md", "path": "~/.claude/CLAUDE.md"})
    return rows


def cursor_rules(home: Path, problems: list[str]) -> list[dict[str, str]]:
    """Cursor's user rules {name, path, text} (front matter left out, each file capped)."""
    files = []
    folder = home / ".cursor" / "rules"
    if folder.is_dir():
        files += sorted(path for path in folder.iterdir() if path.suffix in (".mdc", ".md") and path.is_file())
    if (home / ".cursorrules").is_file():
        files.append(home / ".cursorrules")
    rows = []
    for path in files[:MAX_LISTED]:
        try:
            text = FRONT_MATTER.sub("", path.read_text(encoding="utf-8", errors="replace")).strip()
        except OSError as exc:
            problems.append(msg("{file} could not be read: {error}", file=path.name, error=exc.strerror or exc))
            continue
        if text:
            rows.append({"name": path.stem if path.name != ".cursorrules" else ".cursorrules",
                         "path": "~/" + path.relative_to(home).as_posix(), "text": text[:MAX_RULE_FILE_CHARS]})
    return rows
