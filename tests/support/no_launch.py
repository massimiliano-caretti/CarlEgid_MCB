"""
A guard for the tests that read files with active content (EPUB scripts, onload handlers, javascript: links in HTML
mail): every way of starting a program or a browser fails and is recorded, so a reader that tried to run or open
anything makes the test fail even when it swallowed the error. The network is already refused by the suite's own
guard (tests/support/network_guard.py).
"""

from __future__ import annotations

import os
import subprocess
import webbrowser


def forbid_launches(monkeypatch) -> list[str]:
    """Patches subprocess, os.system / spawn / exec and webbrowser for the test; returns the attempts made."""
    attempts: list[str] = []

    def refuse(name: str):
        def refused(*args, **kwargs):
            attempts.append(f"{name}{args[:2]!r}")
            raise PermissionError(f"{name} is forbidden while reading a document")
        return refused

    monkeypatch.setattr(subprocess, "Popen", refuse("subprocess.Popen"))
    for name in ("system", "popen", "posix_spawn", "posix_spawnp", "execv", "execve", "execvp", "execvpe", "spawnv",
                 "spawnve", "spawnvp", "spawnvpe", "startfile", "fork", "forkpty"):
        if hasattr(os, name):
            monkeypatch.setattr(os, name, refuse(f"os.{name}"))
    for name in ("open", "open_new", "open_new_tab", "get"):
        monkeypatch.setattr(webbrowser, name, refuse(f"webbrowser.{name}"))
    return attempts
