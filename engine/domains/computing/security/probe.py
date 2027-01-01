"""
Findings and the door to the system of the security checks.

Finding: one result of a check, always with its EVIDENCE (what was read and from which command or file), the RISK in
plain words, the FIX (the exact command or setting; applied only by the sysadmin agent's confirmed fix tool or by the
user, never by these checks) and HOW TO VERIFY the fix.

Probe: everything the checks read from the system goes through it, so a test replaces it with recorded outputs and
the parsers run on real samples of every OS. Commands are fixed argv lists (never a shell), each with a time limit and
a bounded output, started through engine/core/platform/processes.py (Stop kills them). Nothing here writes to the system.
"""

from __future__ import annotations

import glob
import os
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

OK, INFO, WARNING, RISK, UNKNOWN = "ok", "info", "warning", "risk", "unknown"
SEVERITY_ORDER = {RISK: 0, WARNING: 1, UNKNOWN: 2, INFO: 3, OK: 4}
COMMAND_TIMEOUT_S = 30.0
MAX_OUTPUT_BYTES = 4 * 1024 * 1024
MAX_FILE_BYTES = 2 * 1024 * 1024


@dataclass
class Finding:
    check: str                     # ports | firewall | updates | remote | encryption | admins | startup | ...
    title: str                     # one line: what was found
    status: str                    # ok | info | warning | risk | unknown
    evidence: str = ""             # what was read (cut), the proof of the finding
    source: str = ""               # the command or file it comes from (the program used)
    risk: str = ""                 # why it matters ("" when ok)
    fix: str = ""                  # the exact fix (command / setting) for THIS operating system
    verify: str = ""               # how to check that the fix worked
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return {key: value for key, value in data.items() if value not in ("", {}, None)}


def sort_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: SEVERITY_ORDER.get(f.status, 9))


def summary(findings: list[Finding]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.status] = counts.get(finding.status, 0) + 1
    return counts


@dataclass
class Output:
    code: int                      # exit code; 127 = program not found, 124 = timed out
    out: str = ""
    err: str = ""
    program: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def missing(self) -> bool:
        return self.code == 127

    @property
    def text(self) -> str:
        return (self.out or "") + (("\n" + self.err) if self.err else "")


class Probe:
    """Reads the system: commands (fixed argv), files, folder listings, environment facts. Replaced in tests."""

    def __init__(self, os_name: str | None = None, home: Path | None = None):
        from engine.domains.framework.dependencies import current_os
        self.os_name = os_name or current_os()
        self.home = home or Path.home()

    def which(self, name: str) -> str:
        from engine.core.platform.program_paths import which
        return which(name) or ""

    def run(self, argv: list[str], timeout: float = COMMAND_TIMEOUT_S, env: dict | None = None) -> Output:
        from engine.core.platform import processes
        program = self.which(argv[0]) if not os.path.isabs(argv[0]) else argv[0]
        if not program or not os.path.exists(program):
            return Output(127, "", f"{argv[0]}: not found", argv[0])
        try:
            done = processes.run([program, *argv[1:]], capture_output=True, text=True, timeout=timeout,
                                 env={**os.environ, "LC_ALL": "C", "LANG": "C", **(env or {})},
                                 max_output_bytes=MAX_OUTPUT_BYTES, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            return Output(124, out, f"timed out after {timeout:.0f} s", argv[0])
        except OSError as exc:
            return Output(126, "", str(exc), argv[0])
        return Output(done.returncode, done.stdout or "", done.stderr or "", argv[0])

    def powershell(self, script: str, timeout: float = COMMAND_TIMEOUT_S) -> Output:
        """A fixed PowerShell script (written in this package, never from the model)."""
        shell = "powershell" if self.which("powershell") else "pwsh"
        return self.run([shell, "-NoProfile", "-NonInteractive", "-Command", script], timeout)

    def read(self, path: str | Path) -> str | None:
        """A text file (None when missing or not readable); the first MAX_FILE_BYTES only."""
        try:
            with open(os.path.expanduser(str(path)), "rb") as handle:
                return handle.read(MAX_FILE_BYTES).decode("utf-8", errors="replace")
        except OSError:
            return None

    def glob(self, pattern: str) -> list[str]:
        return sorted(glob.glob(os.path.expanduser(pattern)))

    def exists(self, path: str | Path) -> bool:
        return os.path.exists(os.path.expanduser(str(path)))
