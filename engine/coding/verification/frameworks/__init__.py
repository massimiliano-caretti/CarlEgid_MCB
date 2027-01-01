"""
Test frameworks: detection, commands with machine-readable output and per-test results.

  pytest    junit XML (xunit1: file attribute)        id  tests/test_x.py::TestC::test_y[param]
  unittest  -v output                                 id  tests.test_x.TestC.test_y
  node      node --test, TAP reporter                 id  [file::]suite > test
  jest      --json report                             id  src/x.test.js::describe test
  vitest    --reporter=json report                    id  src/x.test.ts::describe test
  go        go test -json                             id  ./pkg::TestName
  cargo     cargo test text output                    id  crate::module::test_name
  npm       npm test (no selection, exit code only)   id  npm test
  command   generic configured command (exit code)    id  command::<command>

More ecosystems (Maven, Gradle, .NET, CMake/ctest, make, PHPUnit, RSpec, minitest, Bazel, mix, Swift, Dart/Flutter,
Deno, Bun, JS workspaces / Nx / Turbo, go.work) live in build_adapters.py; detect() also reports the missing tools
and the container-only test setups (never started).

Nothing is ever installed: a framework whose tool is missing is simply not detected (detect() says why).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: cargo, common, detection, parse, plan. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field, replace
from pathlib import Path

from engine.coding.workspace.paths import IGNORED_DIRS
from engine.core.platform.os_support import shell_argv
from engine.coding.strategies.test_runner import has_pytest_tests, project_python
from engine.coding.verification import build_adapters as adapters

from engine.coding.verification.frameworks.cargo import (
    _cargo_manifest,
    cargo_selection,
    cargo_targets,
)
from engine.coding.verification.frameworks.common import (
    CARGO_DOCTESTS,
    CARGO_RUNNING,
    CARGO_TEST,
    DETECTION_TTL_S,
    ERROR,
    FAILED,
    Framework,
    ID_FRAMEWORKS,
    JS_TEST_FILE,
    MAX_FAILURE_CHARS,
    NO_COLOR_ENV,
    PASSED,
    PlannedRun,
    RunOutcome,
    SELECTABLE,
    SKIPPED,
    TAP_RESULT,
    TAP_SUBTEST,
    UNITTEST_LINE,
    _detection_cache,
    _import_cache,
    logger,
)
from engine.coding.verification.frameworks.detection import (
    _detect,
    _detect_core,
    _detection_key,
    _node_bin,
    _package_json,
    configured_command,
    detect,
    detect_framework,
    js_test_files,
    no_framework_reason,
    python_can_import,
    python_env,
)
from engine.coding.verification.frameworks.parse import (
    _essential,
    go_package_dir,
    parse_cargo,
    parse_go_json,
    parse_jest_json,
    parse_junit,
    parse_outcome,
    parse_tap,
    parse_unittest,
    pytest_id,
    tool_outcome,
)
from engine.coding.verification.frameworks.plan import (
    plan_run,
)
