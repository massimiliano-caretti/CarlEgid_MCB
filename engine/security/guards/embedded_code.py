"""
Programs that run code carried inside their input files, on a computer where the task sandbox cannot isolate them.

Some installed programs that domain tools run read a file that can hold code of its own: a GMAT mission script can
call Python or MATLAB functions (CallPythonFunction / CallMatlabFunction; included scripts and GMAT function files
are not scanned, so #Include and GmatFunction count as well), a PrusaSlicer / OrcaSlicer profile can name
post-processing scripts (post_process) that the slicer runs on the G-code. With bubblewrap (Linux) the run is isolated
(network off, only the given folders), so the embedded code is contained. Where no isolation is available (Windows,
macOS, a Linux without working bubblewrap, agent.sandbox: off) the program runs with the user's permissions:

  - such a file is REFUSED (refusal_reason): the user is told which construct and that it runs only in an isolated
    sandbox, so they can remove it or run the program themselves;
  - every other run of these programs (and of the host-run image programs ASTAP and RIFE) asks the user first in a
    dialog, every time (must_ask, used by the tools' always_confirm; safety.unsandboxed_programs_ask, default true).

The checks are deterministic text scans (comments skipped); they never run the file.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

MAX_SCAN_BYTES = 8 * 1024 * 1024

# GMAT script constructs that run code outside GMAT ("%" starts a comment): a CallPythonFunction is written
# `[out] = Python.module.function(in)`, a CallMatlabFunction calls a `Create MatlabFunction name`; the command names
# themselves are matched too
GMAT_CODE_COMMANDS = (("CallPythonFunction", re.compile(r"\bPython\s*\.\s*[A-Za-z_]\w*|\bCallPythonFunction\b")),
                      ("CallMatlabFunction", re.compile(r"\bCreate\s+MatlabFunction\b|\bCallMatlabFunction\b")),
                      # included scripts and GMAT function files are not scanned here: they could hold either
                      ("#Include", re.compile(r"^\s*#Include\b", re.MULTILINE | re.IGNORECASE)),
                      ("GmatFunction", re.compile(r"\bCreate\s+GmatFunction\b")))
# PrusaSlicer / SuperSlicer / Slic3r .ini: `post_process = script; other` (a "#" or ";" line is a comment)
INI_POST_PROCESS = re.compile(r"^[ \t]*post_process[ \t]*=[ \t]*(\S.*)$", re.MULTILINE)


def isolation_here(context: Any) -> bool:
    """True when the task sandbox can isolate a program on this computer (bubblewrap or a ready container)."""
    from engine.sandbox.core import PROFILE_OFF, isolation_available, normalize_profile

    agent = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
    if normalize_profile(getattr(agent, "sandbox", "task") or "task") == PROFILE_OFF:
        return False
    try:
        return bool(isolation_available(agent))
    except Exception:                                   # a probe that fails counts as no isolation
        return False


def must_ask(context: Any) -> bool:
    """A run of a program whose input may carry code asks first: no isolation here and the setting is on."""
    safety = getattr(getattr(getattr(context, "services", None), "settings", None), "safety", None)
    if not bool(getattr(safety, "unsandboxed_programs_ask", True)):
        return False
    return not isolation_here(context)


def _read(path: Path | str) -> str:
    try:
        with open(path, "rb") as handle:
            return handle.read(MAX_SCAN_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return ""


def gmat_code_calls(text: str) -> list[str]:
    """The GMAT commands of the script that call external code (CallPythonFunction / CallMatlabFunction)."""
    code = "\n".join(re.sub(r"'[^']*'", "''", line.split("%", 1)[0]) for line in text.splitlines())
    return [name for name, pattern in GMAT_CODE_COMMANDS if pattern.search(code)]


def slicer_post_process(path: Path | str | None) -> str:
    """The post-processing scripts a slicer profile names ("" = none). .ini (PrusaSlicer family) and .json (Orca)."""
    if not path:
        return ""
    text = _read(path)
    if not text:
        return ""
    if str(path).lower().endswith(".json"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict):
            value = data.get("post_process")
            values = value if isinstance(value, list) else [value]
            return "; ".join(str(v).strip() for v in values if isinstance(v, str) and v.strip())
        # not parsable: fall back to the text scan below (a profile that hides it must not pass)
        match = re.search(r'"post_process"\s*:\s*(\[[^\]]*\]|"[^"]*")', text)
        return match.group(1) if match and match.group(1) not in ('[]', '""') else ""
    for match in INI_POST_PROCESS.finditer(text):
        value = match.group(1).strip()
        if value:
            return value
    return ""


def refusal_reason(kind: str, context: Any, *, text: str = "", path: Path | str | None = None) -> str:
    """
    Why this input must not run here ("" = it may): it carries code and no sandbox can isolate the program.
    kind: "gmat" (text = the script) or "slicer_profile" (path = the profile).
    """
    if kind == "gmat":
        found = ", ".join(gmat_code_calls(text))
        what = f"the GMAT script calls external code ({found})" if found else ""
    elif kind == "slicer_profile":
        scripts = slicer_post_process(path)
        what = f"the slicer profile runs post-processing scripts (post_process = {scripts[:200]})" if scripts else ""
    else:
        raise ValueError(f"unknown kind {kind!r}")
    if not what or isolation_here(context):
        return ""
    return (f"{what}: such a file runs only in an isolated sandbox (bubblewrap, Linux), which is not available on this "
            "computer, because the code would run with your permissions. Remove that part of the file, or run the "
            "program yourself.")
