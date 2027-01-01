"""
Administrator rights for a confirmed fix, through the operating system's OWN dialog: CarlEgid never sees, asks for or
stores a password.

  Linux    pkexec (polkit's authentication dialog) when a graphical session is open; without one (SSH, a server)
           nothing is run: the exact command is shown for the user to run with sudo in a terminal
  Windows  UAC: Start-Process -Verb RunAs on an elevated PowerShell that runs the steps (passed with -EncodedCommand,
           so no quoting of the arguments can break the command line)
  macOS    osascript "do shell script ... with administrator privileges" (the system's password dialog); the steps
           are joined with && and every word is shell-quoted

A refused or failed elevation is reported as it is, never retried in another way.
"""

from __future__ import annotations

import base64
import os
import shlex
from dataclasses import dataclass, field

from engine.domains.computing.sysadmin import commands

ELEVATION_REFUSED_WORDS = ("not authorized", "authentication failed", "request dismissed", "user canceled", "(-128)",
                           "operation was canceled by the user", "error executing command as another user",
                           "dismissed")


@dataclass
class Elevated:
    steps: list[list[str]] = field(default_factory=list)   # what runs (empty = nothing can run here)
    method: str = ""                                       # pkexec | UAC | osascript | none (already administrator)
    manual: str = ""                                       # for the user's terminal when no dialog is possible
    shown: str = ""                                        # how the run is described in the preview / journal


def is_admin(os_name: str) -> bool:
    if os_name == "windows":
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())       # type: ignore[attr-defined]
        except Exception:
            return False
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid and geteuid() == 0)


def graphical_session() -> bool:
    """A Linux desktop session where polkit can show its dialog."""
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _absolute(argv: list[str]) -> list[str]:
    program = argv[0] if os.path.isabs(argv[0]) else (commands.which(argv[0]) or argv[0])
    return [program, *argv[1:]]


def manual_command(steps: list[list[str]], os_name: str) -> str:
    if os_name == "windows":
        return "; ".join(commands.display(step) for step in steps) + "   (in a PowerShell opened as administrator)"
    return " && ".join("sudo " + commands.display(step) for step in steps)


def windows_script(steps: list[list[str]]) -> str:
    """The elevated script: each step run with the call operator, stopping at the first failure."""
    lines = ["$ErrorActionPreference='Stop'"]
    for step in steps:
        words = " ".join(commands.ps_quote(word) for word in step)
        lines.append(f"& {words}; if ($LASTEXITCODE) {{ exit $LASTEXITCODE }}")
    return "; ".join(lines)


def applescript_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def wrap(os_name: str, steps: list[list[str]], admin: bool) -> Elevated:
    """How these steps run: as they are, through the OS's own administrator dialog, or not at all (manual)."""
    if not admin or is_admin(os_name):
        return Elevated(steps, "none (no administrator rights needed)" if not admin else "already administrator",
                        shown="; ".join(commands.display(step) for step in steps))
    if os_name == "windows":
        inner = windows_script(steps)
        encoded = base64.b64encode(inner.encode("utf-16-le")).decode("ascii")
        outer = ("$p = Start-Process -FilePath 'powershell.exe' -ArgumentList '-NoProfile','-NonInteractive',"
                 f"'-EncodedCommand','{encoded}' -Verb RunAs -Wait -PassThru -WindowStyle Hidden; exit $p.ExitCode")
        return Elevated([commands.powershell_argv(outer)], "UAC (Windows administrator dialog)",
                        shown=f"as administrator (UAC): {inner}")
    if os_name == "macos":
        script = " && ".join(shlex.join(step) for step in steps)
        argv = ["osascript", "-e", f"do shell script {applescript_string(script)} with administrator privileges"]
        return Elevated([argv], "osascript (macOS administrator dialog)", shown=f"as administrator: {script}")
    if commands.which("pkexec") and graphical_session():
        return Elevated([["pkexec", *_absolute(step)] for step in steps], "pkexec (polkit administrator dialog)",
                        shown="as administrator (pkexec): " + "; ".join(commands.display(step) for step in steps))
    reason = "pkexec is not installed" if not commands.which("pkexec") else "no graphical session for its dialog"
    return Elevated([], f"manual ({reason})", manual=manual_command(steps, os_name),
                    shown=manual_command(steps, os_name))


def refused(result: commands.CommandResult) -> bool:
    """The administrator dialog was cancelled / refused (pkexec 126 / 127, osascript -128, UAC cancel)."""
    text = (result.stderr + " " + result.stdout).lower()
    return result.code in (126, 127) and "pkexec" in (result.argv[0] if result.argv else "") or any(
        word in text for word in ELEVATION_REFUSED_WORDS)
