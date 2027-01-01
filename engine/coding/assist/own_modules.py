"""
Is a module that does not import one of the PROJECT'S OWN, not a library to install?

"No module named 'textkit'" has two opposite remedies: install a package, or write / rename a file of the project. Until
2026-12-26 every note of a coding turn chose the first. A model that made no mistake (scripts/bench/perfect_model.py)
was asked to split utils.py into textkit/: it updated the importers first and its next edits were refused until
install_package ['textkit'] (a package that is not the project's and may be anyone's), then the tests that still
imported the deleted utils.py were explained with "a package is not installed: do not rewrite the code around it".

find(name, root) decides from facts, in this order (None = nothing says it is the project's own: a library):

  moved      a file of the last commit (or changed in this turn) gave this module and is not there any more
  to_write   the request, or the turn's own plan, names a file that gives this module and that does not exist yet
  elsewhere  the project has a module of this name in a folder the import does not reach

A file gives the module when it can be imported from where the import stands: <base>/name.py or <base>/name/..., with
base the project root, src, lib, python or the folder of the importing file. `utils/redis.py` in a request therefore
does not make `redis` the project's own, except for the files next to it.

One or two short git commands, and only when a module is missing: a turn without that problem pays nothing.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable

logger = logging.getLogger(__name__)

MOVED, TO_WRITE, ELSEWHERE = "moved", "to_write", "elsewhere"
BASES = ("", "src", "lib", "python")
GIT_TIMEOUT_S = 5
MAX_IMPORTERS = 4
INSTALLED_PLACES = frozenset({"site-packages", "dist-packages", "node_modules", "venv", ".venv", "env", ".tox"})

URL = re.compile(r"\w+://\S+")
# `textkit/strings.py`, `./textkit/`, `store.py`: a path of Python code or a folder written with its slash
NAMED_PATH = re.compile(r"(?<![\w/.~-])(?:\./)?((?:[\w-]+/)*[\w-]+\.py\b|(?:[\w-]+/)+(?![\w.*-]))")
NOT_INSTALLED_LINE = re.compile(r"^(- .*?: )module '([\w.]+)' is NOT INSTALLED.*$", re.MULTILINE)


@dataclass(frozen=True)
class OwnModule:
    name: str
    kind: str
    place: str                              # the file or folder of the project, relative to its root
    importers: tuple[str, ...] = ()         # the files that still import it (moved only)

    def fact(self) -> str:
        """What is true of the module and what to do, in one sentence."""
        if self.kind == MOVED:
            where = f" in {', '.join(self.importers)}" if self.importers else ""
            return (f"'{self.name}' is no package to install: it was {self.place}, deleted or moved in this project. "
                    f"Change the import{where} to where its code is now.")
        if self.kind == TO_WRITE:
            return (f"'{self.name}' is no package to install: it is this project's own module ({self.place}), "
                    "not written yet. Write it.")
        return (f"the project has '{self.name}' at {self.place}, out of this import's reach: correct the import or the "
                "folder the code runs from (install a package only if another library is meant).")


def named_paths(text: str) -> list[str]:
    """The Python files and the folders a text names, relative, without repetitions (folders end with "/")."""
    found = []
    for match in NAMED_PATH.finditer(URL.sub(" ", text or "")):
        path = match.group(1)
        if not INSTALLED_PLACES.intersection(path.split("/")):
            found.append(path)
    return list(dict.fromkeys(found))


def gives(path: str, name: str, base: str) -> bool:
    """Whether a file (or a folder ending with "/") of the project gives module `name` to an import that looks in base."""
    prefix = f"{base}/{name}" if base else name
    return path == f"{prefix}.py" or path.startswith(f"{prefix}/") and path.endswith((".py", "/"))


def find(name: str, root: Path | None, *, importer: str = "", text: str = "",
         changed: Iterable[str] = ()) -> OwnModule | None:
    """
    The project's own module of this name, or None. importer: the file with the import; text: the request and the plan;
    changed: the files changed in the turn (all that is known of a deleted file outside git).
    """
    top = (name or "").split(".", 1)[0]
    if root is None or not top.isidentifier():
        return None
    try:
        return _find(top, Path(root), _relative(importer, Path(root)), text, [str(path) for path in changed])
    except Exception as exc:                              # a better explanation of an error: never an error itself
        logger.debug("Own module %s not looked up: %s", name, exc)
        return None


def _find(name: str, root: Path, importer: str, text: str, changed: list[str]) -> OwnModule | None:
    bases = list(BASES)
    if importer and str(PurePosixPath(importer).parent) not in (".", *bases):
        bases.append(str(PurePosixPath(importer).parent))
    committed = _paths(root, "ls-tree", "-r", "--name-only", "HEAD")
    known = [path for path in dict.fromkeys([*committed, *(_relative(path, root) for path in changed)])
             if path.endswith(".py") and path != importer]
    given = [path for path in known if any(gives(path, name, base) for base in bases)]
    if given and not any((root / path).exists() for path in given) and not _importable(root, name, bases, importer):
        return OwnModule(name, MOVED, given[0], _importers(root, name))
    for path in named_paths(text):
        if path != importer and any(gives(path, name, base) for base in bases) and not (root / path).exists():
            return OwnModule(name, TO_WRITE, path)
    here = [*known, *_paths(root, "ls-files", "--others", "--exclude-standard", "--", "*.py")]
    for path in here:
        parts = PurePosixPath(path).parts
        if (path != importer and (parts[-1] == f"{name}.py" or name in parts[:-1])
                and not any(part.startswith("test") for part in parts[:-1])      # tests/redis/ tests the library
                and (root / path).exists()):
            place = path if parts[-1] == f"{name}.py" else "/".join(parts[:parts.index(name) + 1]) + "/"
            return OwnModule(name, ELSEWHERE, place)
    return None


def written_by(path: str, name: str, root: Path | None, importer: str = "") -> bool:
    """Whether writing this file gives module `name` to the file that imports it."""
    if root is None:
        return False
    target, folder = _relative(path, Path(root)), str(PurePosixPath(_relative(importer, Path(root)) or ".").parent)
    return bool(target) and any(gives(target, name, base) for base in (*BASES, *([] if folder == "." else [folder])))


def _importable(root: Path, name: str, bases: list[str], importer: str) -> bool:
    """The module is given by another file now (a module turned into a package of the same name)."""
    return any((root / base / name).is_dir() or (root / base / f"{name}.py").is_file()
               and PurePosixPath(base, f"{name}.py").as_posix() != importer for base in bases)


def _relative(path: str, root: Path) -> str:
    if not path:
        return ""
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return ""
    return PurePosixPath(candidate.as_posix()).as_posix()


def _paths(root: Path, *command: str) -> list[str]:
    from engine.coding.repo_index.gitinfo import _git
    return (_git(root, *command, timeout=GIT_TIMEOUT_S) or "").splitlines()     # None outside a repository


def _importers(root: Path, name: str) -> tuple[str, ...]:
    from engine.coding.repo_index.gitinfo import _git
    found = _git(root, "grep", "-lE", "--untracked", rf"^[[:space:]]*(from|import)[[:space:]]+{name}([[:space:].,]|$)",
                 "--", "*.py", timeout=GIT_TIMEOUT_S) or ""
    return tuple(found.splitlines()[:MAX_IMPORTERS])


def own_card(card: str, root: Path | None, importer: str, text: str) -> str:
    """The API card with "module 'x' is NOT INSTALLED" replaced by the fact where x is surely the project's own."""
    if "is NOT INSTALLED" not in (card or ""):
        return card

    def line(match: re.Match) -> str:
        own = find(match.group(2), root, importer=importer, text=text)
        return match.group(1) + own.fact() if own is not None and own.kind != ELSEWHERE else match.group(0)

    return NOT_INSTALLED_LINE.sub(line, card)


__all__ = ["ELSEWHERE", "MOVED", "TO_WRITE", "OwnModule", "find", "gives", "named_paths", "own_card", "written_by"]
