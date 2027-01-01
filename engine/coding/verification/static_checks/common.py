"""The static checks' outcome and the programs they use (ruff, eslint, mypy...)."""

from __future__ import annotations

import configparser
import json
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable


from engine.coding.verification.static_parsers import (  # noqa: F401  (re-exported: import them from here)
    CARGO_SHORT, ERROR, GCC_STYLE, GO_COMPILE_ERROR, LINE_COLUMN, MYPY_LINE, RUFF_ERROR_CODES, TSC_LINE, WARNING, Problem,
    _relative_to, parse_bash_n, parse_cargo_check, parse_eslint, parse_go_vet, parse_gofmt, parse_mypy, parse_node_check,
    parse_pyflakes, parse_ruff, parse_shellcheck, parse_tsc)

from engine.coding.verification.check_status import record

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.verification.static_checks.problems import builtin_problems, diff_problems, symbol_problems
    from engine.coding.verification.static_checks.report import note_for_model, outcome_findings
    from engine.coding.verification.static_checks.checker import StaticChecker

Executor = Callable[[list[str], Path, float, dict[str, str]], Awaitable[tuple[int, str]]]

LIGHT, STANDARD, THOROUGH = "light", "standard", "thorough"
FILE_TIMEOUT_S = 30.0               # one per-file tool run at most
PROJECT_TIMEOUT_S = 180.0           # one project-scope tool run (tsc, cargo check, go vet, mypy) at most
MIN_CHECK_S = 2.0                   # no subprocess check is started with less budget than this
MAX_FILES, MAX_FILE_BYTES = 40, 1_000_000
MAX_PROBLEMS, NOTE_MAX_ERRORS, NOTE_MAX_WARNINGS = 40, 15, 8   # kept per check (the rest counted) / listed in the note
SKIPPED_DIRS = {"node_modules", ".git", ".venv", "venv", "env", "__pycache__", "dist", "build", "target", "vendor",
                ".next", ".nuxt", ".svelte-kit", ".tox", ".mypy_cache", ".ruff_cache"}
JSON_WITH_COMMENTS = re.compile(r"^(ts|js)config(\..+)?\.json$|^\.eslintrc\.json$|\.jsonc$|^devcontainer\.json$")
NO_COLOR_ENV = {"NO_COLOR": "1", "FORCE_COLOR": "0", "TERM": "dumb"}
ESLINT_CONFIGS = ("eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts", ".eslintrc",
                  ".eslintrc.js", ".eslintrc.cjs", ".eslintrc.json", ".eslintrc.yml", ".eslintrc.yaml")
# Runs a command with a file as its standard input (portable: no shell redirection)
STDIN_RUNNER = ("import subprocess, sys\n"
                "with open(sys.argv[1], 'rb') as source:\n"
                "    sys.exit(subprocess.run(sys.argv[2:], stdin=source).returncode)\n")
PROJECT_CONFIG_LINTERS = ("ruff", "eslint")          # run on stdin with the project's configuration (note_for_model)
NO_BUDGET = "no time left in the verification budget"
WARNINGS_ARE_PROJECT_RULES = "warnings are the project's own lint rules: fix the ones on lines you wrote."


@dataclass
class StaticOutcome:
    new: list[Problem] = field(default_factory=list)
    pre_existing: int = 0
    checked: list[str] = field(default_factory=list)       # tools that ran
    skipped: list[str] = field(default_factory=list)       # English reasons
    files: list[str] = field(default_factory=list)
    duration_s: float = 0.0
    statuses: dict[str, str] = field(default_factory=dict)  # tool -> passed | findings | timeout | not_run (check_status)
    missing: list[str] = field(default_factory=list)       # tools due here but not installed (status not_run)

    @property
    def errors(self) -> list[Problem]:
        return [p for p in self.new if p.severity == ERROR]

    @property
    def warnings(self) -> list[Problem]:
        return [p for p in self.new if p.severity != ERROR]

    def merge(self, other: "StaticOutcome") -> None:
        self.new += other.new
        self.pre_existing += other.pre_existing
        self.checked += [t for t in other.checked if t not in self.checked]
        self.skipped += [s for s in other.skipped if s not in self.skipped]
        self.files += [f for f in other.files if f not in self.files]
        self.duration_s += other.duration_s
        for name, status in other.statuses.items():
            record(self.statuses, name, status)
        self.missing += [m for m in other.missing if m not in self.missing]

    def to_dict(self) -> dict:
        return {"checked": list(self.checked), "files": list(self.files), "pre_existing": self.pre_existing,
                "problems": [p.to_dict() for p in self.new[:MAX_PROBLEMS]], "errors": len(self.errors),
                "warnings": len(self.warnings), "new_warnings_on_changed_lines": len(self.warnings),
                "skipped": list(self.skipped), "duration_s": round(self.duration_s, 2),
                "statuses": dict(self.statuses), "missing": list(self.missing)}


# --------------------------------------------------------------------------- #
# Tool discovery (never installs anything)
# --------------------------------------------------------------------------- #

def _sibling_or_path(name: str, python: str = "") -> str | None:
    for base in filter(None, (python, sys.executable)):
        for candidate in (Path(base).parent / name, Path(base).parent / f"{name}.exe"):
            if candidate.is_file():
                return str(candidate)
    return shutil.which(name)


def ruff_executable(python: str = "") -> str | None:
    from engine.coding.analysis.diagnostics import ruff_executable as engine_ruff
    return _sibling_or_path("ruff", python) or engine_ruff()


def node_bin(root: Path, name: str) -> str | None:
    """A tool installed in the project's node_modules (never a global install for project linters)."""
    folder = root / "node_modules" / ".bin"
    for candidate in (folder / name, folder / f"{name}.cmd"):
        if candidate.is_file():
            return str(candidate)
    return None


def eslint_configured(root: Path) -> bool:
    if any((root / name).is_file() for name in ESLINT_CONFIGS):
        return True
    try:
        return "eslintConfig" in json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


def mypy_configured(root: Path) -> bool:
    if (root / "mypy.ini").is_file() or (root / ".mypy.ini").is_file():
        return True
    try:
        if "[tool.mypy" in (root / "pyproject.toml").read_text(encoding="utf-8", errors="replace"):
            return True
    except OSError:
        pass
    parser = configparser.ConfigParser()
    try:
        parser.read(root / "setup.cfg", encoding="utf-8")
        return parser.has_section("mypy")
    except (configparser.Error, OSError):
        return False


__all__ = ["Problem", "StaticChecker", "StaticOutcome", "builtin_problems", "diff_problems", "eslint_configured",
           "mypy_configured", "note_for_model", "outcome_findings", "symbol_problems"]
