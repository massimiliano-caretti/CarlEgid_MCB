"""
The shell scripting language pack (Bash / POSIX sh / zsh and PowerShell): projects that are mostly scripts. The note
says the shells used (from the shebangs) and the Bats / Pester tests; the pack's tools run ShellCheck, shfmt -d,
bash -n and PSScriptAnalyzer (PowerShell).
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import joined, make_pack, read_text


def _shell_of(first_line: str) -> str:
    if not first_line.startswith("#!"):
        return "no shebang"
    words = first_line[2:].split()
    if not words:
        return "no shebang"
    program = words[0].rsplit("/", 1)[-1]
    return words[1].rsplit("/", 1)[-1] if program == "env" and len(words) > 1 else program


def facts(root: Path) -> list[str]:
    from engine.coding.language_packs.toolchains import project_files

    scripts = project_files(root, (".sh", ".bash", ".zsh", ".ksh"))
    powershell = project_files(root, (".ps1", ".psm1"))
    shells: Counter = Counter(_shell_of(read_text(root / rel, 200).split("\n", 1)[0]) for rel in scripts[:100])
    parts = [f"{len(scripts)} shell scripts"
             + (f" ({joined([f'{name} {count}' for name, count in shells.most_common()], 5)})" if shells else "")]
    if powershell:
        parts.append(f"{len(powershell)} PowerShell scripts")
    if project_files(root, (".bats",), 1):
        parts.append("Bats tests")
    if project_files(root, (".tests.ps1",), 1):
        parts.append("Pester tests")
    return ["; ".join(parts) + "."]


RULES = (
    "set -euo pipefail (bash), quote every expansion, never parse ls; destructive commands (rm, mv over files) guarded "
    "and never run on the user's data without confirmation; PowerShell: approved verbs and -WhatIf support.",
)

SEARCH = SearchSpec("bash", "bash", ("gnu.org", "shellcheck.net", "learn.microsoft.com"))

PACK = make_pack("shell", "Shell scripts", facts, RULES, search=SEARCH)
