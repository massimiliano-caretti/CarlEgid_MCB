"""
The Python language pack: what a Python project's coding turns get beyond today's coding tools (which already hold
the Python ones: run_python, run_tests with pytest, lookup_api, install_package).

  tools          none of its own: the Python tools (lookup_api, install_package) are already in the coding set and
                 are KEPT, never added (a turn whose selection left them out, e.g. a small model's lean list, stays as
                 it is), so the tool list of a plain Python project is today's, byte for byte
  project tools  python_session when the project works with notebooks or data / numerical libraries (variables kept
                 between calls; python.session_when_relevant)
  keyword tools  python_dev (environments, types, profiling, memory, debugger, quality, audit, upgrades, packaging,
                 notebooks, docs, asyncio checks, coverage) when the request asks for one of those; solution_search
                 (GitHub, Stack Overflow, PyPI, the official docs; declared online) when the request asks to look for a
                 solution online. Offered from that turn on and kept for the chat
  note           ~5 lines once per chat in the turn note: the interpreter, the environment manager and its commands,
                 test ids, lint / format, the optional programs found here
  own tools      lookup_api and install_package leave the coding turns of a project clearly in another language only
                 with python.drop_elsewhere (default off: nothing changes for those projects)

Detection: engine/coding/python_pack/project.is_python_project (files only). Setting: python.pack (default on; off = Python
projects exactly as before).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.coding.language_packs import LanguagePack, SearchSpec

TOOLS: tuple[str, ...] = ()
OWN_TOOLS = ("lookup_api", "install_package")
NOTE_TITLE = "## Python project (Python language pack)"
# Multilingual user-input words (Italian, English and a few other languages), lower-cased before matching
DEV_KEYWORDS = (
    r"\bmypy\b|\bpyright\b|type ?check|controllo dei tipi|annotazion|type hints?|annotations?\b|\bstubs?\b|"
    r"\bprofil|cprofile|py-?spy|scalene|collo di bottiglia|bottleneck|\bmemory (leak|usage)|uso (della |di )?memoria|"
    r"tracemalloc|debugger|\bpdb\b|debugpy|breakpoint|punto di interruzione|step by step|passo passo|"
    r"\bradon\b|complessit|complexity|vulture|dead code|codice morto|duplicat|"
    r"pip-?audit|vulnerab|pyupgrade|migra(te|tion|zione|re)|pydantic v?2|sqlalchemy 2|"
    r"\bwheel\b|\bsdist\b|pypi|publish|pubblica|packag(e|ing) (the|il|this)|changelog|"
    r"\.ipynb|notebook|nbqa|docstring|sphinx|mkdocs|"
    r"asyncio|\basync\b|race condition|deadlock|\bthread|"
    r"\buv (sync|lock|add|venv)|\bpoetry\b|\bconda\b|pipenv|\bpdm\b|virtualenv|\bvenv\b|lockfile|"
    r"conflitt\w* (di |tra )?(versioni|dipendenze)|dependency conflict|"
    r"\bcoverage\b|copertura|hypothesis|property[- ]based"
)
SEARCH_KEYWORDS = (
    r"stack ?overflow|stackexchange|github issues?|issue (su|on) github|cerca (online|in rete|su internet|sul web)|"
    r"search (online|the web|github)|look (it )?up online|known (bug|issue)|bug noto|soluzione online|"
    r"solution online|cherche en ligne|busca en internet|online suchen"
)
SEARCH = SearchSpec("python", "python", ("docs.python.org", "readthedocs.io", "pypi.org"), "pypi")


def _settings(settings: Any) -> Any:
    return getattr(settings, "python", None)


def enabled(settings: Any) -> bool:
    return bool(getattr(_settings(settings), "pack", True))


def drop_elsewhere(settings: Any) -> bool:
    return bool(getattr(_settings(settings), "drop_elsewhere", False))


def detect(root: Path) -> bool:
    from engine.coding.python_pack.project import is_python_project
    return is_python_project(root)


def foreign(root: Path) -> bool:
    """Clearly another language: not a Python project, and another ecosystem's manifest at the root."""
    from engine.coding.python_pack.project import OTHER_MANIFESTS, is_python_project
    return not is_python_project(root) and any((Path(root) / name).exists() for name in OTHER_MANIFESTS)


def project_tools(root: Path, settings: Any) -> tuple[str, ...]:
    from engine.coding.python_pack.project import works_with_data

    if bool(getattr(_settings(settings), "session_when_relevant", True)) and works_with_data(root):
        return ("python_session",)
    return ()


MANAGER_COMMANDS = {
    "uv": "uv: `uv sync` / `uv add <pkg>` / `uv run <cmd>` (never pip inside a uv project)",
    "poetry": "Poetry: `poetry install` / `poetry add <pkg>` / `poetry run <cmd>`",
    "pdm": "PDM: `pdm sync` / `pdm add <pkg>` / `pdm run <cmd>`",
    "pipenv": "Pipenv: `pipenv sync --dev` / `pipenv install <pkg>` / `pipenv run <cmd>`",
    "conda": "conda (environment.yml): `conda env update --file environment.yml`; add packages to the file",
    "pip": "pip: requirements / pyproject; install into the project's environment with `<python> -m pip`",
}


def note(root: Path, settings: Any) -> str:
    from engine.coding.verification.static_checks import ruff_executable
    from engine.coding.python_pack import project

    agent_python = str(getattr(getattr(settings, "agent", None), "python_executable", "") or "")
    python = project.project_python(root, agent_python)
    own_env = python != agent_python
    shown = python
    try:
        shown = Path(python).relative_to(root).as_posix()
    except ValueError:
        pass
    manager = project.manager(root)
    lines = [NOTE_TITLE,
             f"- Interpreter: {shown}" + (" (the project's environment: run its code and tests with it)" if own_env
                                          else " (no project environment found: the agent's interpreter)") + "."]
    if manager:
        command = MANAGER_COMMANDS.get(manager, manager)
        if manager in ("uv", "poetry", "pdm", "pipenv") and not project.find_program(manager, python, agent_python):
            command += f" — {manager} is NOT installed here: tell the user before relying on it"
        lines.append(f"- Environment: {command}. Changes to the environment only after the user's OK.")
    layout = project.test_layout(root)
    lines.append("- Tests: run_tests accepts pytest node ids (`tests/test_x.py::TestA::test_b`, `-k expr`)"
                 + (f"; {layout}" if layout else "") + ".")
    modules = project.importable(python, ("mypy", "coverage", "hypothesis"))     # in the PROJECT's interpreter
    tools = [name for name in ("mypy", "pyright", "coverage", "hypothesis")
             if name in modules or (name == "pyright" and project.find_program(name, python, agent_python))]
    ruff = "ruff installed" if ruff_executable(python) else "ruff not installed"
    lines.append(f"- Lint / format: {ruff}; also found here: {', '.join(tools) if tools else 'none of mypy / pyright / '
                 'coverage / hypothesis'}. Real signatures with lookup_api before using an unfamiliar API.")
    lines.append("- Numbers (timings, coverage, complexity) come from running the programs, never estimated.")
    return "\n".join(lines)


PACK = LanguagePack("python", "Python", detect, TOOLS, note, enabled, project_tools=project_tools,
                    keyword_tools=((DEV_KEYWORDS, ("python_dev",)), (SEARCH_KEYWORDS, ("solution_search",))),
                    own_tools=OWN_TOOLS, drop_elsewhere=drop_elsewhere, foreign=foreign, search=SEARCH)
