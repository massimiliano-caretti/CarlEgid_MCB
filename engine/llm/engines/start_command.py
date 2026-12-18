"""
The start command of a server CarlEgid starts (remote_models.<engine>.start_command, lifecycle.py): one program and
its arguments, never a shell.
"""

from __future__ import annotations

import os
import re
import shlex
from typing import Any

PLACEHOLDERS = ("model_path", "model_id", "host", "port")
SHELL_SYNTAX = re.compile(r"[;|&<>`]|\$\(")       # pipes, lists, redirections, substitutions
LEADING_CD = re.compile(r"^\s*cd\s+(\S+)\s*&&\s*(.+)$", re.S)


def command_line(template: str, values: dict[str, Any]) -> tuple[list[str], str | None]:
    """(argv, working folder) of a start command: an optional leading "cd DIR &&", then ONE program and its arguments,
    each placeholder filled inside its own argument (a path with spaces stays one argument). ValueError on shell
    syntax (pipes, ;, redirections, a second &&): the command never runs in a shell."""
    text, cwd = str(template or "").strip(), None
    found = LEADING_CD.match(text)
    if found:
        cwd, text = os.path.expanduser(found.group(1)), found.group(2).strip()
    if not text or SHELL_SYNTAX.search(text):
        raise ValueError("the start command must be one program and its arguments (an optional leading `cd DIR &&`)")
    argv = []
    for token in shlex.split(text):
        for name in PLACEHOLDERS:
            token = token.replace("{" + name + "}", str(values.get(name, "")))
        argv.append(os.path.expanduser(token) if token.startswith("~") else token)
    return argv, cwd


__all__ = ["PLACEHOLDERS", "command_line"]
