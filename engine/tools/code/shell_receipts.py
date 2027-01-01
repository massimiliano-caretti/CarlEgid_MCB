"""
The receipts of a successful run_shell / run_python call (SG-2, engine/tools/framework/receipts.py), from what the
call itself recorded, never guessed from its output:

  deleted files    the files of the working folder's snapshot before the run that are gone after it (and not put back
                   by the deletion guard): each must still be gone when the loop checks (at most MAX_DELETED)
  services         `systemctl [--user] restart|reload-or-restart NAME...` must leave each NAME active and started after
                   the command began; `systemctl start NAME` active; `service NAME restart` the same (system scope)

The files the run made are the result's files, read back by the loop (result_checks.read_back) as before.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from engine.tools.framework.receipts import Receipt, file_deleted, service_restarted

MAX_DELETED = 20
MAX_SERVICES = 5
SEPARATORS = re.compile(r"&&|\|\||[;|&\n]")
RESTARTS = frozenset({"restart", "reload-or-restart"})
UNIT = re.compile(r"^[\w@.:\\-]+$")


def _hidden(path: Path, root: Path) -> bool:
    parts = path.relative_to(root).parts if path.is_relative_to(root) else path.parts
    return any(part.startswith(".") or part == "__pycache__" for part in parts)


def deleted(before: dict[Path, float], after: dict[Path, float], root: Path) -> list[Receipt]:
    gone = [path for path in before if path not in after and not _hidden(path, root) and not path.exists()]
    return [file_deleted(path) for path in sorted(gone)[:MAX_DELETED]]


def _systemctl(words: list[str], started: float) -> list[Receipt]:
    user = "--user" in words
    rest = [word for word in words[1:] if not word.startswith("-")]
    if not rest or rest[0] not in RESTARTS | {"start"}:
        return []
    after = started if rest[0] in RESTARTS else 0.0
    return [service_restarted(name, after, user=user) for name in rest[1:] if UNIT.match(name) and "*" not in name]


def services(command: str, started: float) -> list[Receipt]:
    """The services a successful command restarted or started (module docstring)."""
    found: list[Receipt] = []
    for stage in SEPARATORS.split(command or ""):
        try:
            words = shlex.split(stage)
        except ValueError:
            continue
        while words and (words[0] in ("sudo", "doas", "exec", "nohup") or words[0].startswith("-")):
            words = words[1:]
        if not words:
            continue
        program = Path(words[0]).name
        if program == "systemctl":
            found += _systemctl(words, started)
        elif program == "service" and len(words) >= 3 and words[2] in RESTARTS | {"start"} and UNIT.match(words[1]):
            found.append(service_restarted(words[1], started if words[2] in RESTARTS else 0.0))
    return found[:MAX_SERVICES]


__all__ = ["deleted", "services"]
