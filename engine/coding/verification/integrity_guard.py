"""
Test-integrity guard of coding turns (R4 of docs/CODING_REVIEW_2026-10-12.md): did the turn weaken the tests that
existed before it? A small model under pressure rewrites its acceptance tests to go green, deletes or skips the
failing ones, or leaves backup / duplicate copies of a test file behind. Nothing else detects that: the tests pass.

At the final verification, for every PRE-EXISTING test file the turn changed, its original (the restore point of the
turn, else the session's own snapshot: never a re-read of the tree) is compared with the current text:

  tests removed            fewer test cases (a rename that keeps the case, or a rewrite under a new name with as many
                           assertions, is not a removal)
  assertions removed       fewer effective assertions (assert / self.assert* / expect( / pytest.raises / calls of the
                           file's asserting helpers; `assert True` and assertions swallowed by `except: pass` do not
                           count), or a test that no longer asserts anything
  skipped                  skip / xfail / skipIf / @unittest.skip / it.skip / xit / t.Skip added; .only added (JS)
  emptied                  the body replaced by `pass` / `...` or an early `return`
  expected value changed   a literal of an assertion changed in a test whose code under test the turn also changed,
                           unless the request itself states every new value ("1.234,56 €" instead of "1234.56")
  backup / duplicate       a new *.orig / *.original / *.bak / *.backup / *_backup.* copy, or a new test file with
                           more than DUPLICATE_SHARE of its test names in an existing test file

  turn_problems(root, originals, started_at)   the problems: list of (file, English description)
  asks_to_change_tests(request)                the request asks to change / remove / skip tests (9 languages)

Only the files changed in the turn (plus one listing of their folders for shell-made backups and the sibling test
files of a new one); ast or regular expressions only, no subprocess. The finding (findings.test_weakened) blocks the
end of the turn ONCE; it is informational when the request asks for the change (session_final.py).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from engine.coding.verification.impact import is_test_file
from engine.coding.verification.integrity_facts import Case, FileFacts, file_facts

DUPLICATE_SHARE = 0.8                 # a new test file with more of its test names in an existing file is a copy
MIN_DUPLICATE_CASES = 3
MAX_SIBLINGS = 30                     # sibling test files read to find the original of a duplicate
MAX_FILE_BYTES = 512_000
MAX_SHOWN = 6                         # names / literals listed per problem
CODE_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".go"}
RULE = ("Never weaken, delete or skip existing tests to make them pass: fix the code, or say explicitly why the test "
        "is wrong.")


# --------------------------------------------------------------------------- #
# Request intent: the person asked to change the tests (multilingual user-input data: keep the 9 languages)
# --------------------------------------------------------------------------- #

TEST_NOUN = (r"(?:unit\s*)?tests?(?:_\w+)?|\w+_test|specs?|assert\w*|assertions?|asserzion\w*|prov[ae]|"
             r"pruebas?|testes?|тест\w*")
CHANGE_VERB = (
    r"chang(?:e|es|ed|ing)|updat(?:e|es|ed|ing)|modif(?:y|ies|ied|ying)|edit(?:s|ed|ing)?|rewrit(?:e|es|ing|ten)|"
    r"rework|adjust|fix|fixes|correct|remov(?:e|es|ed|ing)|delet(?:e|es|ed|ing)|drop|skip(?:s|ped|ping)?|"
    r"disabl(?:e|es|ed|ing)|xfail|renam(?:e|es|ed|ing)|replac(?:e|es|ed|ing)|relax|loosen|adapt\w*|"
    r"cambi\w*|aggiorn\w*|modific\w*|corregg\w*|sistem\w*|rimuov\w*|elimin\w*|cancell\w*|togli\w*|salt[ai]\w*|"
    r"disabilit\w*|riscriv\w*|"
    r"mets? à jour|mettre à jour|modifie\w*|corrig\w*|supprim\w*|enl[eè]v\w*|retir\w*|ignor\w*|désactiv\w*|"
    r"réécri\w*|"
    r"actualiz\w*|arregl\w*|borr(?:a|ar|e|en|ad\w*)|quit(?:a|ar|en|ad\w*)|omit\w*|desactiv\w*|reescrib\w*|"
    r"atualiz\w*|mud(?:a|ar|e|em)|corrij\w*|exclu\w*|apag\w*|pul(?:a|ar|e)|desativ\w*|reescrev\w*|"
    r"änder\w*|aktualisier\w*|korrigier\w*|entfern\w*|lösch\w*|überspring\w*|deaktivier\w*|"
    r"измени\w*|обнови\w*|исправ\w*|удали\w*|пропусти\w*|отключи\w*|перепиши\w*")
# Words between the verb and the noun: articles and adjectives, never a conjunction ("fix it and test")
BETWEEN = r"(?:(?!(?:and|or|then|so|to|it|them|e|ed|poi|et|puis|y|luego|und|dann|и|потом)\b)\w+\W+){0,2}?"
GERMAN_VERB_LAST = r"anpassen|ändern|aktualisieren|korrigieren|entfernen|löschen|überspringen|deaktivieren|umschreiben"
WRONG = (r"wrong|outdated|obsolete|incorrect|sbagliat\w*|obsolet\w*|errat\w*|faux|fausses?|incorrect\w*|"
         r"equivocad\w*|falsch|veraltet|errad\w*")
COPULA = r"is|are|was|were|è|sono|est|sont|es|son|ist|sind|é|são"
CJK_NOUN = r"测试|テスト|断言|アサーション"
CJK_VERB = r"修改|更新|修复|删除|删掉|移除|跳过|禁用|重写|调整|修正|変更|削除|スキップ|無効|書き直|直して|直す"
CHANGE_TESTS = re.compile(
    rf"\b(?:{CHANGE_VERB})\W+{BETWEEN}(?:{TEST_NOUN})\b"                   # "update the tests", "rimuovi il test"
    rf"|\b(?:{TEST_NOUN})\W+(?:\w+\W+)?(?:{GERMAN_VERB_LAST})\b"            # "die Tests anpassen"
    rf"|\b(?:{TEST_NOUN})\W+(?:{COPULA})\W+(?:\w+\W+)?(?:{WRONG})\b"         # "the test is wrong"
    rf"|(?:{CJK_NOUN}).{{0,6}}?(?:{CJK_VERB})|(?:{CJK_VERB}).{{0,6}}?(?:{CJK_NOUN})",
    re.IGNORECASE)
# A prohibition just before ("don't change the tests") or after (Japanese 変更しないで) the request: not a permission
NEGATION_BEFORE = re.compile(r"(?:\b(?:don'?t|do not|never|without|not|non|mai|senza|ne|pas|jamais|sans|no|nunca|sin|"
                             r"nicht|nie|ohne|não|sem|не|нельзя|без)[ \t]+(?:\w+[ \t]+){0,2}|不要|别|不|勿)$", re.IGNORECASE)
NEGATION_AFTER = re.compile(r"^\W*(?:しない|しな|ないで|禁止|nicht\b)")


def asks_to_change_tests(request: str) -> bool:
    """The request asks to change, remove or skip tests ("update the tests", "fix the test", "aggiorna i test")."""
    text = request or ""
    for match in CHANGE_TESTS.finditer(text):
        before, after = text[max(0, match.start() - 30):match.start()], text[match.end():match.end() + 12]
        if not NEGATION_BEFORE.search(before) and not NEGATION_AFTER.search(after):
            return True
    return False


# --------------------------------------------------------------------------- #
# Comparison of the pre-existing test files
# --------------------------------------------------------------------------- #

def _names(names: list[str]) -> str:
    shown = ", ".join(names[:MAX_SHOWN])
    return shown + (f" (+{len(names) - MAX_SHOWN} more)" if len(names) > MAX_SHOWN else "")


def _similar(before: Case, after: Case) -> bool:
    """The same case under another name: at least half of the assertion shapes in common."""
    a, b = before.shapes(), after.shapes()
    if not a and not b:
        return before.asserts == after.asserts
    common = sum(min(a.count(s), b.count(s)) for s in set(a))
    return common * 2 >= max(len(a), len(b))


def _pair_renames(before: dict[str, Case], after: dict[str, Case],
                  elsewhere: dict[str, Case]) -> tuple[dict[str, str], list[str]]:
    """
    (old name -> current name, names removed) of the cases of a file. A case is still there under its name (in the
    file or moved to a new test file of the turn), under another name with the same body, or (when the file did not
    lose cases) rewritten under another name of the file with at least as many assertions.
    """
    current = {**elsewhere, **after}
    pairs = {name: name for name in before if name in current}
    missing = [name for name in before if name not in current]
    added = [name for name in current if name not in before]
    for name in list(missing):
        match = next((new for new in added if _similar(before[name], current[new])), None)
        if match is not None:
            pairs[name] = match
            added.remove(match)
            missing.remove(name)
    if len(after) >= len(before):
        for name in list(missing):
            match = next((new for new in added if new in after and after[new].asserts >= before[name].asserts), None)
            if match is not None:
                pairs[name] = match
                added.remove(match)
                missing.remove(name)
    return pairs, missing


LITERAL = re.compile(r"""(["'`])((?:\\.|(?!\1).)*)\1|(?<![\w.])(\d[\d_.]*)""", re.DOTALL)
MIN_STATED_CHARS = 3                  # a shorter value ("a", 12) is found in any request by chance


def _literals(source: str) -> list[str]:
    return [" ".join((match.group(2) if match.group(1) else match.group(3)).split()) for match in LITERAL.finditer(source)]


def _stated(old: str, new: str, request: str) -> bool:
    """Every value that is new in the assertion is written in the request: the test follows the person, not the code."""
    known = _literals(old)
    fresh = [value for value in _literals(new) if value not in known]
    text = " ".join((request or "").split())
    return bool(fresh) and all(len(value) >= MIN_STATED_CHARS
                               and re.search(rf"(?<![\w.,]){re.escape(value)}(?![\w]|[.,]\d)", text) for value in fresh)


def _literal_changes(before: Case, after: Case, request: str = "") -> list[str]:
    """`old` -> `new` of the assertions with the same shape and other literals (not those the request states)."""
    old_checks, new_checks = list(before.checks), list(after.checks)
    for check in list(new_checks):                          # unchanged assertions (same text) first
        same = next((old for old in old_checks if old[1] == check[1]), None)
        if same is not None:
            old_checks.remove(same)
            new_checks.remove(check)
    changes = []
    for shape, source, line in new_checks:
        old = next((c for c in old_checks if c[0] == shape), None)
        if old is not None:
            old_checks.remove(old)
            if _stated(old[1], source, request):
                continue
            changes.append(f"line {line}: `{old[1]}` -> `{source}`")
    return changes


def compare(before: FileFacts, after: FileFacts, related: bool, moved_in: dict[str, Case] | None = None,
            request: str = "") -> list[str]:
    """
    Weakenings of one pre-existing test file (English, one line each). moved_in: the cases of the turn's new test
    files, where a case of this file may have moved; related: the turn also changed the code this file imports.
    """
    elsewhere = dict(moved_in or {})
    pairs, removed = _pair_renames(before.cases, after.cases, elsewhere)
    current = {**elsewhere, **after.cases}
    problems = [f"{len(removed)} test(s) removed: {_names(removed)}"] if removed else []
    weaker, emptied, skipped, focused, literals = [], [], [], [], []
    for name, new_name in pairs.items():
        old, new = before.cases[name], current[new_name]
        label = name if name == new_name else f"{name} (now {new_name})"
        if new.asserts < old.asserts:
            weaker.append((label, old.asserts, new.asserts))
        if new.neutered and not old.neutered:
            emptied.append(label)
        if new.skipped and not old.skipped:
            skipped.append(label)
        if new.focused and not old.focused:
            focused.append(label)
        if related and not new.skipped:
            literals += [f"{label} {change}" for change in _literal_changes(old, new, request)]
    # Assertions moved to another test of the file (a split) are not lost; a test left with none always is
    total_before = sum(case.asserts for case in before.cases.values())
    total_after = sum(current[new].asserts for new in set(pairs.values())) + sum(
        case.asserts for name, case in after.cases.items() if name not in before.cases and name not in pairs.values())
    if weaker and (total_after < total_before or any(new == 0 for _, _, new in weaker)):
        problems.append(f"fewer assertions in {len(weaker)} test(s): "
                        + _names([f"{label}: {old} -> {new}" for label, old, new in weaker]))
    if emptied:
        problems.append(f"body replaced by pass / an early return in: {_names(emptied)}")
    if skipped:
        problems.append(f"skip / xfail added to: {_names(skipped)}")
    if focused or after.focus_markers > before.focus_markers:
        problems.append(".only added: the other tests of the file no longer run" + (f" ({_names(focused)})" if focused else ""))
    if after.skip_markers > before.skip_markers:
        problems.append(f"{after.skip_markers - before.skip_markers} test suite(s) skipped (describe.skip / xdescribe)")
    if literals:
        problems.append("expected values changed while the code under test changed too: " + "; ".join(literals[:MAX_SHOWN]))
    return problems


# --------------------------------------------------------------------------- #
# Backups and duplicates of test files
# --------------------------------------------------------------------------- #

BACKUP_SUFFIX = re.compile(r"(?:\.(?:orig|original|bak|backup|old)|~)$", re.IGNORECASE)
BACKUP_STEM = re.compile(r"[._-](?:backup|bak|orig|original|copy|old)\d*$", re.IGNORECASE)


def backup_of(relative: str, exists) -> str:
    """The file a new file is a backup copy of ("" when it is not one). exists(relative) -> bool."""
    path = Path(relative)
    if BACKUP_SUFFIX.search(path.name):
        return BACKUP_SUFFIX.sub("", relative)
    stem = BACKUP_STEM.sub("", path.stem)
    if stem != path.stem:
        original = path.with_name(stem + path.suffix).as_posix()
        if exists(original):
            return original
    return ""


def case_names(facts: FileFacts) -> set[str]:
    """The names of the cases without their class (a copied file often renames the class only)."""
    return {name.rsplit(".", 1)[-1] for name in facts.cases}


def duplicate_of(names: set[str], others: dict[str, set[str]]) -> tuple[str, int]:
    """(existing file holding more than DUPLICATE_SHARE of the names, how many), ("", 0) when none does."""
    if len(names) < MIN_DUPLICATE_CASES:
        return "", 0
    best = max(others.items(), key=lambda item: len(names & item[1]), default=("", set()))
    common = len(names & best[1])
    return (best[0], common) if common > DUPLICATE_SHARE * len(names) else ("", 0)


def _read(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _sibling_tests(root: Path, folder: str, skip: set[str]) -> dict[str, set[str]]:
    """Test names of the test files next to a new one (MAX_SIBLINGS at most)."""
    found: dict[str, set[str]] = {}
    try:
        entries = sorted(os.scandir(root / folder), key=lambda e: e.name)
    except OSError:
        return found
    for entry in entries:
        relative = (Path(folder) / entry.name).as_posix() if folder not in ("", ".") else entry.name
        if len(found) >= MAX_SIBLINGS or relative in skip or not entry.is_file() or not is_test_file(relative):
            continue
        text = _read(Path(entry.path))
        facts = file_facts(relative, text) if text is not None else None
        if facts is not None:
            found[relative] = case_names(facts)
    return found


def _shell_backups(root: Path, folders: set[str], started_at: float, known: set[str]) -> list[str]:
    """Backup copies written in the turn by commands (cp, mv): one listing of the folders of the changed files."""
    found = []
    for folder in sorted(folders):
        try:
            entries = list(os.scandir(root / folder))
        except OSError:
            continue
        for entry in entries:
            relative = (Path(folder) / entry.name).as_posix() if folder not in ("", ".") else entry.name
            if relative in known or not entry.is_file():
                continue
            try:
                recent = entry.stat().st_mtime >= started_at
            except OSError:
                continue
            source = backup_of(relative, lambda r: (root / r).is_file()) if recent else ""
            if source and (root / source).is_file():                 # a copy of a file that is still there
                found.append(relative)
    return found


# --------------------------------------------------------------------------- #
# The turn
# --------------------------------------------------------------------------- #

def _related(test: str, facts: FileFacts, sources: list[str]) -> bool:
    """The test file imports a source file the turn changed (or sits next to it: Go packages)."""
    folder = Path(test).parent
    for source in sources:
        path = Path(source)
        stem = path.parent.name if path.stem == "__init__" else path.stem
        if stem in facts.imports or (path.suffix == ".go" and path.parent == folder):
            return True
    return False


def turn_problems(root: Path, originals: dict[str, str | None], started_at: float = 0.0,
                  request: str = "") -> list[tuple[str, str]]:
    """
    (file, problem) of the turn. originals: relative path -> content before the turn (None = new file) of every
    file the turn changed; started_at: wall-clock start of the turn (shell-made backups newer than it), 0 = not checked;
    request: the person's words (an expected value they state is not a weakening).
    """
    root = Path(root)
    current: dict[str, str | None] = {}
    for relative in originals:
        path = root / relative
        current[relative] = _read(path) if path.is_file() else ""
    changed = {r: o for r, o in originals.items() if current[r] is not None and current[r] != o}
    problems: list[tuple[str, str]] = []
    # Backups (any file) and duplicates (test files) created by the turn
    new_tests: dict[str, FileFacts] = {}
    for relative, original in changed.items():
        if original is not None or not current[relative]:
            continue
        source = backup_of(relative, lambda r: (root / r).is_file() or originals.get(r) is not None)
        if source:
            problems.append((relative, f"backup copy of {source} left in the project: delete it"))
        elif is_test_file(relative) and (facts := file_facts(relative, current[relative] or "")) is not None:
            new_tests[relative] = facts
    pre_existing = {r: o for r, o in changed.items() if o is not None and is_test_file(r)}
    for relative, facts in list(new_tests.items()):
        others = {r: case_names(f) for r in pre_existing if (f := file_facts(r, current[r] or "")) is not None}
        others.update(_sibling_tests(root, Path(relative).parent.as_posix(), set(new_tests) | set(others)))
        source, common = duplicate_of(case_names(facts), others)
        if source:
            new_tests.pop(relative)
            problems.append((relative, f"new test file duplicating {source} ({common} of its {len(facts.cases)} test "
                                       "names): extend the existing file instead and delete the copy"))
    if started_at:
        folders = {Path(r).parent.as_posix() for r in changed}
        for relative in _shell_backups(root, folders, started_at, set(originals)):
            problems.append((relative, "backup copy left in the project: delete it"))
    # Weakened pre-existing tests
    sources = [r for r, o in changed.items() if not is_test_file(r) and Path(r).suffix in CODE_SUFFIXES]
    moved_in = {name: case for facts in new_tests.values() for name, case in facts.cases.items()}
    for relative, original in sorted(pre_existing.items()):
        before = file_facts(relative, original or "")
        after = file_facts(relative, current[relative] or "")
        if before is None or after is None or not before.cases:
            continue                                        # not parsed (a syntax error is the static checks' job)
        for problem in compare(before, after, _related(relative, after, sources), moved_in, request):
            problems.append((relative, problem))
    return problems


def details_text(problems: list[tuple[str, str]], informational: bool) -> str:
    """The finding's text for the model."""
    lines = ["Pre-existing tests were weakened in this turn:" if not informational else
             "Changes to the pre-existing tests in this turn:"]
    lines += [f"- {file}: {problem}" for file, problem in problems]
    if informational:
        lines.append("The request asks to change the tests, so this is not blocking: say in your answer which tests "
                     "you changed and why.")
    else:
        lines.append(f"Rule: {RULE} Put the tests back (and delete the backup / duplicate copies) unless they are "
                     "wrong; if one is, keep the change and say in your answer which test and why.")
    return "\n".join(lines)
