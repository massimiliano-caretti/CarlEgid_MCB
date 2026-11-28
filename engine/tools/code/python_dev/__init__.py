"""
Python development tools of the Python language pack (engine/coding/language_packs/python.py): offered to a Python
project's coding turns only when the request asks for them (keyword tools of the pack, then kept for the chat), never as
a semantic extra and never elsewhere.

  python_dev       one tool, an `action` per job (one schema is cheaper for small local models than a dozen tools):
                   env       the environment manager (uv / poetry / pdm / pipenv / conda / pip): status with `pip check`
                             conflicts; sync / lock / create / add / remove after the user's explicit OK
                   types     mypy or pyright (strict on request): problems, missing stubs (types-* packages), and the
                             public functions without annotations (computed from the code)
                   profile   cProfile (built in) around a script / module / pytest id: top functions by cumulative and
                             self time, the .prof file in outputs/; py-spy / Scalene when installed and asked
                   memory    tracemalloc: peak and the lines that allocated most
                   debug     pdb driven by a command list: breakpoints, continue, step / next, print variables, where
                   quality   complexity (radon when installed, else computed from the AST), dead code (vulture when
                             installed), duplicated functions
                   audit     pip-audit on the project's requirements (online: declared, the advisory database)
                   upgrade   pyupgrade's changes as a diff (nothing written) + pydantic v2 / SQLAlchemy 2 / Python 3 idioms
                   package   pyproject publishing checks, a wheel / sdist inspected, `python -m build` (dist/); never
                             published (PyPI only by the user, after an explicit confirmation)
                   notebook  .ipynb -> script (a NEW .py file), nbQA linting when installed
                   docs      docstring coverage, Sphinx / MkDocs build into outputs/ when installed
                   async     asyncio / threading pitfalls (blocking calls in async def, coroutines never awaited, dropped
                             tasks, threads changing globals without a lock)
                   coverage  coverage.py around the tests: per-file percentages and the missing line ranges (the input
                             of coverage-guided test writing)
  solution_search  the ONLINE solution search when stuck on an error or an unknown library: GitHub issues (the user's
                   `gh` login when present, else the public API), Stack Overflow (Stack Exchange API), PyPI (versions,
                   release notes / changelog links), the official docs (web search with site filters). Declared online
                   each time (python.online_search: ask | auto | off); results fenced as untrusted, sources cited, the
                   licence of a repository checked on request; a solution counts only once it passes the tests, and a
                   verified one may be saved with save_skill.

Every run uses the PROJECT's interpreter under the task sandbox (network off except for the approved environment
changes and the audit), with the deletion snapshot of the user's trees. Every number comes from the programs' output.
Optional programs are never installed: their absence is explained with the install command for this OS.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, dev_tool, solutions. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import asyncio
import difflib
import json
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.coding.python_pack import analysis, project, runners
from engine.tools.code.python_dev_schemas import (  # noqa: F401  (ACTIONS / WHERE: also this module's import path)
    ACTIONS, DEFAULT_DEBUG_COMMANDS, PYTHON_DEV_ANNOTATIONS, PYTHON_DEV_DESCRIPTION, PYTHON_DEV_OPERATIONS,
    PYTHON_DEV_SCHEMA, SOLUTION_SEARCH_ANNOTATIONS, SOLUTION_SEARCH_DESCRIPTION, SOLUTION_SEARCH_OPERATIONS,
    SOLUTION_SEARCH_SCHEMA, WHERE)
from engine.tools.framework.base import PermissionPlan, Tool, ToolContext, ToolResult, truncate

del shutil
from engine.tools.code.python_dev.common import (
    LIST_LIMIT,
    MAX_OUTPUT_CHARS,
    STATIC_ACTIONS,
    UNTRUSTED_HEADER,
    _agent_python,
    _inside,
    _lines,
    _paths,
    _root,
    _setting,
    python_settings,
)
from engine.tools.code.python_dev.dev_tool import (
    PythonDevTool,
)
from engine.tools.code.python_dev.solutions import (
    PACK_TOOLS,
    SolutionSearchTool,
    _unescape,
    solution_service,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "shutil": "dev_tool",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
