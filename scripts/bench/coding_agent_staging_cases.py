"""
The cases of scripts/bench/coding_agent_staging.py: a scratch copy of a real project (CarlEgid's own CLI input module,
carlegid_cli/inputs.py, with its tests and one bug put in, as a git repository) and the two recipes of T34 (CarlEgid's
format and goose's, written by hand: nothing downloaded).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
CLI_DIR = PROJECT_DIR / "integrations" / "cli"
AGENT_PYTHON = Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"

# --------------------------------------------------------------------------- #
# A scratch copy of a real project, with one failing test
# --------------------------------------------------------------------------- #

TESTS = '''from carlegid_cli.inputs import compose_prompt, explicit_model, recipe_params, stdin_context
import io


def test_params_are_split_and_trimmed():
    assert recipe_params([["days=7", " audience = devs"]]) == {"days": "7", "audience": " devs"}


def test_params_need_an_equals_sign():
    try:
        recipe_params([["days"]])
    except ValueError:
        return
    raise AssertionError("no error")


def test_stdin_is_fenced():
    text = compose_prompt(["-", "explain"], io.StringIO("print(1)"))
    assert text.startswith("explain") and "```" in text


def test_long_stdin_is_shortened():
    assert "omitted" in stdin_context("x" * 40_000)


def test_explicit_model():
    assert explicit_model("qwen3:8b") and not explicit_model("fix")
'''
BUG = ("params[key.strip()] = value", "params[key] = value")    # the trimming of the key is lost


def scratch_project(target: Path, remote: str = "") -> Path:
    """carlegid_cli/inputs.py (real code of this repository) + its tests, one bug put in, a git repository."""
    package = target / "carlegid_cli"
    (target / "tests").mkdir(parents=True)
    package.mkdir()
    source = (CLI_DIR / "carlegid_cli" / "inputs.py").read_text(encoding="utf-8")
    assert BUG[0] in source
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "inputs.py").write_text(source.replace(BUG[0], BUG[1]), encoding="utf-8")
    (target / "tests" / "test_inputs.py").write_text(TESTS, encoding="utf-8")
    (target / "pytest.ini").write_text("[pytest]\npythonpath = .\ntestpaths = tests\n", encoding="utf-8")
    (target / "README.md").write_text("Input helpers of a command-line client.\n", encoding="utf-8")
    for args in (["init", "-q", "-b", "main"], ["config", "user.name", "staging"],
                 ["config", "user.email", "staging@localhost"], ["add", "-A"], ["commit", "-q", "-m", "initial"]):
        subprocess.run(["git", *args], cwd=target, check=True, capture_output=True)
    if remote:
        subprocess.run(["git", "remote", "add", "origin", remote], cwd=target, check=True, capture_output=True)
    return target


def pytest_result(project: Path) -> dict:
    run = subprocess.run([str(AGENT_PYTHON), "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=project,
                         capture_output=True, text=True, timeout=120, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return {"exit_code": run.returncode, "tail": run.stdout.strip().splitlines()[-1:] or [""]}


def git_out(project: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=project, capture_output=True, text=True).stdout.strip()


# --------------------------------------------------------------------------- #
# T34: the recipes
# --------------------------------------------------------------------------- #

CARLEGID_RECIPE = """version: 1.0.0
title: Fix a failing test
description: Finds the bug behind a failing test and fixes it without touching the tests
instructions: You fix bugs in Python projects with the smallest change. Never edit the tests.
prompt: >-
  The test {{ test_name }} in tests/test_inputs.py fails. Run the tests, find the bug in {{ module }}
  and fix it. Do not change the tests.
parameters:
  - key: test_name
    input_type: string
    requirement: required
    description: the failing test
  - key: module
    input_type: string
    requirement: optional
    default: carlegid_cli/inputs.py
extensions:
  - type: builtin
    name: developer
settings:
  max_turns: 20
retry:
  max_retries: 1
  timeout_seconds: 120
  checks:
    - type: shell
      command: python -m pytest -q -p no:cacheprovider
"""
# Written by hand in goose's format (goose's documented recipe fields), nothing downloaded
GOOSE_RECIPE = """version: 1.0.0
title: Fix failing test (goose format)
description: A goose recipe that fixes one failing unit test
author:
  contact: staging
instructions: |
  The test {{ test_name }} fails. Run the tests with `python -m pytest -q`, find the bug in {{ module }}
  and fix it without changing the tests. Then run the tests again and report the result.
activities:
  - Fix the failing test
parameters:
  - key: test_name
    input_type: string
    requirement: user_prompt
    description: the failing test
  - key: module
    input_type: string
    requirement: optional
    default: carlegid_cli/inputs.py
    description: the module to fix
extensions:
  - type: builtin
    name: developer
    display_name: Developer
    timeout: 300
    bundled: true
settings:
  goose_provider: ollama
  goose_model: {model}
  temperature: 0.2
retry:
  max_retries: 1
  checks:
    - type: shell
      command: python -m pytest -q -p no:cacheprovider
"""
