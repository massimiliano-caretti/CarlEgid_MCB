"""
Python projects: is this folder one, which environment manager it uses, which interpreter runs its code, and where
the optional development programs are.

is_python_project(root)   a Python manifest / lockfile / environment.yml at the root, or Python code (.py / .ipynb) at
                          the root or one level inside src/ (files only: no subprocess, cheap enough for every chat)
manager(root)             uv | poetry | pdm | pipenv | conda | pip | "" (from the lockfiles, then pyproject's [tool.*])
project_python(root, py)  the interpreter of the project's environment: .venv / venv / env in the POSIX (bin/python)
                          and Windows (Scripts/python.exe) layouts, else `py` (the agent's interpreter)
find_program(name, ...)   a development program: the project's environment, then the agent's, then the PATH (with
                          CarlEgid's extra program folders); None when it is not installed
importable(python, mods)  the modules the project's interpreter can import (`python -m coverage` needs the module
                          there, a coverage program elsewhere on the PATH does not count)
missing(key)              the install message of an optional program for this operating system (never installed by
                          CarlEgid: the user decides)
works_with_data(root)     notebooks or data / numerical libraries: python_session (variables kept between calls) joins
                          the project's coding turns
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from engine.domains.framework.spec import PROGRAM, Dependency

PY_MANIFESTS = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "uv.lock", "poetry.lock",
                "pdm.lock", "Pipfile.lock", "environment.yml", "environment.yaml", "tox.ini", "noxfile.py")
# Manifests of other ecosystems: with one of them, a few loose .py scripts do not make a Python project
OTHER_MANIFESTS = ("package.json", "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile",
                   "composer.json", "mix.exs", "pubspec.yaml", "Package.swift", "Project.toml", "CMakeLists.txt")
DATA_LIBRARIES = {"pandas", "polars", "numpy", "scipy", "matplotlib", "seaborn", "plotly", "scikit-learn", "sklearn",
                  "torch", "tensorflow", "jax", "xarray", "statsmodels", "pyarrow", "duckdb", "jupyter", "notebook",
                  "jupyterlab", "ipykernel"}
MAX_LISTED = 400

PIP_HINT = "{python} -m pip install {package}   (into the project's environment; uv: uv add --dev {package})"


def _pip_dependency(key: str, label: str, purpose: str, licence: str, url: str, package: str = "") -> Dependency:
    command = f"pip install {package or key}"
    return Dependency(key, label, PROGRAM, key, purpose, licence, {"any": command}, url)


# Optional development programs (free); the same pip command on every OS unless the OS has a better installer
DEV_PROGRAMS: dict[str, Dependency] = {dep.key: dep for dep in (
    Dependency("uv", "uv", PROGRAM, "uv", "fast environments, locking and Python versions", "MIT / Apache-2.0",
               {"linux": "curl -LsSf https://astral.sh/uv/install.sh | sh",
                "macos": "brew install uv   (or: curl -LsSf https://astral.sh/uv/install.sh | sh)",
                "windows": "winget install --id=astral-sh.uv -e"}, "https://docs.astral.sh/uv/"),
    Dependency("poetry", "Poetry", PROGRAM, "poetry", "Poetry-managed environments and lockfiles", "MIT",
               {"any": "pipx install poetry"}, "https://python-poetry.org/"),
    Dependency("pdm", "PDM", PROGRAM, "pdm", "PDM-managed environments and lockfiles", "MIT",
               {"any": "pipx install pdm"}, "https://pdm-project.org/"),
    Dependency("pipenv", "Pipenv", PROGRAM, "pipenv", "Pipfile environments", "MIT",
               {"any": "pipx install pipenv"}, "https://pipenv.pypa.io/"),
    Dependency("conda", "conda (Miniforge)", PROGRAM, "conda|mamba|micromamba", "conda environments (environment.yml)",
               "BSD-3-Clause", {"linux": "download Miniforge3-Linux-x86_64.sh from conda-forge and run it",
                                "macos": "brew install miniforge",
                                "windows": "winget install --id=CondaForge.Miniforge3 -e"},
               "https://conda-forge.org/download/"),
    _pip_dependency("mypy", "mypy", "static type checking", "MIT", "https://mypy-lang.org/"),
    _pip_dependency("pyright", "Pyright", "static type checking (strict mode, fast); the pip package fetches Node.js "
                    "once on its first run", "MIT", "https://github.com/microsoft/pyright"),
    _pip_dependency("radon", "Radon", "cyclomatic complexity and maintainability index", "MIT",
                    "https://radon.readthedocs.io/"),
    _pip_dependency("vulture", "Vulture", "dead code", "MIT", "https://github.com/jendrikseipp/vulture"),
    _pip_dependency("pip-audit", "pip-audit", "known vulnerabilities of the dependencies (asks the PyPI / OSV "
                    "advisory database online)", "Apache-2.0", "https://github.com/pypa/pip-audit"),
    _pip_dependency("pyupgrade", "pyupgrade", "modern syntax for the project's Python version", "MIT",
                    "https://github.com/asottile/pyupgrade"),
    _pip_dependency("py-spy", "py-spy", "sampling profiler (flame graphs, speedscope JSON)", "MIT",
                    "https://github.com/benfred/py-spy"),
    _pip_dependency("scalene", "Scalene", "CPU + memory profiler", "Apache-2.0", "https://github.com/plasma-umass/scalene"),
    _pip_dependency("coverage", "coverage.py", "line coverage of the tests", "Apache-2.0",
                    "https://coverage.readthedocs.io/"),
    _pip_dependency("build", "build", "wheels and sdists (python -m build)", "MIT", "https://build.pypa.io/"),
    _pip_dependency("nbqa", "nbQA", "linters / formatters on notebooks", "MIT", "https://github.com/nbQA-dev/nbQA"),
    _pip_dependency("sphinx-build", "Sphinx", "documentation (conf.py / .rst)", "BSD-2-Clause",
                    "https://www.sphinx-doc.org/", "sphinx"),
    _pip_dependency("mkdocs", "MkDocs", "documentation (mkdocs.yml)", "BSD-2-Clause", "https://www.mkdocs.org/"),
    _pip_dependency("hypothesis", "Hypothesis", "property-based tests", "MPL-2.0", "https://hypothesis.readthedocs.io/"),
    _pip_dependency("debugpy", "debugpy", "debugger for VS Code attach (the agent's own debugging uses pdb, built in)",
                    "MIT", "https://github.com/microsoft/debugpy"),
)}


def _exists(root: Path, name: str) -> bool:
    try:
        return (root / name).exists()
    except OSError:
        return False


def _has_code(folder: Path, suffixes: tuple[str, ...]) -> bool:
    try:
        return any(entry.suffix in suffixes and entry.is_file() for entry in list(folder.iterdir())[:MAX_LISTED])
    except OSError:
        return False


def is_python_project(root: Path | str | None) -> bool:
    """True for a Python project (see the module docstring); False for anything else, or a missing folder."""
    if root is None:
        return False
    root = Path(root)
    if not root.is_dir():
        return False
    if any(_exists(root, name) for name in PY_MANIFESTS):
        return True
    if next(root.glob("requirements*.txt"), None) is not None:
        return True
    if any(_exists(root, name) for name in OTHER_MANIFESTS):
        return False
    if _has_code(root, (".py", ".ipynb")):
        return True
    src = root / "src"
    if src.is_dir():
        try:
            return any(_has_code(folder, (".py",)) for folder in [src, *list(src.iterdir())[:50]] if folder.is_dir())
        except OSError:
            return False
    return False


def _pyproject_text(root: Path) -> str:
    try:
        return (root / "pyproject.toml").read_text(encoding="utf-8", errors="replace")[:300_000]
    except OSError:
        return ""


def manager(root: Path) -> str:
    """The environment manager of the project ("" = none recognised)."""
    for lock, name in (("uv.lock", "uv"), ("poetry.lock", "poetry"), ("pdm.lock", "pdm"), ("Pipfile.lock", "pipenv"),
                       ("Pipfile", "pipenv")):
        if _exists(root, lock):
            return name
    text = _pyproject_text(root)
    for section, name in (("[tool.uv", "uv"), ("[tool.poetry", "poetry"), ("[tool.pdm", "pdm")):
        if section in text:
            return name
    if _exists(root, "environment.yml") or _exists(root, "environment.yaml"):
        return "conda"
    if next(root.glob("requirements*.txt"), None) is not None or text or _exists(root, "setup.py"):
        return "pip"
    return ""


def venv_python(folder: Path) -> Path | None:
    """The interpreter of a virtual environment folder (POSIX or Windows layout)."""
    for candidate in (folder / "bin" / "python", folder / "Scripts" / "python.exe", folder / "bin" / "python3"):
        if candidate.is_file():
            return candidate
    return None


def project_python(root: Path, default_python: str) -> str:
    """Python of the project's virtual environment, if it exists (otherwise the agent's one)."""
    for name in (".venv", "venv", "env"):
        found = venv_python(root / name)
        if found is not None:
            return str(found)
    return default_python


def _bin_dirs(python: str) -> list[Path]:
    if not python:
        return []
    folder = Path(python).parent
    return [folder] if folder.name in ("bin", "Scripts") else [folder, folder / "Scripts"]


def find_program(name: str, project_python_path: str = "", agent_python: str = "") -> str | None:
    """A development program (see the module docstring); "a|b" = the first one found."""
    from engine.core.platform.program_paths import which

    for candidate in name.split("|"):
        for folder in [*_bin_dirs(project_python_path), *_bin_dirs(agent_python or sys.executable)]:
            for file in (folder / candidate, folder / f"{candidate}.exe"):
                if file.is_file() and os.access(file, os.X_OK):
                    return str(file)
        found = which(candidate)
        if found:
            return found
    return None


def importable(python: str, modules: tuple[str, ...]) -> frozenset[str]:
    """The modules the interpreter can import (find_spec in one subprocess, nothing imported; empty when it fails)."""
    if not python:
        return frozenset()
    from engine.domains.framework.playbooks import probe_modules
    return probe_modules(python, list(modules))


def missing(key: str, python: str = "") -> str:
    """What the model tells the user when an optional program is missing (it never installs it itself)."""
    from engine.domains.framework.dependencies import missing_message

    dep = DEV_PROGRAMS.get(key)
    if dep is None:
        return f"{key} is not installed (optional): ask the user before installing anything."
    text = missing_message(dep)
    if python and dep.install.get("any", "").startswith("pip install "):
        package = dep.install["any"].removeprefix("pip install ")
        text += " Into this project's environment: `" + PIP_HINT.format(python=python, package=package) + "`."
    return text


def works_with_data(root: Path) -> bool:
    """Notebooks at the top levels, or a data / numerical library among the declared dependencies."""
    try:
        if next(root.glob("*.ipynb"), None) is not None or next(root.glob("*/*.ipynb"), None) is not None:
            return True
    except OSError:
        return False
    declared = _pyproject_text(root).lower()
    for name in ("requirements.txt", "environment.yml", "environment.yaml", "Pipfile"):
        try:
            declared += "\n" + (root / name).read_text(encoding="utf-8", errors="replace")[:100_000].lower()
        except OSError:
            continue
    words = set(re.findall(r"[a-z0-9][a-z0-9_.\-]*", declared))
    return bool(words & DATA_LIBRARIES)


def test_layout(root: Path) -> str:
    """How the project's tests are laid out ("" = none found): pytest config, conftest, folders."""
    parts = []
    if _exists(root, "pytest.ini") or "[tool.pytest" in _pyproject_text(root):
        parts.append("pytest configured")
    if _exists(root, "conftest.py") or _exists(root, "tests/conftest.py"):
        parts.append("conftest.py fixtures")
    for folder in ("tests", "test"):
        if (root / folder).is_dir():
            parts.append(f"{folder}/")
            break
    if _exists(root, "tox.ini") or _exists(root, "noxfile.py"):
        parts.append("tox" if _exists(root, "tox.ini") else "nox")
    return ", ".join(parts)
