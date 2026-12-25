"""
What the model's own test commands prove about a named test. A run made in the shell ("pytest tests/test_slug.py") is
recorded with its counts, not with the outcome of each test (evidence.py), so a request that names a failing test was told
"it has not run since your last edit" after a green run of exactly that file (audit 2026-12-25).

  shell_status(runs)                 {test file or test id of the command: passed | failed} of the fresh shell runs;
                                     WHOLE_SUITE: passed for a green run that selects nothing
  covered_by_pass(status, named)     a green run of the whole suite, of the test's file or of its folder ran `named`

Only a run that says which tests it selected proves anything: one filtered by an expression (-k, -m, -t, -run...) or
started in another folder (cd) is left out. A red run of a file fails the file, never one test of it by name.
"""

from __future__ import annotations

import re
import shlex

from engine.coding.verification.request_reading import is_test_file

WHOLE_SUITE = "*"
FILTERS = re.compile(r"^(?:-k|-m|-t|-g|-run|--run|--lf|--ff|--sw|--last-failed|--stepwise|--deselect|--ignore|--grep|"
                     r"--filter|--testNamePattern|--testPathPattern|--shard|--onlyChanged|--changed)(?:=|$)")


def shell_status(runs) -> dict[str, str]:
    status: dict[str, str] = {}
    for run in runs or ():
        if run.kind != "test" or run.source != "shell" or run.passed or run.failing():
            continue
        selected = _selection(run.command)
        if selected is None:
            continue
        if run.ok and run.executed:
            status.update({item: "passed" for item in selected or [WHOLE_SUITE]})
        elif not run.ok and len(selected) == 1:
            status[selected[0]] = "failed"
    return status


def _selection(command: str) -> list[str] | None:
    """The test files, ids and folders the command names ([] = everything), None when it cannot be told."""
    try:
        words = shlex.split(command or "")
    except ValueError:
        return None
    words = [word for before, word in zip(["", *words], words)
             if not (word == "-m" and re.search(r"(?:^|/)(?:python|pypy)[\d.]*$", before))]       # "python -m pytest"
    if any(word in ("cd", "pushd") or FILTERS.match(word) for word in words):
        return None
    paths = [word.replace("\\", "/").removeprefix("./") for word in words if not word.startswith("-")]
    return [path.rstrip("/") for path in paths
            if "::" in path or is_test_file(path) or path.rstrip("/").rsplit("/", 1)[-1] in ("tests", "test", "__tests__")
            or ("/" in path and path.startswith(("tests/", "test/")))]


def covered_by_pass(status: dict[str, str], named: str) -> bool:
    if status.get(WHOLE_SUITE) == "passed":
        return True
    file = named.split("::", 1)[0].removeprefix("./")
    return any(state == "passed" and "::" not in item and "/" in file
               and (file == item or file.startswith(f"{item}/")) for item, state in status.items())


__all__ = ["WHOLE_SUITE", "covered_by_pass", "shell_status"]
