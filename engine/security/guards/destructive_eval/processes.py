"""Kill candidates: CarlEgid's own processes and the named targets."""

from __future__ import annotations

import os
import re
import subprocess

from engine.core.i18n import msg
from engine.security.guards.destructive_model import (
    PREVIEW_PATHS, SEVERITY_FULL, T_KILL, Finding)
from engine.security.guards.destructive_rules import Candidate



def _carlegid_pids() -> set[int]:
    """The engine and every process it started (its descendants)."""
    root = os.getpid()
    children: dict[int, list[int]] = {}
    try:
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/stat", encoding="utf-8", errors="replace") as handle:
                    stat = handle.read()
                ppid = int(stat.rsplit(")", 1)[1].split()[1])
                children.setdefault(ppid, []).append(int(entry))
            except (OSError, ValueError, IndexError):
                continue
    except OSError:                                            # no /proc (macOS, Windows): psutil or ps
        from engine.core.platform.os_support import process_tree

        return process_tree(root)
    result, stack = set(), [root]
    while stack:
        pid = stack.pop()
        if pid in result:
            continue
        result.add(pid)
        stack.extend(children.get(pid, []))
    return result


def _process_name(pid: int) -> str:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            command = handle.read().replace(b"\0", b" ").decode(errors="replace").strip()
        return command[:120] or "?"
    except OSError:
        from engine.core.platform.os_support import LINUX, current_os, process_cmdline

        argv = process_cmdline(pid) if current_os() != LINUX else None      # psutil on macOS / Windows
        return (" ".join(argv)[:120] or "?") if argv else "?"


# killall options that take a value (none of them is a process name): -s/--signal, -u/--user, -o/-y ages, -n, -Z
_KILLALL_VALUE = {"-s", "--signal", "-u", "--user", "-o", "--older-than", "-y", "--younger-than", "-n", "--ns", "-Z",
                  "--context"}
_SIGNAL_WORD = re.compile(r"-(\d+|[A-Z][A-Z0-9+-]+|SIG\w+)")      # -9, -KILL, -SIGTERM (-U, -P: pgrep options)


def _pgrep_probe(name: str, args: list[str]) -> list[str]:
    """The pgrep line listing what pkill / killall would signal; the signal and its value are left out (review
    2026-10-29: `killall -s KILL bash` probed `pgrep -x KILL bash`, an error read as "nothing")."""
    kept, names, user, i = [], [], None, 0
    while i < len(args):
        arg = args[i]
        if arg in ("--signal", *(_KILLALL_VALUE if name == "killall" else ())):
            if arg in ("-u", "--user") and i + 1 < len(args):
                user = args[i + 1]
            i += 2
            continue
        if arg.startswith("--signal=") or _SIGNAL_WORD.fullmatch(arg):
            i += 1
            continue
        if name == "killall":
            if not arg.startswith("-"):
                names.append(arg)
        else:
            kept.append(arg)
        i += 1
    if name != "killall":
        return ["pgrep", *kept]
    regex = any(a in ("-r", "--regexp") for a in args)          # killall -r 'ba.*': the names are patterns
    probe = ["pgrep", *(["-u", user] if user else []), *(["-i"] if any(a in ("-I", "--ignore-case") for a in args)
                                                          else [])]
    return probe + (["-x", "|".join(n if regex else re.escape(n) for n in names)] if names else [])


def _evaluate_kill(candidate: Candidate) -> Finding | None:
    invocation = candidate.invocation
    unknown = Finding("kill", invocation.text(), msg(T_KILL, count="?"), SEVERITY_FULL, [invocation.text()])
    own = _carlegid_pids()
    if candidate.data.get("pattern"):
        name, args = invocation.name, invocation.argv[1:]
        if name == "fuser":
            return unknown
        probe = _pgrep_probe(name if name == "killall" else "pkill", args)
        if len(probe) == 1:
            return unknown                                   # nothing to select by: not known before it runs
        try:
            completed = subprocess.run(probe, capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return unknown
        if completed.returncode not in (0, 1):               # pgrep could not read the line: asked (review 2026-10-29)
            return unknown
        pids = [int(p) for p in completed.stdout.split() if p.isdigit()]
    else:
        pids = []
        variables = candidate.variables or {}
        for target in candidate.targets:
            if target.startswith("%") or target in ("$!", "${!}", "-$!"):
                continue                                     # jobs of the shell / $! : started by the agent
            known = re.fullmatch(r"-?\$\{?([A-Za-z_]\w*)\}?", target)
            if known and isinstance(variables.get(known.group(1)), str):
                target = variables[known.group(1)]           # PID=1234; kill $PID
            number = target.lstrip("-")
            if number.isdigit():
                pids.append(int(number))
            elif "$" in target or "`" in target:
                return unknown                               # kill $(pgrep bash), kill $PID: asked (review 2026-10-29)
    foreign = [pid for pid in pids if pid not in own]
    if not foreign:
        return None
    lines = [f"{pid}: {_process_name(pid)}" for pid in foreign[:PREVIEW_PATHS]]
    return Finding("kill", invocation.text(), msg(T_KILL, count=len(foreign)), SEVERITY_FULL, lines, len(foreign))
