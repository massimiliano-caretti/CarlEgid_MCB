"""
One Python for every tool of a chat: run_python, run_tests, install_package and `python` / `pip` typed in run_shell.

Live 2026-11-06 (FACE_TAG, qwen3.5:9b): run_tests, run_python and install_package used the agent's
interpreter (envs/chatbot_agent, Python 3.12, no torch, no flask) while `pip` and `python3` typed in run_shell were
the first ones on the PATH (miniforge base, Python 3.13, torch and flask installed, ~/.local read-only). The model read
"Requirement already satisfied: torch" in the shell, "No module named 'torch'" in the tests, concluded once that the
environment was read-only and once that "the required packages are already installed", and spent 25 of its 75 steps
and 14 minutes of a 1 GB download between the two.

    interpreter(context)       the Python of the chat's code: the project's virtual environment (.venv / venv / env)
                               when it has one, else agent.python_executable - the one run_tests already used
    shim_folder(context, py)   a folder of four tiny scripts (python, python3, pip, pip3) that run that interpreter,
                               put first on run_shell's PATH: a bare `pip install x` installs where the tests look
    shell_env(context, plan)   {"PATH": ...} for run_shell ({} where shims cannot apply: Windows, a container backend,
                               an interpreter that is not an absolute file path)

Only these four names are shadowed (never the interpreter's whole bin folder: a conda env's bin holds git, ffmpeg,
node...). `python3.13` or an absolute path still run exactly what they name.
"""

from __future__ import annotations

import functools
import hashlib
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SHIM_FOLDER = ".carlegid_python"
PYTHON_NAMES = ("python", "python3")
PIP_NAMES = ("pip", "pip3")
VERSION_TIMEOUT_S = 10


def interpreter(context: Any) -> str:
    """The interpreter of the chat's code (the same rule as run_tests: the project's venv, else the agent's)."""
    from engine.tools.code.python_dev.common import _agent_python      # the one reading of the agent's Python
    agent = _agent_python(context)
    if not agent:
        return ""                                   # no interpreter configured: the callers keep their own
    root = getattr(context, "code_root", None)
    if root is None:
        return agent
    from engine.coding.strategies.test_runner import project_python      # run_tests' own rule, shared
    try:
        return project_python(Path(root), agent)
    except OSError:
        return agent


def _script(python: str, pip: bool) -> str:
    quoted = python.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    return f'#!/bin/sh\nexec "{quoted}"{" -m pip" if pip else ""} "$@"\n'


def shim_folder(context: Any, python: str) -> Path | None:
    """The folder with python / python3 / pip / pip3 running `python` (None when shims cannot apply)."""
    if os.name == "nt" or not python:
        return None
    executable = Path(os.path.expanduser(python))
    if not executable.is_absolute() or not executable.is_file():
        return None
    from engine.coding.workspace.scratch import scratch_dir
    try:
        digest = hashlib.sha1(str(executable).encode("utf-8")).hexdigest()[:10]
        folder = scratch_dir(context) / SHIM_FOLDER / digest
        folder.mkdir(parents=True, exist_ok=True)
        for name in (*PYTHON_NAMES, *PIP_NAMES):
            path = folder / name
            text = _script(str(executable), name in PIP_NAMES)
            try:
                current = path.read_text(encoding="utf-8")
            except OSError:
                current = ""
            if current != text:
                path.write_text(text, encoding="utf-8")
            path.chmod(0o755)
        return folder
    except OSError as exc:                      # a help: the shell keeps its own PATH
        logger.debug("Python shims not written: %s", exc)
        return None


def shell_env(context: Any, plan: Any = None) -> dict[str, str]:
    """run_shell's PATH with the shims first ({} = leave the PATH alone)."""
    if plan is not None and getattr(plan, "container_engine", None):
        return {}                               # the container has its own interpreter and paths
    folder = shim_folder(context, interpreter(context))
    if folder is None:
        return {}
    environment = getattr(plan, "environment", None)            # the plan's PATH: program_paths' folders included
    base = environment().get("PATH") if callable(environment) else None
    return {"PATH": os.pathsep.join([str(folder), base if isinstance(base, str) else os.environ.get("PATH", "")])}


@functools.lru_cache(maxsize=16)
def version_of(python: str) -> str:
    """'3.12.14' for an interpreter ("" when it does not run)."""
    try:
        done = subprocess.run([os.path.expanduser(python), "-c", "import platform; print(platform.python_version())"],
                              capture_output=True, text=True, timeout=VERSION_TIMEOUT_S)
        return (done.stdout or "").strip() if done.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def has_another_python(python: str) -> bool:
    """Whether `python3` / `python` on the PATH is another interpreter than the chat's (the case the note is for:
    a library installed by one Python and imported by the other); unknown counts as another."""
    import shutil

    try:
        mine = os.path.realpath(os.path.expanduser(python))
        found = {os.path.realpath(path) for path in (shutil.which("python3"), shutil.which("python")) if path}
    except OSError:
        return True
    return not found or found != {mine}


def interpreter_note(python: str, version: str = "") -> str:
    """The line that names the one interpreter of the chat (the coding turn's environment note)."""
    shown = f"{python} (Python {version})" if version else python
    return (f"- Python of this chat's code: {shown}, for run_python, run_tests, install_package and python/pip in "
            "run_shell: a library counts only if installed THERE (install_package it first, or use an installed one).")


__all__ = ["has_another_python", "interpreter", "interpreter_note", "shell_env", "shim_folder", "version_of"]
