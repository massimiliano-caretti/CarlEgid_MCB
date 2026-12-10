"""
PC-8.7: beyond the module's own tests, the checks chosen for what the patch can break in its callers and contracts.

The final verification already runs the tests linked to the changed files (impact.py) and the static checks of the
changed files. What it does not look at is the code that USES them and the promises they make. With
agent.targeted_checks (off by default), at the end of a coding turn:

  callers          the project files that import a changed module (impact's import graphs) or call a symbol defined
                   in it (the repository index, when a complete one exists), test files left out
  compatibility    every change: public functions / classes / methods removed or no longer accepting the old calls
                   (contract_diff.signature_changes), and the NEW unknown-symbol / arity problems they cause in the
                   callers (symbol_check: the caller checked against the modules now and as they were before the
                   turn; a problem that was already there is not this turn's). JavaScript / TypeScript callers: a
                   named import of an export the change removed, and the errors of a language server already running
                   for the project that name it. failed = a caller breaks; warning = the contract changed and no
                   caller here breaks (callers outside the project may)
  callers_tests    the tests of the callers that the verification did not already run after the last edit
  per kind of change (contract_diff.change_kinds):
    api            permissions: an endpoint that lost its permission check, a new one without the check its
                   neighbours use
    migration      recovery: the migration's way back (downgrade, reverse_code, a down file); old_data: the tests
                   that load data through the migration ("not run" when there is none: never tried on old data)
    refactor       behaviour: the tests of the changed modules and of their callers, run on the old code (the red/green
                   copy) and on the new one; a test that passed before and does not pass now is a changed behaviour

  run(session, request_text)   {"kinds", "callers", "checks": [{"check", "status": passed | failed | warning |
                               covered | not_run, "items", "reason", "count"}], "generation"}
  note(result)                 the fix note for the agent when a check failed ("" otherwise)

Every test run goes through the verification session (copy_runs.py: its sandbox, budget and evidence log, source
"targeted"); a check the budget cannot pay for is "not_run" with the reason, never a pass.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path, PurePosixPath
from typing import Any

from engine.coding.verification import contract_diff, copy_runs

logger = logging.getLogger(__name__)

MAX_CALLERS = 40
MAX_TEST_FILES = 8
MAX_ITEMS = 12
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}
JS_EXPORT = re.compile(r"^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|const|let|var|class)\s+"
                       r"([A-Za-z_$][\w$]*)|^\s*export\s*\{([^}]*)\}", re.MULTILINE)
JS_NAMED_IMPORT = re.compile(r"import\s*\{([^}]*)\}\s*from\s*['\"](\.{1,2}/[^'\"]+)['\"]")
NOTE = ("[Targeted checks] The checks chosen for what this change can break found problems:\n{problems}\n"
        "Fix them, or say in the answer why they are intended (a planned breaking change, a permission removed on "
        "purpose...).")


def _row(check: str, status: str, items: list[str] | None = None, reason: str = "", count: int = 0) -> dict:
    return {"check": check, "status": status, "items": list(dict.fromkeys(items or []))[:MAX_ITEMS],
            "reason": reason, "count": count}


def _read(root: Path, relative: str) -> str | None:
    try:
        return (root / relative).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


# --------------------------------------------------------------------------- #
# Callers
# --------------------------------------------------------------------------- #

def _index_callers(root: Path, sources: list[str]) -> dict[str, str]:
    try:
        from engine.coding.repo_index import existing_index
        index = existing_index(root)
        if index is None:
            return {}
        found: dict[str, str] = {}
        for relative in sources:
            for row in index.query(
                    "SELECT DISTINCT tf.path, t.name FROM symbols t JOIN files f ON f.id = t.file_id "
                    "JOIN refs r ON r.target_id = t.id JOIN files tf ON tf.id = r.file_id "
                    "WHERE f.path = ? AND tf.is_test = 0 AND tf.id != f.id ORDER BY tf.path LIMIT 200", (relative,)):
                found.setdefault(row["path"], f"calls {row['name']} ({relative})")
        return found
    except Exception:                                    # the index is an optional extra source
        return {}


def callers_of(root: Path, sources: list[str]) -> dict[str, str]:
    """Non-test project files that use the changed source files: caller -> why."""
    from engine.coding.verification.impact import (PY_SUFFIXES, _project_files, is_test_file, js_reverse_graph,
                                                   python_reverse_graph)

    changed = set(sources)
    found: dict[str, str] = {}
    if any(s.endswith(".py") for s in sources):
        graph = python_reverse_graph(root, _project_files(root, PY_SUFFIXES))
        for source in sources:
            for caller in sorted(graph.get(source, ())):
                found.setdefault(caller, f"imports {source}")
    if any(PurePosixPath(s).suffix in JS_SUFFIXES for s in sources):
        graph = js_reverse_graph(root, _project_files(root, JS_SUFFIXES))
        for source in sources:
            for caller in sorted(graph.get(source, ())):
                found.setdefault(caller, f"imports {source}")
    for caller, why in _index_callers(root, sources).items():
        found.setdefault(caller, why)
    return {c: w for c, w in sorted(found.items()) if c not in changed and not is_test_file(c)}


def _js_exports(text: str | None) -> set[str]:
    names: set[str] = set()
    for match in JS_EXPORT.finditer(text or ""):
        if match.group(1):
            names.add(match.group(1))
        for part in (match.group(2) or "").split(","):
            name = part.split(" as ")[-1].strip()
            if name:
                names.add(name)
    return names


def _js_broken_imports(root: Path, caller: str, removed: dict[str, set[str]]) -> list[str]:
    from engine.coding.verification.impact import _resolve_js

    text = _read(root, caller) or ""
    problems = []
    for match in JS_NAMED_IMPORT.finditer(text):
        target = _resolve_js(root, caller, match.group(2), set(removed))
        names = {part.split(" as ")[0].strip() for part in match.group(1).split(",")}
        for name in sorted(names & removed.get(target or "", set())):
            problems.append(f"{caller}: imports {name}, no longer exported by {target}")
    return problems


async def _lsp_problems(root: Path, caller: str, names: set[str]) -> list[str]:
    from engine.coding.verification.symbol_check import lsp_unknown_symbols

    try:
        found = await lsp_unknown_symbols(root, caller, None, wait_s=2.0)
    except Exception:
        return []
    return [f"{caller}:{p.line} {p.message}" for p in (found[1] if found else []) if any(n in p.message for n in names)]


def _python_caller_problems(root: Path, caller: str, originals: dict[str, str | None]) -> list[str]:
    from engine.coding.verification.symbol_check import OriginalModules, ProjectModules, symbol_problems

    text = _read(root, caller)
    if text is None:
        return []
    before = {(p.line, p.message) for p in symbol_problems(root, caller, text, OriginalModules(root, originals))}
    return [f"{caller}:{p.line} {p.message}" for p in symbol_problems(root, caller, text, ProjectModules(root))
            if (p.line, p.message) not in before]


async def compatibility(root: Path, sources: dict[str, str | None], callers: list[str]) -> dict:
    changes, removed_js = [], {}
    for relative, original in sources.items():
        current = _read(root, relative)
        if relative.endswith(".py"):
            changes += [c["detail"] for c in contract_diff.signature_changes(original, current)]
        elif PurePosixPath(relative).suffix in JS_SUFFIXES and original is not None:
            gone = _js_exports(original) - _js_exports(current)
            if gone:
                removed_js[relative] = gone
                changes += [f"{name} no longer exported by {relative}" for name in sorted(gone)]
    originals = {r: o for r, o in sources.items() if r.endswith(".py")}
    problems: list[str] = []
    for caller in callers:
        if caller.endswith(".py"):
            problems += await asyncio.to_thread(_python_caller_problems, root, caller, originals)
        elif PurePosixPath(caller).suffix in JS_SUFFIXES and removed_js:
            problems += _js_broken_imports(root, caller, removed_js)
            problems += await _lsp_problems(root, caller, set().union(*removed_js.values()))
    if problems:
        return _row("compatibility", "failed", problems, count=len(callers))
    if changes:
        return _row("compatibility", "warning", changes, "no caller in the project breaks; callers outside it may",
                    count=len(callers))
    return _row("compatibility", "passed", count=len(callers))


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #

def _already_run(session: Any) -> set[str]:
    """Test files and ids the verification ran in the project after the last edit."""
    done: set[str] = set()
    for record in session.evidence.runs("test"):
        if record.edit_generation >= session.generation and not record.in_copy:
            done.update(record.selection)
            done.update(item.split("::", 1)[0] for item in [*record.passed, *record.failed, *record.errored])
    return done


async def _select(session: Any, files: list[str]) -> list[str]:
    from engine.coding.verification.impact import select_tests

    framework = await session.framework()
    if framework is None or not files:
        return []
    selection = await asyncio.to_thread(select_tests, Path(session.root), files, framework.name)
    return list(selection.files)


async def callers_tests(session: Any, callers: list[str]) -> dict:
    if not callers:
        return _row("callers_tests", "not_run", reason="no caller of the changed code in the project")
    selected = await _select(session, callers)
    tests = [t for t in selected if t not in _already_run(session)][:MAX_TEST_FILES]
    if not selected:
        return _row("callers_tests", "not_run", reason="no test covers the callers")
    if not tests:
        return _row("callers_tests", "covered", reason="already run by the verification after the last edit",
                    count=len(selected))
    run = await copy_runs.run_tests(session, tests, source="targeted")
    if not run.ran:
        return _row("callers_tests", "not_run", tests, run.not_run)
    return _row("callers_tests", "passed" if run.ok else "failed", run.failed if not run.ok else tests,
                count=len(tests))


async def behaviour(session: Any, sources: list[str], callers: list[str]) -> dict:
    tests = (await _select(session, [*sources, *callers]))[:MAX_TEST_FILES]
    if not tests:
        return _row("behaviour", "not_run", reason="no test covers the changed code or its callers")
    before = await copy_runs.run_tests(session, tests, original=True, source="targeted")
    if not before.ran:
        return _row("behaviour", "not_run", tests, before.not_run)
    after = await copy_runs.run_tests(session, tests, source="targeted")
    if not after.ran:
        return _row("behaviour", "not_run", tests, after.not_run)
    changed = [test for test in before.passed if test not in after.passed]
    return _row("behaviour", "failed" if changed else "passed", changed, count=len(before.passed))


async def old_data(session: Any, migrations: list[str]) -> dict:
    from engine.coding.verification.impact import _project_files, is_test_file

    root = Path(session.root)
    stems = {PurePosixPath(m).stem for m in migrations if len(PurePosixPath(m).stem) > 3}
    tests = []
    for relative in await asyncio.to_thread(_project_files, root, {".py", *JS_SUFFIXES}):
        if not is_test_file(relative):
            continue
        text = _read(root, relative) or ""
        if "migrat" in relative.lower() or any(stem in text for stem in stems):
            tests.append(relative)
    if not tests:
        return _row("old_data", "not_run", reason="no test loads data through the migration: not tried on old data")
    run = await copy_runs.run_tests(session, tests[:MAX_TEST_FILES], source="targeted")
    if not run.ran:
        return _row("old_data", "not_run", tests, run.not_run)
    return _row("old_data", "passed" if run.ok else "failed", run.failed if not run.ok else tests[:MAX_TEST_FILES],
                count=len(tests))


# --------------------------------------------------------------------------- #
# The whole selection
# --------------------------------------------------------------------------- #

def _permissions(root: Path, sources: dict[str, str | None]) -> dict:
    problems, endpoints = [], 0
    for relative, original in sources.items():
        current = _read(root, relative)
        endpoints += contract_diff.endpoints_count(relative, current)
        problems += [c["detail"] for c in contract_diff.permission_changes(relative, original, current)]
    if problems:
        return _row("permissions", "failed", problems, count=endpoints)
    if not endpoints:
        return _row("permissions", "not_run", reason="no endpoint recognised in the changed files")
    return _row("permissions", "passed", count=endpoints)


def _recovery(root: Path, migrations: list[str]) -> dict:
    missing, unknown = [], []
    for relative in migrations:
        siblings = [p.name for p in (root / relative).parent.glob("*")] if (root / relative).parent.is_dir() else []
        ok, why = contract_diff.recovery(relative, _read(root, relative), siblings)
        if ok is False:
            missing.append(f"{relative}: {why}")
        elif ok is None:
            unknown.append(relative)
    if missing:
        return _row("recovery", "failed", missing, count=len(migrations))
    if unknown and len(unknown) == len(migrations):
        return _row("recovery", "not_run", unknown, "unknown migration format")
    return _row("recovery", "passed", count=len(migrations))


async def run(session: Any, request_text: str = "") -> dict | None:
    """The targeted checks of the turn (module docstring); None when no source file changed."""
    from engine.coding.verification.impact import is_test_file

    if session is None or not getattr(session, "enabled", False):
        return None
    root = Path(session.root)
    changes = session.turn_changes()
    sources = {**changes.sources, **{k: v for k, v in changes.others.items() if contract_diff.MIGRATION_PATH.search(k)}}
    sources = {k: v for k, v in sources.items() if not is_test_file(k)}
    if not sources:
        return None
    texts = {relative: _read(root, relative) or "" for relative in sources}
    kinds = contract_diff.change_kinds(request_text, list(sources), texts)
    callers = list((await asyncio.to_thread(callers_of, root, list(sources))))[:MAX_CALLERS]
    checks = [await compatibility(root, sources, callers), await callers_tests(session, callers)]
    if "api" in kinds:
        checks.append(_permissions(root, sources))
    migrations = [m for m in sources if contract_diff.MIGRATION_PATH.search(m)]
    if "migration" in kinds and migrations:
        checks += [_recovery(root, migrations), await old_data(session, migrations)]
    if "refactor" in kinds:
        checks.append(await behaviour(session, [s for s in sources if s not in migrations], callers))
    return {"kinds": kinds, "callers": callers[:MAX_ITEMS], "checks": checks, "generation": session.generation}


def note(result: dict | None) -> str:
    """The fix note when a check failed ("" otherwise)."""
    lines = [f"- {row['check']}: " + "; ".join(row["items"][:6]) for row in (result or {}).get("checks", [])
             if row["status"] == "failed"]
    return NOTE.format(problems="\n".join(lines)) if lines else ""


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "targeted_checks", False))


__all__ = ["behaviour", "callers_of", "callers_tests", "compatibility", "enabled", "note", "old_data", "run"]
