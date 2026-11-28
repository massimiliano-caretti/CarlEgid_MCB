"""
Running the diagnosis and fix commands: one fixed argv, never a shell.

run() is synchronous (the tools call it through asyncio.to_thread) and goes through engine/core/processes.run, so a
Stop of the user kills the program's whole tree, a time limit is always set and each output stream is capped. The C
locale makes the programs answer in English (apt, systemctl, df...), so the parsers read the same words on every
machine. A missing program is a result (missing=True), never an exception: the report then says what could not be
checked and why.

On Windows the queries are PowerShell scripts written here (fixed text; the few values that come from the request are
validated first and quoted with ps_quote) that print JSON (ConvertTo-Json), parsed by the area modules.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass

DEFAULT_TIMEOUT_S = 20.0
MAX_OUTPUT_BYTES = 4 * 1024 * 1024        # per stream: far beyond any listing the parsers read
PS_PREAMBLE = ("$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='Continue'; "
               "[Console]::OutputEncoding=[Text.Encoding]::UTF8; ")


@dataclass
class CommandResult:
    argv: list[str]
    code: int | None                      # None: not run (missing program, time limit, cancelled)
    stdout: str = ""
    stderr: str = ""
    missing: bool = False                 # the program is not installed / not on this OS
    timed_out: bool = False
    shown: str = ""                       # how the command is shown to the user (a PowerShell script: the script)

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def display(self) -> str:
        return self.shown or display(self.argv)

    def problem(self) -> str:
        """Why the command gave no usable output ("" when it ran fine)."""
        if self.missing:
            return f"{self.argv[0] if self.argv else '?'} is not available on this computer"
        if self.timed_out:
            return "it did not finish within its time limit"
        if self.code is None:
            return "it could not be started"
        if self.code != 0:
            detail = (self.stderr or self.stdout).strip().splitlines()
            reason = detail[-1][:200] if detail else ""
            return f"exit code {self.code}" + (f": {reason}" if reason else "")
        return ""


def display(argv: list[str]) -> str:
    """The command as the user would type it (quoted words)."""
    return " ".join(shlex.quote(str(part)) for part in argv)


def which(name: str) -> str | None:
    """The program's path: PATH, the extra program folders and the carlegid_tools environment."""
    try:
        from engine.core.platform import program_paths

        found = program_paths.which(name)
    except Exception:
        found = None
    return found or shutil.which(name)


def environment() -> dict[str, str]:
    """The programs' environment: English messages, no colours, no pager."""
    env = dict(os.environ)
    env.update({"LC_ALL": "C", "LANG": "C", "LANGUAGE": "C", "SYSTEMD_COLORS": "0", "SYSTEMD_PAGER": "",
                "PAGER": "cat", "NO_COLOR": "1", "HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_ANALYTICS": "1",
                "DEBIAN_FRONTEND": "noninteractive"})
    return env


def run(argv: list[str], timeout: float = DEFAULT_TIMEOUT_S, input: str | None = None,
        shown: str = "") -> CommandResult:
    """Runs one argv (no shell) and returns its output; a missing program or a time limit is a result."""
    argv = [str(part) for part in argv]
    if not argv:
        return CommandResult(argv, None, missing=True, shown=shown)
    program = argv[0] if os.path.isabs(argv[0]) else which(argv[0])
    if not program:
        return CommandResult(argv, None, missing=True, shown=shown)
    from engine.core.platform import processes

    try:
        completed = processes.run([program, *argv[1:]], timeout=timeout, input=input, capture_output=True, text=True,
                                  env=environment(), stdin=None if input is not None else subprocess.DEVNULL,
                                  max_output_bytes=MAX_OUTPUT_BYTES)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return CommandResult(argv, None, out, "", timed_out=True, shown=shown)
    except FileNotFoundError:
        return CommandResult(argv, None, missing=True, shown=shown)
    except OSError as exc:
        return CommandResult(argv, None, "", str(exc), shown=shown)
    return CommandResult(argv, completed.returncode, completed.stdout or "", completed.stderr or "", shown=shown)


# --------------------------------------------------------------------------- #
# PowerShell (Windows)
# --------------------------------------------------------------------------- #

def ps_quote(value: str) -> str:
    """A PowerShell single-quoted string literal (a quote is doubled: nothing inside is interpreted)."""
    return "'" + str(value).replace("'", "''") + "'"


def powershell_program() -> str:
    """PowerShell 7 (pwsh) when installed, else Windows PowerShell 5.1 (always present on Windows)."""
    return "pwsh" if which("pwsh") else "powershell"


def powershell_argv(script: str) -> list[str]:
    return [powershell_program(), "-NoProfile", "-NonInteractive", "-Command", PS_PREAMBLE + script]


def run_powershell(script: str, timeout: float = DEFAULT_TIMEOUT_S) -> CommandResult:
    """A fixed PowerShell script (values quoted with ps_quote); shown to the user without the preamble."""
    return run(powershell_argv(script), timeout=timeout, shown=f"PowerShell: {script}")
