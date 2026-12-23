"""
The request's requirements turned into deterministic checks (docs/documenti_di_piano/PLAN_CODING_BEAT_OPENHANDS.md, G2.2): what can be
decided by reading the project and the record of the turn is decided that way, never by a model's judgement.

  rename       "rename Customer to Client", "load_customers diventa load_clients": the new name is in the project
               and the old one is left nowhere (history, vendored and protected files excluded: CHANGELOG / HISTORY
               / NEWS / RELEASE notes, migrations, vendor/ third_party/ node_modules/..., the paths the request
               protects; a line naming both, "Customer = Client" or "renamed Customer to Client", is not counted)
  move         "move crm/customer.py to crm/client.py": the old path is gone, the new one is there, and the old module
               path is no longer imported
  move_symbol  "move parse_date to utils/dates.py": the new file defines the name
  delete       "delete utils.py", "rimuovi old.py": the path is gone
  untouched    "do not change config.py", "non toccare i test": no file under those paths changed in the turn, neither
               by a write tool (the restore points) nor by a command (the turn's command snapshot)
  named_test   "tests/test_slug.py::test_accented_titles fails": that test passed in a run made after the last edit
               (the verification's evidence); not run since the last edit = not checked, and the gate asks to run it

What only running the code can show ("every returned date is UTC") has no check here: the property checks run it
(engine/coding/verification/properties/, LAB-3) and of_turn() adds their results, then the tests and the model judge. A result is ok True / False only from something read or run now (its evidence says what was
read or run); ok None = could not be checked, and a requirement is never marked met on None
(engine/agents/modes/requirements_check.py). The final gate (final_gate.py) sends the findings back to the model at
most agent.coding_final_gate_rounds times and never reverts anything.

The patterns below are multilingual user-input data (what users write): keep the languages when editing.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

RENAME, MOVE, MOVE_SYMBOL, DELETE, UNTOUCHED, NAMED_TEST = (
    "rename", "move", "move_symbol", "delete", "untouched", "named_test")

MAX_LOCATIONS = 5
MAX_SCANNED_FILES = 3000
MAX_FILE_BYTES = 512_000
TEXT_SUFFIXES = frozenset({".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt",
                           ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".scala", ".jl", ".lua",
                           ".sh", ".md", ".rst", ".txt", ".toml", ".cfg", ".ini", ".yaml", ".yml", ".json", ".html",
                           ".css", ".vue", ".svelte", ".sql"})
CODE_SUFFIXES = frozenset({".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt",
                           ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".scala", ".jl", ".lua"})
SKIPPED_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target",
                          ".mypy_cache", ".pytest_cache", ".tox", ".idea", ".vscode"})
# Vendored code and the project's history: an old name there is not the turn's to change
VENDORED_DIRS = frozenset({"vendor", "vendored", "_vendor", "third_party", "third-party", "thirdparty", "external",
                           "extern", "bower_components", "site-packages"})
HISTORY_NAME = re.compile(r"^(?:changelog|changes|history|news|release[-_ ]?notes|releases)(?:\.\w+)?$", re.I)
HISTORY_DIRS = ("migrations/", "alembic/versions/", "changelog.d/", "changes/", "history/")

# Rename requests, English and Italian: the old and the new name (identifiers or project paths)
_FILLER = (r"(?:(?:the|a|an|la|il|lo|le|gli|i|class|classe|function|funzione|method|metodo|module|modulo|file|"
           r"variable|variabile|field|campo|folder|cartella|directory|package|pacchetto|attribute|attributo|type|"
           r"tipo|name|nome)\s+|l')")
_NAME = r"`?([A-Za-z_][\w./-]*\w)`?"
RENAME_PATTERN = re.compile(rf"\b(?:rename|renaming|rinomina(?:re)?|move|moving|sposta(?:re)?)\s+{_FILLER}{{0,3}}"
                            rf"{_NAME}\s+(?:to|into|as|in|a|->|→)\s+{_FILLER}{{0,3}}{_NAME}", re.I)
BECOMES = re.compile(rf"{_NAME}\s+(?:diventa|becomes|->|→)\s+{_NAME}")
DELETE_PATTERN = re.compile(
    r"\b(?:delete|deleting|remove|removing|drop|elimina(?:re)?|cancella(?:re)?|rimuovi|rimuovere|supprime[rz]?|"
    r"borra(?:r)?|lösche?n?)\s+(?:(?:the|old|il|lo|la|vecchio|file|module|modulo|fichier|archivo|datei)\s+){0,3}"
    r"`?((?:[\w.-]+/)*[\w-]+\.\w{1,5})`?(?![\w/])", re.I)
NEGATED_BEFORE = re.compile(r"\b(?:not|never|don'?t|without|non|mai|senza|ne|pas|nicht|ohne|no)\s+(?:\w+\s+){0,2}$",
                            re.I)
# A request saying a test fails (the named test must pass at the end)
FAILING_WORDS = re.compile(r"\b(?:fail\w*|broken|red|errors?|fallisc\w*|fallit\w*|non passa|rott[oa]|rosso|"
                           r"échoue\w*|falla\w*|schlägt\b[^.]{0,20}\bfehl)\b", re.I)
TEST_ID = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:py|js|ts|mjs|cjs|jsx|tsx)::[\w.\[\]-]+(?:::[\w.\[\]-]+)*)")
TEST_NAME = re.compile(r"(?<![\w/.:-])(test_\w+)\b")
STOP_WORDS = frozenset({"the", "this", "that", "it", "on", "and", "file", "files", "code", "questo", "quello"})
DEFINITION = (r"^\s*(?:export\s+(?:default\s+)?)?(?:(?:async\s+)?def|class|function|func|fn|pub\s+fn|struct|"
              r"interface|type|(?:const|let|var))\s+{name}\b|^{name}\s*(?::[^=\n]*)?=")


@dataclass(frozen=True)
class RequestCheck:
    kind: str
    subject: str                   # the old name / path, the protected glob, the test id or name
    target: str = ""               # the new name or path (rename, move, move_symbol)

    def mentioned_in(self, text: str) -> bool:
        """The requirement text speaks of this check (its subject is named in it)."""
        if self.kind == UNTOUCHED:
            from engine.coding.workspace.request_protections import TESTS, forbids_test_edits
            if self.subject == TESTS:
                return forbids_test_edits(text)
            return self.subject.removesuffix("/*") in (text or "")
        name = self.subject.rsplit("::", 1)[-1] if self.kind == NAMED_TEST else self.subject
        return re.search(r"(?<![\w])" + re.escape(name) + r"(?![\w])", text or "") is not None


@dataclass
class CheckResult:
    check: RequestCheck
    ok: bool | None                # None: could not be checked (never "met")
    evidence: str = ""             # what was read or run
    finding: str = ""              # the gate's line ("" = nothing to fix)


# --------------------------------------------------------------------------- #
# From the request
# --------------------------------------------------------------------------- #

def _name_like(name: str) -> bool:
    return len(name) >= 3 and name.lower() not in STOP_WORDS and \
        (any(c.isupper() for c in name) or any(c in name for c in "_./"))


def is_path(name: str) -> bool:
    return "/" in name or bool(re.search(r"\.\w{1,5}$", name))


def rename_pairs(text: str) -> list[tuple[str, str]]:
    """(old, new) of the renames and moves the request asks for: identifiers or paths, never plain words."""
    pairs = []
    for pattern in (RENAME_PATTERN, BECOMES):
        for match in pattern.finditer(text or ""):
            old, new = match.group(1).rstrip("./"), match.group(2).rstrip("./")
            if old != new and _name_like(old) and _name_like(new):
                pairs.append((old, new))
    return list(dict.fromkeys(pairs))


def deleted_paths(text: str) -> list[str]:
    """The project files the request asks to delete ("delete utils.py"; "do not delete x.py" is not one)."""
    found = []
    for match in DELETE_PATTERN.finditer(text or ""):
        if NEGATED_BEFORE.search(text[max(0, match.start() - 40):match.start()]):
            continue
        found.append(match.group(1).removeprefix("./"))
    return list(dict.fromkeys(found))


def named_tests(text: str) -> list[str]:
    """The tests a request names as failing ("tests/test_x.py::test_y fails", "il test test_y fallisce")."""
    if not text or not FAILING_WORDS.search(text):
        return []
    ids = [match.group(1).removeprefix("./") for match in TEST_ID.finditer(text)]
    covered = {test.rsplit("::", 1)[-1] for test in ids}
    names = [name for name in TEST_NAME.findall(TEST_ID.sub(" ", text)) if name not in covered]
    return list(dict.fromkeys(ids + names))


def checks_of_pairs(pairs: list[tuple[str, str]]) -> list[RequestCheck]:
    """The checks of (old, new) pairs: a path to a path is a move, a name to a code file a symbol move, a name to a
    name a rename; a path to a plain word says nothing checkable."""
    checks = []
    for old, new in pairs:
        if is_path(old) and is_path(new):
            checks.append(RequestCheck(MOVE, old, new))
        elif is_path(new) and not is_path(old) and PurePosixPath(new).suffix in CODE_SUFFIXES:
            checks.append(RequestCheck(MOVE_SYMBOL, old, new))        # "move parse_date to utils/dates.py"
        elif not is_path(old) and not is_path(new):
            checks.append(RequestCheck(RENAME, old, new))
    return checks


def checks_from_request(text: str, protected: tuple = ()) -> list[RequestCheck]:
    """Every deterministic check the request allows (protected: the globs of request_protections.py)."""
    checks = checks_of_pairs(rename_pairs(text))
    moved = {check.subject for check in checks if check.kind == MOVE}
    checks += [RequestCheck(DELETE, path) for path in deleted_paths(text) if path not in moved]
    checks += [RequestCheck(UNTOUCHED, glob) for glob in protected or ()]
    checks += [RequestCheck(NAMED_TEST, test) for test in named_tests(text)]
    return checks


# --------------------------------------------------------------------------- #
# Reading the project
# --------------------------------------------------------------------------- #

def excluded(relative: str) -> bool:
    """History and vendored files: an old name there is not the turn's to change."""
    path = PurePosixPath(relative)
    if HISTORY_NAME.match(path.name) or any(part.lower() in VENDORED_DIRS for part in path.parts[:-1]):
        return True
    lowered = relative.lower()
    return any(lowered.startswith(folder) or f"/{folder}" in lowered for folder in HISTORY_DIRS)


def project_files(root: Path, protected: tuple = ()) -> list[tuple[str, str]]:
    """(relative path, text) of the project's text files, bounded; history, vendored and protected files left out."""
    from engine.coding.workspace.request_protections import match
    found = []
    for folder, directories, names in foreign_dirs.walk(root):
        directories[:] = sorted(d for d in directories if d not in SKIPPED_DIRS and not d.startswith("."))
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix.lower() not in TEXT_SUFFIXES and name.upper() not in ("README", "CHANGELOG"):
                continue
            rel = path.relative_to(root).as_posix()
            if excluded(rel) or (protected and match(rel, protected)):
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                found.append((rel, path.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
            if len(found) >= MAX_SCANNED_FILES:
                return found
    return found


def _locations(found: list[str]) -> str:
    return ", ".join(found[:MAX_LOCATIONS]) + (f" (+{len(found) - MAX_LOCATIONS} more)"
                                               if len(found) > MAX_LOCATIONS else "")


def _occurrences(files: list[tuple[str, str]], pattern: re.Pattern, new_word: str) -> tuple[list[str], bool]:
    """(file:line of the old name on lines without the new one, the new name is somewhere)."""
    found, renamed = [], False
    for rel, text in files:
        renamed = renamed or new_word in text
        for number, line in enumerate(text.splitlines(), 1):
            if pattern.search(line) and new_word not in line:
                found.append(f"{rel}:{number}")
    return found, renamed


# --------------------------------------------------------------------------- #
# The checks
# --------------------------------------------------------------------------- #

class _Files:
    """The project's files, read once for every check of a call."""

    def __init__(self, root: Path, protected: tuple):
        self.root, self.protected, self._files = root, protected, None

    def get(self) -> list[tuple[str, str]]:
        if self._files is None:
            self._files = project_files(self.root, self.protected)
        return self._files


def _rename(check: RequestCheck, files: _Files) -> CheckResult:
    old, new = check.subject, check.target
    found, renamed = _occurrences(files.get(), re.compile(r"(?<![\w])" + re.escape(old) + r"(?![\w])"), new)
    scanned = f"{len(files.get())} project files read (history, vendored and protected files excluded)"
    if not renamed:
        return CheckResult(check, False, f"{new} is in none of the {scanned}")
    if found:
        return CheckResult(check, False, f"{old} still at {_locations(found)}",
                           f"the request renames {old} to {new}, but {old} is still used at {_locations(found)}")
    return CheckResult(check, True, f"no {old} left and {new} present: {scanned}")


def _move(check: RequestCheck, root: Path, files: _Files) -> CheckResult:
    old, new = check.subject, check.target
    old_there, new_there = (root / old).exists(), (root / new).exists()
    if not new_there:
        return CheckResult(check, False, f"{new} does not exist",
                           f"the request moves {old} to {new}, but {new} does not exist")
    problems = [f"both {old} and {new} exist"] if old_there else []
    findings = [f"the request moves {old} to {new}, but {old} is still there"] if old_there else []
    if old.endswith(".py") and new.endswith(".py"):
        module, new_module = old[:-3].replace("/", "."), new[:-3].replace("/", ".")
        found, _ = _occurrences(files.get(), re.compile(r"(?<![\w.])" + re.escape(module) + r"(?![\w])"), new_module)
        if found:
            problems.append(f"{module} still imported at {_locations(found)}")
            findings.append(f"the request renames {old} to {new}, but {old} is still used at {_locations(found)}")
    if problems:
        return CheckResult(check, False, "; ".join(problems), "; ".join(findings))
    return CheckResult(check, True, f"{old} is gone and {new} exists")


def _move_symbol(check: RequestCheck, root: Path) -> CheckResult:
    name, target = check.subject, root / check.target
    try:
        text = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None
    except OSError:
        text = None
    if text is None:
        return CheckResult(check, False, f"{check.target} does not exist",
                           f"the request moves {name} to {check.target}, but {check.target} does not exist")
    if re.search(DEFINITION.format(name=re.escape(name)), text, re.M):
        return CheckResult(check, True, f"{check.target} defines {name}")
    return CheckResult(check, False, f"{check.target} does not define {name}",
                       f"the request moves {name} to {check.target}, but {check.target} does not define it")


def _delete(check: RequestCheck, root: Path) -> CheckResult:
    if (root / check.subject).exists():
        return CheckResult(check, False, f"{check.subject} exists",
                           f"the request deletes {check.subject}, but it is still there")
    return CheckResult(check, True, f"{check.subject} is gone")


def _untouched(check: RequestCheck, changed: list[str] | None, complete: bool = True) -> CheckResult:
    """complete False: the commands' changes could not be read (a change found is still proof, none is not)."""
    from engine.coding.workspace.request_protections import describe, match
    touched = [path for path in changed or () if match(path, (check.subject,))]
    if touched:
        return CheckResult(check, False, f"changed: {', '.join(touched)}",
                           ", ".join(f"{path} ({describe(check.subject)})" for path in touched))
    if changed is None or not complete:
        return CheckResult(check, None, "the turn's changes could not all be read")
    return CheckResult(check, True, f"none of {describe(check.subject)} changed in the turn "
                                    "(write tools and commands checked)")


def _same_test(test_id: str, named: str) -> bool:
    test_id, named = test_id.replace("\\", "/").removeprefix("./"), named.replace("\\", "/").removeprefix("./")
    bare = test_id.split("[", 1)[0]
    if "::" in named:
        return bare == named or bare.endswith("/" + named) or named.endswith("/" + bare)
    return bare.rsplit("::", 1)[-1] == named


def _named_test(check: RequestCheck, status: dict[str, str] | None) -> CheckResult:
    if status is None:
        return CheckResult(check, None, "no test evidence of the turn")
    outcomes = {test_id: state for test_id, state in status.items() if _same_test(test_id, check.subject)}
    failing = [test_id for test_id, state in outcomes.items() if state in ("failed", "error")]
    if failing:
        return CheckResult(check, False, f"{failing[0]} fails in the last run after the last edit",
                           f"the request names the failing test {check.subject}: it still fails after your last edit")
    if any(state == "passed" for state in outcomes.values()):
        return CheckResult(check, True, f"{check.subject} passed in a run after the last edit")
    return CheckResult(check, None, f"{check.subject} has not run since the last edit",
                       f"the request names the failing test {check.subject}: it has not run since your last edit "
                       "(run it)")


def run_checks(root: Path, checks: list[RequestCheck], *, changed: list[str] | None = None,
               status: dict[str, str] | None = None, protected: tuple = (), complete: bool = True) -> list[CheckResult]:
    """
    The results of the checks on the project now. changed: project-relative paths changed in the turn (None =
    unknown; complete False: only some of them are known); status: test id -> passed / failed / error / skipped of
    the runs after the last edit (None = no verification evidence); protected: the request's protected globs (left
    out of the name search).
    """
    files, results = _Files(Path(root), tuple(protected or ())), []
    for check in checks:
        try:
            if check.kind == RENAME:
                results.append(_rename(check, files))
            elif check.kind == MOVE:
                results.append(_move(check, Path(root), files))
            elif check.kind == MOVE_SYMBOL:
                results.append(_move_symbol(check, Path(root)))
            elif check.kind == DELETE:
                results.append(_delete(check, Path(root)))
            elif check.kind == UNTOUCHED:
                results.append(_untouched(check, changed, complete))
            elif check.kind == NAMED_TEST:
                results.append(_named_test(check, status))
        except Exception as exc:                     # a help: a crashed check is "not checked", never "met"
            logger.warning("Request check %s failed: %s", check, exc)
            results.append(CheckResult(check, None, f"the check failed: {type(exc).__name__}"))
    return results


def finding_lines(results: list[CheckResult]) -> list[str]:
    """The final gate's lines: one per finding, the protected paths changed gathered in one line."""
    lines, touched = [], []
    for result in results:
        if not result.finding:
            continue
        if result.check.kind == UNTOUCHED:
            touched.append(result.finding)
        else:
            lines.append(result.finding)
    if touched:
        lines.append(f"the request says not to change these files, but they changed: {', '.join(touched)}")
    return list(dict.fromkeys(lines))


# --------------------------------------------------------------------------- #
# A coding turn
# --------------------------------------------------------------------------- #

def request_of(loop: Any) -> str:
    return str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")


def test_status(loop: Any, root: Path) -> dict[str, str] | None:
    """Test id -> outcome of the verification's runs after the last edit (None without a session on this project)."""
    session = getattr(loop, "verification", None)
    evidence = getattr(session, "evidence", None)
    if evidence is None or not hasattr(evidence, "latest_status"):
        return None
    try:
        if Path(session.root).resolve() != Path(root).resolve():
            return None
        return dict(evidence.latest_status())
    except Exception as exc:
        logger.debug("Test status not read: %s", exc)
        return None


def command_changes(loop: Any, root: Path) -> list[str] | None:
    """Project-relative paths a command changed in this turn (the turn's command snapshot); [] without one, None when
    it could not be read."""
    context, store = loop._ctx, getattr(loop._services, "checkpoints", None)
    if store is None or not hasattr(store, "snapshots"):
        return []
    try:
        token = store.turn_token(context.conversation_id) if hasattr(store, "turn_token") else ""
        number = store.turn_number(context.conversation_id) if hasattr(store, "turn_number") else None
        current = [item for item in store.snapshots(context.conversation_id) or []
                   if (token and item.get("token") == token) or (not token and str(item.get("turn")) == str(number))]
        if not current:
            return []
        from engine.coding.workspace.command_snapshot import differences
        snapshot, found = current[0], []
        top = Path(snapshot.get("top") or snapshot.get("root") or root)
        for _status, path in differences(snapshot):
            absolute = (top / path) if snapshot.get("top") else (Path(snapshot.get("root") or root) / path)
            try:
                found.append(absolute.resolve().relative_to(Path(root).resolve()).as_posix())
            except (OSError, ValueError):
                continue
        return found
    except Exception as exc:
        logger.debug("Command changes not read: %s", exc)
        return None


def for_loop(loop: Any, changes=None) -> list[CheckResult]:
    """The results for a coding turn on its project ([] when the request allows no check). Blocking: off the loop."""
    root = Path(loop._ctx.project_root)
    protected = tuple(getattr(loop._ctx, "request_protected", None) or ())
    checks = checks_from_request(request_of(loop), protected)
    if not checks:
        return []
    changed, complete = None, True
    if any(check.kind == UNTOUCHED for check in checks):
        from engine.coding.verification.final_gate import _changed, turn_changes
        edited = [rel for rel, _original in _changed(root, turn_changes(loop) if changes is None else changes)]
        commanded = command_changes(loop, root)
        changed, complete = list(dict.fromkeys(edited + (commanded or []))), commanded is not None
    status = test_status(loop, root) if any(check.kind == NAMED_TEST for check in checks) else None
    return run_checks(root, checks, changed=changed, status=status, protected=protected, complete=complete)


async def of_turn(loop: Any) -> list[CheckResult]:
    """for_loop off the event loop, for the requirements check: [] without a project. Never raises."""
    try:
        if getattr(getattr(loop, "_ctx", None), "project_root", None) is None:
            return []
        import asyncio
        from engine.coding.verification.properties.results import request_results   # LAB-3: what already ran
        return await asyncio.to_thread(for_loop, loop) + request_results(loop)
    except Exception as exc:                                  # a help: the other checks and the judge go on
        logger.warning("Request checks failed: %s", exc)
        return []


__all__ = ["CheckResult", "RequestCheck", "checks_from_request", "deleted_paths", "finding_lines", "for_loop",
           "named_tests", "of_turn", "project_files", "rename_pairs", "run_checks"]
