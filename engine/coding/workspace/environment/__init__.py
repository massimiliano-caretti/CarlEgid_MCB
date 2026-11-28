"""
Environment facts of a code project: what the code will actually run with on this machine.

  - language versions actually used: the Python of the project's environment (.venv / venv / poetry), node, go,
    rustc, java, dotnet, ruby, php, elixir, swift, dart, deno, bun, cmake / cc (only for the ecosystems present)
  - package manager and lockfile (uv / poetry / pipenv / pip, npm / pnpm / yarn / bun, cargo, go, bundler, ...)
  - key dependency versions: installed ones when they can be read cheaply (the venv's importlib.metadata,
    node_modules/<name>/package.json), else the lockfile's, else the manifest's constraint
  - declared constraints (requires-python, engines.node, go directive, rust-version, global.json, .nvmrc,
    .python-version, .tool-versions) checked against the installed versions -> mismatch warnings
  - the test runner that run_tests / the verification will use, missing tools, container-only test setups
  - OS / architecture

collect_facts() is cached per project (key: root, interpreter, manifest/lock mtimes, PATH). The compact note
(EnvironmentFacts.note()) is given to the model in coding mode once per chat, in the turn note (never in the stable
system prompt: the prefix stays byte-identical); environment_turn_note() decides when.

version_warnings() flags, cheaply and by pattern, code that uses something newer than the installed version:
Python syntax (ast feature_version) and stdlib additions, Node globals/methods, Go language/stdlib additions
(against the go.mod go directive). Only NEW uses (not already in the original file) are reported.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: facts, ecosystems, collection, versions. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import ast
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.workspace.environment.facts import (
    CACHE_TTL_S, COMMAND_TIMEOUT_S, EnvironmentFacts, JS_MANIFESTS, MAX_DEPENDENCIES, NOTE_TITLE, PY_MANIFESTS,
    WATCHED_FILES, parse_version, satisfies, _compare, _json, _read, _relative, _run, _system, _toml, _version_text,
)
from engine.coding.workspace.environment.ecosystems import (
    _locked_packages, _node, _python, _python_direct_dependencies, _python_locked_versions, _simple_runtimes,
    _tests,
)
from engine.coding.workspace.environment.collection import (
    cached_facts, collect_facts, environment_turn_note, _cache, _fingerprint, _lock,
)
from engine.coding.workspace.environment.versions import (
    GO_ADDITIONS, JS_ADDITIONS, PY_STDLIB_ADDITIONS, new_version_warnings, version_note, version_warnings,
    _python_syntax_problem, _python_uses,
)
