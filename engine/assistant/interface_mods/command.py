"""
The "command" kind of an interface mod (RG-9): a slash command of the chat's "/" menu whose prompt template, with its
fixed placeholders filled in, is sent as the user's message (interface/js/components/interface_mods_commands.js).
Only the menu's list gains the entry: the message box itself is never changed.

    manifest  {"name": "standup", "kind": "command", "version": "1.0", "command": "standup",
               "template": "Write my stand-up for {date} in {language}: {selection}"}

  PLACEHOLDERS        {selection} (the text written after the command, else the text selected on the page), {date}
                      (today, YYYY-MM-DD), {language} (the interface's language): no other {name}
  builtin_commands()  the names of the built-in commands (the ids of interface/js/components/slash_commands.js, read
                      once): a mod never takes one of them
  check(raw)          (command, template); ValueError with the reason
  clash(mods, name, command)   the account's other mod that already offers /command (a name is offered once)
"""

from __future__ import annotations

import functools
import re
from pathlib import Path

SLASH_COMMANDS = Path(__file__).resolve().parents[3] / "interface" / "js" / "components" / "slash_commands.js"
PLACEHOLDERS = ("selection", "date", "language")
COMMAND = re.compile(r"^[a-z][a-z0-9-]{0,29}$")
MAX_TEMPLATE = 4000
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][\w-]*)\}")
_BUILTIN = re.compile(r"\{\s*id:\s*\"([a-z0-9_-]+)\"")


@functools.cache
def builtin_commands() -> frozenset[str]:
    return frozenset(_BUILTIN.findall(SLASH_COMMANDS.read_text(encoding="utf-8")))


def check(raw: dict) -> tuple[str, str]:
    command = str(raw.get("command") or "").strip().lstrip("/")
    template = raw.get("template")
    if not COMMAND.match(command):
        raise ValueError("command: lower-case letters, digits and dashes, at most 30, starting with a letter")
    if command in builtin_commands():
        raise ValueError(f"/{command} is a built-in command")
    if not isinstance(template, str) or not template.strip():
        raise ValueError("a command needs its prompt template")
    template = template.strip()
    if len(template) > MAX_TEMPLATE:
        raise ValueError(f"the template is longer than {MAX_TEMPLATE} characters")
    if template.startswith("/"):
        raise ValueError("the template cannot start with / (it would be read as another command)")
    unknown = sorted({name for name in _PLACEHOLDER.findall(template) if name not in PLACEHOLDERS})
    if unknown:
        raise ValueError(f"unknown placeholder {{{unknown[0]}}}: only {', '.join('{' + p + '}' for p in PLACEHOLDERS)}")
    return command, template


def clash(mods: list[dict], name: str, command: str) -> str | None:
    """The other mod of the account that already offers /command, if any."""
    for mod in mods:
        if mod.get("kind") == "command" and mod.get("command") == command and mod.get("name") != name:
            return str(mod.get("name"))
    return None
