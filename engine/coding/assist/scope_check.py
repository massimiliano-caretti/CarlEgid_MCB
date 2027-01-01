"""
Unrelated hunks: files the turn changed that nothing ties to the request (minimal-diff discipline).

A reviewer asks "why did this file change?" when a file is neither named in the request, nor picked by the fault
localization, nor a caller / callee of the code the request is about. The check is deterministic and informational:
one note at the end of the turn and a row in the verification card (the mechanics of the ripple checklist); it
never sends the model back.

  unrelated_changes(root, changes, named, localized,   [ScopeFinding(path, hunks)] for the changed files unrelated
                    request)                            to the anchors (the named and localized files). A changed file
                                                        is related when it is a test or a package sibling of an anchor
                                                        (requirements.unrelated_to_goal), when it imports a related
                                                        file (also by its installed name, installed_imports.py) or a
                                                        related changed file imports it, or when the repository
                                                        index links its edited symbols to a related file (their
                                                        callers, the symbols they call) or the other way round.
                                                        A test file is never a finding when the request asks for tests
                                                        or the test belongs to a changed or requested source
  asks_for_tests(request)                               the request asks to write, update or extend tests
  scope_note(findings)                                  the information note for the model
  card_rows(findings, noted)                            rows of the verification card (kind "scope")

Nothing named or localized: no anchor to judge against, no finding. Setting agent.unrelated_hunks_note.
"""

from __future__ import annotations

import difflib
import logging
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable

from engine.core.i18n import localization_fields, msg

logger = logging.getLogger(__name__)

MAX_FILES_NOTED = 8
HUNK_CONTEXT = 3                    # lines of context that join two changes into one hunk (as in a unified diff)
EDITED_KINDS = {"function", "method", "class", "struct", "interface", "type"}
MAX_INDEX_NAMES = 40
JS_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts")
# Multilingual user-input data: a request for tests (English and Italian first; keep the languages when editing).
# Changing the existing ones ("update the tests", "aggiorna i test") is integrity_guard.asks_to_change_tests
_TESTS = r"(?:unit\s+|regression\s+|integration\s+)?(?:tests?|specs?|test\s*suite|test\s*cases?|pruebas|testes)\b"
_FEW_WORDS = r"(?:(?!(?:not|non|no|without|senza)\b)[\w'/.-]+\s+){0,5}?"
ASKS_NEW_TESTS = re.compile(
    rf"\b(?:add|write|create|extend|include|adapt|expand|provide|need|want|aggiung\w*|scriv\w*|crea\w*|estend\w*|"
    rf"includ\w*|adatta\w*|serv\w+|vorrei|voglio|ajoute\w*|écri\w*|añad\w*|escrib\w*|schreib\w*|ergänz\w*|"
    rf"adicion\w*|escrev\w*)\s+{_FEW_WORDS}{_TESTS}"
    rf"|(?:\b(?:with|plus|and|con|più|e|avec|mit|com)|\+)\s+(?:the\s+|its\s+|some\s+|new\s+|i\s+|dei\s+|"
    rf"relativi\s+|suoi\s+)*{_TESTS}\s*(?:[.,;:!)]|$)", re.IGNORECASE | re.MULTILINE)
NEGATED = re.compile(r"\b(?:don'?t|do not|never|without|not|no|non|senza|mai|ne|sans|sin|nicht|ohne|não|sem)\s+"
                     r"(?:\w+\s+){0,2}$", re.IGNORECASE)
WITHOUT_TESTS = re.compile(rf"\b(?:without|senza|sans|sin|ohne|sem)\s+(?:\w+\s+){{0,3}}{_TESTS}", re.IGNORECASE)


@dataclass
class ScopeFinding:
    path: str                   # relative to the project root, with "/"
    hunks: int


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def unrelated_changes(root: Path | str, changes: Iterable[tuple[Path, str | None]], named: Iterable[str],
                      localized: Iterable[str] = (), request: str = "") -> list[ScopeFinding]:
    from engine.agents.modes.requirements import unrelated_to_goal
    from engine.coding.assist.self_review import read_current

    root, named, localized = Path(root), list(named), list(localized)
    texts: dict[str, tuple[str | None, str]] = {}
    for path, original in changes:
        current = read_current(Path(path))
        if current is None or current == (original or ""):      # unreadable, or put back as it was
            continue
        texts[_relative(Path(path), root)] = (original, current)
    anchors = [name.replace("\\", "/") for name in dict.fromkeys([*named, *localized]) if name]
    if not texts or not anchors:
        return []
    candidates = unrelated_to_goal(list(texts), named, localized)
    if candidates and asks_for_tests(request):
        candidates = [rel for rel in candidates if not _is_test(rel)]
    if not candidates:
        return []
    candidates = _without_neighbours(root, texts, anchors, candidates)
    sources = [path for path in dict.fromkeys([*anchors, *texts]) if not _is_test(path)]
    return [ScopeFinding(rel, _hunks(*texts[rel])) for rel in candidates
            if not (_is_test(rel) and _tests_a_source(rel, sources))]


def _without_neighbours(root: Path, texts: dict[str, tuple[str | None, str]], anchors: list[str],
                        candidates: list[str]) -> list[str]:
    """The candidates nothing links to the related files: a file linked to one of them is related too, so its own
    neighbours are looked at again (a changed package, its caller, the caller's test)."""
    index = _index(root)
    facts = {rel: _facts(rel, after) for rel, (_before, after) in texts.items()}
    neighbours = {rel: _neighbours(root, rel, texts[rel], facts[rel], index) for rel in texts}
    related = [rel for rel in texts if rel not in candidates]

    def linked(rel: str) -> bool:
        return (any(_matches(near, anchors + related) for near in neighbours[rel])
                or any(rel in neighbours[other] for other in related)
                or any(_imports(root, facts[rel], path) for path in dict.fromkeys(anchors + related))
                or any(_imports(root, facts[other], rel) for other in related))

    left = list(candidates)
    while found := [rel for rel in left if linked(rel)]:
        related += found
        left = [rel for rel in left if rel not in found]
    return left


def _imports(root: Path, facts, target: str) -> bool:
    from engine.coding.assist.installed_imports import imports_installed
    return facts is not None and imports_installed(root, facts, target)


# --------------------------------------------------------------------------- #
# Test files: asked by the request, or of a source it changes
# --------------------------------------------------------------------------- #

def asks_for_tests(request: str) -> bool:
    """The request asks for tests: new ones ("add a test") or a change to the existing ones ("update the tests")."""
    from engine.coding.verification.integrity_guard import asks_to_change_tests

    text = WITHOUT_TESTS.sub(" ", request or "")
    return asks_to_change_tests(text) or any(not NEGATED.search(text[max(0, match.start() - 40):match.start()])
                                             for match in ASKS_NEW_TESTS.finditer(text))


def _is_test(path: str) -> bool:
    from engine.coding.workspace.request_protections import is_test_path
    return is_test_path(path)


def _tests_a_source(test: str, sources: list[str]) -> bool:
    """The test file is of one of the sources: the same module name, or the tests folder of its package
    (packages/route/tests/ and packages/route/route/eta.py; a tests folder of the whole project tells nothing)."""
    from engine.agents.modes.requirements_check import _stem
    from engine.coding.workspace.request_protections import TEST_FOLDERS

    if _stem(test) in {_stem(path) for path in sources}:
        return True
    parts = PurePosixPath(test).parts
    folder = next((index for index, part in enumerate(parts[:-1]) if part.lower() in TEST_FOLDERS), 0)
    home = "/".join(parts[:folder])
    return bool(home) and any(path.startswith(f"{home}/") for path in sources)


def _matches(path: str, anchors: list[str]) -> bool:
    """Same rule as the requirements scope check: equal, or one path ends the other at a folder boundary."""
    path = path.replace("\\", "/").removeprefix("./")
    return any(path == a or path.endswith("/" + a) or a.endswith("/" + path) for a in anchors)


def _hunks(before: str | None, after: str) -> int:
    if not before:
        return 1
    matcher = difflib.SequenceMatcher(None, before.splitlines(), after.splitlines(), autojunk=False)
    return sum(1 for _ in matcher.get_grouped_opcodes(HUNK_CONTEXT))


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return path.as_posix()


def _facts(rel: str, text: str):
    try:
        from engine.coding.repo_index import extractors
        return extractors.extract(rel, text)
    except Exception as exc:                            # an extractor failing never fails the check
        logger.debug("Facts of %s not extracted for the scope check: %s", rel, exc)
        return None


def _index(root: Path):
    try:
        from engine.coding import repo_index
        return repo_index.existing_index(root)
    except Exception as exc:
        logger.debug("Repository index not read for the scope check: %s", exc)
        return None


def _neighbours(root: Path, rel: str, change: tuple[str | None, str], facts, index) -> set[str]:
    """Files a changed file imports, plus (index) the callers of its edited symbols and the files they call into."""
    before, after = change
    if facts is None:
        return set()
    found = import_targets(root, rel, facts)
    if index is not None:
        names = edited_symbol_names(facts, before, after)
        if names:
            found |= index_related_files(index, rel, names)
    found.discard(rel)
    return found


# --------------------------------------------------------------------------- #
# Imports (Python modules, JS / TS relative paths) resolved to project files
# --------------------------------------------------------------------------- #

def import_targets(root: Path, rel: str, facts) -> set[str]:
    path = root / rel
    found: set[str] = set()
    for item in facts.imports:
        if facts.language == "python":
            candidates = _python_module_files(root, path, item.module, item.level, item.names)
        elif path.suffix.lower() in JS_SUFFIXES and item.module.startswith("."):
            candidates = _js_module_files(path, item.module)
        else:
            continue
        found.update(_relative(c, root) for c in candidates if c.is_file())
    return found


def _python_module_files(root: Path, path: Path, module: str, level: int, names: list[str]) -> list[Path]:
    base = path.parent
    for _ in range(max(0, level - 1)):
        base = base.parent
    folder = base if level else root
    target = folder.joinpath(*module.split(".")) if module else folder
    candidates = [target.with_suffix(".py"), target / "__init__.py"]
    for name in names[:12]:                     # `from pkg import mod` / `from . import mod`: the module itself
        if name != "*":
            candidates += [target / f"{name}.py", target / name / "__init__.py"]
    return candidates


def _js_module_files(path: Path, module: str) -> list[Path]:
    target = (path.parent / module).resolve()
    if target.suffix.lower() in JS_SUFFIXES:
        return [target]
    return [target.with_suffix(s) for s in JS_SUFFIXES] + [target / f"index{s}" for s in JS_SUFFIXES]


# --------------------------------------------------------------------------- #
# Call graph of the edited symbols (repository index, when a complete one exists)
# --------------------------------------------------------------------------- #

def edited_symbol_names(facts, before: str | None, after: str) -> list[str]:
    """Names of the functions / methods / classes whose lines the edit touched."""
    from engine.coding.assist.dependency_card import changed_lines

    lines = changed_lines(before, after)
    names: list[str] = []
    for symbol in facts.symbols:
        if symbol.kind in EDITED_KINDS and symbol.name not in names \
                and any(symbol.line <= line <= symbol.end_line for line in lines):
            names.append(symbol.name)
    return names[:MAX_INDEX_NAMES]


def index_related_files(index, rel: str, names: list[str]) -> set[str]:
    """Files of the callers of `names` defined in `rel`, and of the symbols that `names` (in `rel`) call."""
    marks = ", ".join("?" * len(names))
    callers = ("SELECT DISTINCT f.path FROM refs r JOIN symbols t ON t.id = r.target_id JOIN files d ON d.id = t.file_id "
               f"JOIN files f ON f.id = r.file_id WHERE d.path = ? AND t.name IN ({marks}) LIMIT 200")
    callees = ("SELECT DISTINCT f.path FROM refs r JOIN symbols c ON c.id = r.caller_id JOIN files cf ON cf.id = c.file_id "
               "JOIN symbols t ON t.id = r.target_id JOIN files f ON f.id = t.file_id "
               f"WHERE cf.path = ? AND c.name IN ({marks}) LIMIT 200")
    related: set[str] = set()
    try:
        for sql in (callers, callees):
            related.update(str(row["path"]) for row in index.query(sql, [rel, *names]))
    except Exception as exc:
        logger.debug("Call graph not read from the repository index: %s", exc)
    return related


# --------------------------------------------------------------------------- #
# What the model and the card see
# --------------------------------------------------------------------------- #

def scope_note(findings: list[ScopeFinding]) -> str:
    if not findings:
        return ""
    shown = findings[:MAX_FILES_NOTED]
    lines = [f"- {item.path}: {item.hunks} hunk{'s' if item.hunks != 1 else ''}" for item in shown]
    more = f"\n- ... and {len(findings) - len(shown)} more files" if len(findings) > len(shown) else ""
    return ("[Changes outside the request] These files changed although the request does not name them, the "
            "localization did not pick them and the changed code neither calls them nor is called by them:\n"
            + "\n".join(lines) + more
            + "\nKeep the diff minimal: revert what the request does not need (reformatting, renames, refactors of "
              "untouched code); a change the request does need stays.")


def card_rows(findings: list[ScopeFinding], noted: bool = False) -> list[dict]:
    rows = []
    for item in findings[:MAX_FILES_NOTED]:
        text = msg("{path}: {hunks} changed hunks in a file the request does not name, the localization did not pick "
                   "and the changed code does not call", path=item.path, hunks=item.hunks)
        rows.append({"kind": "scope", "subject": item.path, "files": [item.path], "blocking": False,
                     "sent_to_agent": noted, "text": str(text), **localization_fields(text)})
    return rows
