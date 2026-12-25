"""Test frameworks, planned runs and their outcomes."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.verification import build_adapters as adapters


logger = logging.getLogger("engine.coding.verification.frameworks")

PASSED, FAILED, ERROR, SKIPPED = "passed", "failed", "error", "skipped"
ID_FRAMEWORKS = {"pytest", "unittest", "node", "jest", "vitest", "go", "cargo"} | adapters.ADAPTER_ID_FRAMEWORKS
SELECTABLE = {"pytest", "unittest", "node", "jest", "vitest", "go", "cargo"} | adapters.ADAPTER_SELECTABLE
MAX_FAILURE_CHARS = 1500
JS_TEST_FILE = re.compile(r"\.(test|spec)\.[cm]?[jt]sx?$")
NO_COLOR_ENV = {"NO_COLOR": "1", "FORCE_COLOR": "0", "CI": "1", "CARGO_TERM_COLOR": "never"}


@dataclass
class Framework:
    name: str
    root: Path
    python: str = ""
    command: str = ""                 # generic configured command
    go_module: str = ""
    binary: str = ""                  # jest / vitest / c8 executable in node_modules/.bin
    tool: str = ""                    # adapters: executable (or wrapper / "bundle exec rspec")
    package_manager: str = ""         # jsworkspace: npm / pnpm / yarn / bun
    packages: dict[str, str] = field(default_factory=dict)     # monorepo package dir -> package name
    extra: dict = field(default_factory=dict)                  # adapter details (modules, projects, build dir...)
    include_slow: bool = False        # integration / e2e suites too (verification level "thorough")

    @property
    def per_test_ids(self) -> bool:
        return self.name in ID_FRAMEWORKS

    @property
    def selectable(self) -> bool:
        return self.name in SELECTABLE


@dataclass
class PlannedRun:
    command: list[str]
    env: dict[str, str] = field(default_factory=dict)
    report_file: Path | None = None
    post_commands: list[list[str]] = field(default_factory=list)    # e.g. coverage json export
    coverage_file: Path | None = None
    description: str = ""


@dataclass
class RunOutcome:
    statuses: dict[str, str] = field(default_factory=dict)          # test id -> passed/failed/error/skipped
    failures: dict[str, str] = field(default_factory=dict)          # test id -> essential failure text
    durations: dict[str, float] = field(default_factory=dict)       # test file / package -> seconds
    counts: dict[str, int] = field(default_factory=dict)
    failing_lines: dict[str, list[str] | None] = field(default_factory=dict)   # runs without test names (opaque_failures.py)

    def ids(self, status: str) -> list[str]:
        return [test_id for test_id, value in self.statuses.items() if value == status]


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

_import_cache: dict[tuple[str, str], tuple[bool, float]] = {}    # (found, when): a "no" is asked again later
IMPORT_RECHECK_S = 60.0          # a module installed meanwhile is found within a minute (review 2026-10-29)


DETECTION_TTL_S = 30.0
_detection_cache: dict[tuple, tuple[float, adapters.Detection]] = {}


UNITTEST_LINE = re.compile(r"^(\w+) \(([\w.]+)\)(?:\n.*?)?\s\.\.\.\s(ok|FAIL|ERROR|skipped.*|expected failure|unexpected success)$",
                           re.MULTILINE)


TAP_SUBTEST = re.compile(r"^(\s*)# Subtest: (.+)$")
TAP_RESULT = re.compile(r"^(\s*)(not ok|ok) \d+ - (.+?)(?:\s+#\s*(SKIP|TODO)\b.*)?$", re.IGNORECASE)


# "Running unittests src/lib.rs (target/debug/deps/core_lib-0123abcd)" (older cargo: no parentheses)
CARGO_RUNNING = re.compile(r"^\s*Running .*?deps[/\\]([A-Za-z0-9_-]+)-[0-9a-f]+(?:\.exe)?\)?\s*$", re.MULTILINE)
CARGO_DOCTESTS = re.compile(r"^\s*Doc-tests (\S+)\s*$")


CARGO_TEST = re.compile(r"^test (\S.*?) \.\.\. (ok|FAILED|ignored)", re.MULTILINE)
