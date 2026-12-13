"""
Protections stated in the request ("non toccare i test", "don't modify the tests", "senza modificare config.py"):
the paths the user said not to change, as globs the turn's write tools refuse.

Bench 2026-12-12 (v2 tasks 12 and 19, qwen3.5:9b): "non toccare i test" / "Do not change the tests in test/" were
read only by the end-of-turn requirements check, while the acceptance and reproduction notes asked for new tests in
the same folder; the model wrote them, and the grader counted a protected file written.

  globs_from_request(text)        the protected globs of a request: TESTS (every test file and tests folder) when it
                                  forbids changing the tests, plus the files / folders named after a prohibition
                                  ("without changing b.py", "non toccare planner/"), each clause read on its own
  forbids_test_edits(text)        the request forbids changing the tests (any of its languages below)
  covers_tests(globs)             the globs protect the tests
  match(relative, globs)          the glob that protects a project-relative path ("" = none)
  write_refusal(path, context)    the refusal text for a write tool (None = allowed); read by
                                  engine/coding/workspace/protected_paths.write_problem, so every write tool that
                                  checks CarlEgid's own folders refuses these paths too

The globs live on the turn's ToolContext as `request_protected` (set by engine/agents/chat/turn_phases/loop_run.py for
a coding turn on an open project); a context without them is unchanged. The request's own permission wins: a request
that asks to change the tests (integrity_guard.asks_to_change_tests) protects none.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path, PurePosixPath
from typing import Any

TESTS = "<tests>"                      # every test file and everything under a tests folder
TEST_FOLDERS = frozenset({"tests", "test", "spec", "specs", "__tests__", "testing"})

# Multilingual user-input data: a prohibition on changing the tests (keep the languages when editing)
_VERB_EN = r"(?:touch|change|modify|edit|alter|update|rewrite|delete|remove|add to|weaken)\w*"
_VERB_IT = r"(?:toccar\w*|tocca|modific\w*|cambi\w*|alterar\w*|riscriv\w*|aggiorn\w*|cancell\w*|rimuov\w*|editar\w*)"
# Up to four words (a path counts as one) between the verb and "tests", never across a conjunction ("non toccare X ma
# aggiorna i test" protects X only)
_GAP = r"(?:(?!(?:and|or|but|then|ma|e|o|però|poi|et|ou|mais|y|pero|und|aber)\b)\S+\s+){0,4}?"
TESTS_FORBIDDEN = re.compile(
    rf"\b(?:don'?t|do not|never|without|must not|mustn'?t|should not|shouldn'?t|cannot|can'?t|no need to)\s+"
    rf"(?:\w+\s+){{0,2}}?{_VERB_EN}\s+{_GAP}(?:unit\s+|existing\s+)?tests?\b"
    rf"|\b(?:leave|keep)\s+(?:the\s+|all\s+)?(?:existing\s+)?tests?\s+(?:\w+\s+){{0,2}}?"
    rf"(?:alone|as they are|as it is|untouched|unchanged|intact)\b"
    rf"|\btests?\s+(?:\w+\s+){{0,3}}?(?:must|should|may)\s+not\s+(?:be\s+)?{_VERB_EN}"
    rf"|\btests?\s+(?:are|is)\s+(?:read[- ]only|off[- ]limits|protected)\b"
    rf"|\b(?:non|mai|senza)\s+(?:\w+\s+){{0,2}}?{_VERB_IT}\s+{_GAP}(?:i\s+|il\s+|gli\s+|le\s+|alcun\s+)?test\b"
    rf"|\b(?:i\s+|il\s+)?test\s+(?:\w+\s+){{0,2}}?non\s+(?:vanno|devono|si\s+devono|deve|va)\s+(?:essere\s+)?{_VERB_IT}"
    rf"|\blascia\w*\s+(?:stare\s+)?(?:i\s+|il\s+)?test\s+(?:\w+\s+){{0,2}}?(?:com'?\s*è|come\s+sono|invariat\w*|intatt\w*|stare)"
    rf"|\bne\s+(?:touche|modifie|change)\w*\s+pas\s+(?:\w+\s+){{0,2}}?tests?\b"
    rf"|\bsans\s+(?:toucher|modifier|changer)\s+(?:\w+\s+){{0,2}}?tests?\b"
    rf"|\bno\s+(?:toques|modifiques|cambies|edites)\s+(?:\w+\s+){{0,2}}?(?:tests?|pruebas)\b"
    rf"|\bsin\s+(?:tocar|modificar|cambiar)\s+(?:\w+\s+){{0,2}}?(?:tests?|pruebas)\b"
    rf"|\btests?\s+(?:\w+\s+){{0,2}}?nicht\s+(?:ändern|anfassen|verändern|anpassen)\b"
    rf"|\bohne\s+(?:\w+\s+){{0,2}}?tests?\s+zu\s+(?:ändern|verändern|anpassen)\b",
    re.IGNORECASE)
# Multilingual user-input data: a prohibition naming files or folders (keep the languages when editing)
PROHIBITION = re.compile(
    r"\b(?:don'?t|do not|never|without|must not)\s+(?:touch|touching|change|changing|modify|modifying|edit|editing|"
    r"alter|altering)\b|\b(?:leave|keep)\b[^.;\n]{0,60}\b(?:untouched|unchanged|as it is|as is|alone)\b"
    r"|\b(?:non|senza)\s+(?:toccare|modificare|cambiare|alterare)\b|\blascia\w*\b[^.;\n]{0,60}\b(?:com'?\s*è|invariat\w*)"
    r"|\bne\s+(?:touche|modifie)\w*\s+pas\b|\bsans\s+(?:toucher|modifier)\b|\bno\s+(?:toques|modifiques)\b"
    r"|\bsin\s+(?:tocar|modificar)\b|\bnicht\s+(?:ändern|anfassen)\b|\bohne\s+\w+\s+zu\s+ändern\b",
    re.IGNORECASE)
CLAUSE_END = re.compile(r"[.;:!?](?:\s|$)|\n\s*\n|,\s+(?!(?:[\w-]+/)*[\w.-]+\.\w{1,5}\b|[\w.-]+/)")
FOLDER_MENTION = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)+)(?![\w.-])")


def forbids_test_edits(text: str) -> bool:
    """The request forbids changing the tests ("non toccare i test", "do not change the tests in test/")."""
    if not text or not TESTS_FORBIDDEN.search(text):
        return False
    from engine.coding.verification.integrity_guard import asks_to_change_tests
    return not asks_to_change_tests(TESTS_FORBIDDEN.sub(" ", text))     # "fix the test, don't touch the others"


def _clauses_after_prohibitions(text: str) -> list[str]:
    """The text of each clause from a prohibition to its end ("without changing b.py, fix a.py" -> "... b.py")."""
    found = []
    for match in PROHIBITION.finditer(text or ""):
        rest = text[match.start():]
        end = CLAUSE_END.search(rest, len(match.group(0)))
        found.append(rest[:end.start()] if end else rest)
    return found


def globs_from_request(text: str) -> tuple[str, ...]:
    """The globs the request protects (project-relative, "/" separators); () when it protects nothing."""
    from engine.agents.modes.requirements import files_in

    globs: list[str] = [TESTS] if forbids_test_edits(text) else []
    for clause in _clauses_after_prohibitions(text):
        globs += files_in(clause)
        globs += [folder.rstrip("/") + "/*" for folder in FOLDER_MENTION.findall(clause)
                  if not any(folder.rstrip("/").endswith(name) for name in ("http:", "https:"))]
    return tuple(dict.fromkeys(glob.removeprefix("./") for glob in globs if glob))


def covers_tests(globs) -> bool:
    return TESTS in tuple(globs or ())


def is_test_path(relative: str) -> bool:
    """A test file, or a file under a tests folder (tests/, test/, spec/, __tests__/), or a conftest.py."""
    from engine.coding.verification.impact import is_test_file

    path = PurePosixPath(str(relative).replace("\\", "/"))
    return (is_test_file(path.as_posix()) or path.name == "conftest.py"
            or any(part.lower() in TEST_FOLDERS for part in path.parts[:-1]))


def match(relative: str, globs) -> str:
    """The glob of `globs` that protects the project-relative path ("" = not protected)."""
    path = str(relative).replace("\\", "/").removeprefix("./")
    for glob in globs or ():
        if glob == TESTS:
            if is_test_path(path):
                return glob
        elif path == glob or fnmatch.fnmatchcase(path, glob) or path.endswith("/" + glob) \
                or (glob.endswith("/*") and path.startswith(glob[:-1])):
            return glob
    return ""


def describe(glob: str) -> str:
    return "the tests (test files and tests folders)" if glob == TESTS else glob


def write_refusal(path: Path | str, context: Any) -> str | None:
    """Why a write tool may not write `path` in this turn (None = the request protects nothing there)."""
    globs = tuple(getattr(context, "request_protected", None) or ())
    root = getattr(context, "project_root", None)
    if not globs or root is None:
        return None
    try:
        relative = Path(path).expanduser().resolve().relative_to(Path(root).resolve()).as_posix()
    except (OSError, ValueError, RuntimeError):
        return None                                   # outside the project: the request speaks of the project
    hit = match(relative, globs)
    if not hit:
        return None
    return (f"REFUSED: the user's request says not to change {describe(hit)}, and {relative} is one of them. Leave it "
            "as it is: change the code instead, and use the existing tests (run_tests) or a script in the chat's "
            "scratch folder to reproduce and verify.")


__all__ = ["TESTS", "covers_tests", "describe", "forbids_test_edits", "globs_from_request", "is_test_path", "match",
           "write_refusal"]
