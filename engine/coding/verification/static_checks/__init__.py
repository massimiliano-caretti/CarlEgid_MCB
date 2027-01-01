"""
Static checks of the files changed in a coding turn: only the NEW problems are reported.

Every check runs on the changed files (or on the smallest project scope the tool needs) and, when it finds
something, again on the ORIGINAL version of the same files (the restore point of the turn): what was already
there is pre-existing lint noise, not the turn's fault. Nothing is ever installed: a tool that is missing is
skipped (listed in outcome.missing). outcome.statuses gives each tool passed | findings | timeout | not_run
(check_status.py): a missing tool, a timeout or an unreadable output is never a pass.

  level      checks
  light      syntax only: Python (built-in parser), JSON / YAML / TOML (built-in parsers), shell (bash -n),
             JavaScript (node --check), Go (gofmt -e)
  standard   + linters / compilers: ruff (or pyflakes), eslint (when the project configures it), shellcheck,
             tsc --noEmit (tsconfig + typescript installed), go vet, cargo check
             + mypy / pyright when the project configures them (type_checks.py; from the level agent.type_checks)
  standard+  "verify assumptions" (symbol_check.py, in process): imported / called project symbols must exist with
             a compatible arity (Python, static); other languages: unknown-symbol errors of an already running
             language server

Problems are "error" (syntax, undefined names, type and compile errors: blocking when new) or "warning" (lint).

    checker = StaticChecker(root, level="standard", python=sys.executable, executor=..., work_dir=Path(...))
    outcome = await checker.check(["app.py", "data.json"], originals={"app.py": "old text", "data.json": None},
                                  allowance=lambda: 60.0, charge=lambda seconds: None)
    outcome.new                 # [Problem], outcome.pre_existing (count), outcome.checked (tool names), outcome.skipped
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, problems, report, checker. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import ast
import asyncio
import configparser
import hashlib
import json
import re
import shutil
import sys
import time
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

import yaml

from engine.coding.verification.static_parsers import (  # noqa: F401  (re-exported: import them from here)
    CARGO_SHORT, ERROR, GCC_STYLE, GO_COMPILE_ERROR, LINE_COLUMN, MYPY_LINE, RUFF_ERROR_CODES, TSC_LINE, WARNING, Problem,
    _relative_to, parse_bash_n, parse_cargo_check, parse_eslint, parse_go_vet, parse_gofmt, parse_mypy, parse_node_check,
    parse_pyflakes, parse_ruff, parse_shellcheck, parse_tsc)

from engine.coding.verification.static_checks.common import (
    ESLINT_CONFIGS,
    Executor,
    FILE_TIMEOUT_S,
    JSON_WITH_COMMENTS,
    LIGHT,
    MAX_FILES,
    MAX_FILE_BYTES,
    MAX_PROBLEMS,
    MIN_CHECK_S,
    NOTE_MAX_ERRORS,
    NOTE_MAX_WARNINGS,
    NO_BUDGET,
    NO_COLOR_ENV,
    PROJECT_CONFIG_LINTERS,
    PROJECT_TIMEOUT_S,
    SKIPPED_DIRS,
    STANDARD,
    STDIN_RUNNER,
    StaticOutcome,
    THOROUGH,
    WARNINGS_ARE_PROJECT_RULES,
    __all__,
    _sibling_or_path,
    eslint_configured,
    mypy_configured,
    node_bin,
    ruff_executable,
)
from engine.coding.verification.static_checks.problems import (
    _skipped_path,
    builtin_problems,
    changed_lines,
    diff_problems,
    on_changed_lines,
    symbol_problems,
)
from engine.coding.verification.static_checks.report import (
    _verdict,
    note_for_model,
    outcome_findings,
)
from engine.coding.verification.static_checks.checker import (
    StaticChecker,
    _FileTool,
    _ProjectTool,
)
