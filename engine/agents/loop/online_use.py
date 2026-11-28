"""
Which tool call goes to the Internet through an external program, for the WEB icon (TODO 8b, the part left on
2026-10-24: yt-dlp, pip, git, ollama pull marked one by one). The tools of the "web" group already light it
(net_activity.tool_use); here a call lights it when the impact the permissions computed for it says "network" (git
clone / fetch / push, pip / npm / cargo installs, curl, yt-dlp...: engine/security/permissions/impact/words.py, or
a tool's own call_impact such as git_push), or when its command pulls or pushes a model or an image (ollama /
podman / docker pull | push), which the impact rules leave to the program itself. Nothing is asked or refused here.
"""

from __future__ import annotations

import shlex
from pathlib import PurePath
from typing import Any

REGISTRIES = {"ollama", "podman", "docker"}         # their pull / push download or upload from a registry
TRANSFERS = {"pull", "push"}


def _words(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def what(tool: Any, arguments: Any, impact: Any) -> str:
    """'' when the call stays on this computer, else what the WEB icon shows (the tool and the program)."""
    command = str(arguments.get("command") or "") if isinstance(arguments, dict) else ""
    words = _words(command)
    program = PurePath(words[0]).name if words else ""
    name = str(getattr(tool, "name", "") or "")
    if getattr(impact, "network", False):
        return f"{name}: {program}" if program else name
    if program in REGISTRIES and len(words) > 1 and words[1] in TRANSFERS:
        return f"{name}: {program} {words[1]}"
    return ""
