"""
A build / test / lint failure hidden by a later command that succeeded (engine/coding/verification/unpassed_command.py):
it stays open until a run that covers it passes.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.coding.verification import failed_command, final_gate
from tests.unit.coding.verification.test_failed_command import EDIT, shell, turn

GO = shell("go build ./...", "./main.go:5:2: undefined: foo")


def ok(command, output="done", tool="run_shell"):
    return shell(command, output, 0, tool)


def left(tmp_path, *calls, **extra):
    return failed_command.last_failure(turn(tmp_path, [EDIT, *calls], **extra))


def test_a_later_success_of_something_else_does_not_hide_a_failure(tmp_path):
    failure = left(tmp_path, GO, ok("ls"), ok("git status"))
    assert failure and not failure.before
    assert "`go build ./...`" in failure.line and "undefined: foo" in failure.line
    assert "no later command shows that it passes now" in failure.line and "the last command" not in failure.line
    loop = turn(tmp_path, [EDIT, GO, ok("ls")])
    assert asyncio.run(final_gate.end_gate(loop)) and "go build ./..." in loop.notes[0]


COVERED = [
    ("go build ./...", "go build ./..."), ("go build ./...", "cd x && go build"), ("cd x && go build", "go build ./..."),
    ("go build ./a", "go build ./a ./b"), ("go build ./a/b", "go build ./a/..."), ("go build ./...", "go test ./..."),
    ("go test -run TestAdd ./a", "go test -v ./..."), ("npx tsc --noEmit", "npx tsc -p ."),
    ("npx tsc --noEmit", "npm run build"), ("npx eslint src", "npm run lint"), ("npm run lint", "npx eslint ."),
    ("npm run test:unit", "npm test"), ("npx jest src/a.test.js", "npm test"), ("python -m pytest tests/a.py", "pytest -q"),
    ("pytest tests/a.py::test_x", "pytest tests"), ("pytest tests/a.py -k x", "pytest tests/a.py --tb short"),
    ("gcc main.c -o app", "g++ main.c -o app -lm"), ("gcc main.c -o app", "make"), ("make", "make -j4"),
    ("./gradlew test", "gradle test"), ("cargo check", "cargo build"), ("go vet ./... && go build ./...", "go vet ./... && go build"),
]


@pytest.mark.parametrize("command, later", COVERED)
def test_a_run_that_covers_it_takes_it_away(tmp_path, command, later):
    assert left(tmp_path, shell(command, "a.c:1:2: error: broken"), ok(later), ok("ls")) is None


OPEN = [
    ("go build ./...", "go build ./a"), ("go build ./...", "go vet ./..."), ("go vet ./...", "go test ./..."),
    ("cd a && go build", "cd b && go build"), ("go build ./...", "go build ./... ; ls"),
    ("go build ./...", "go build ./... || true"), ("go test ./...", "go test -run TestAdd ./..."),
    ("npm run lint", "npm run typecheck"), ("npm run build", "npm run lint"), ("npm test", "npm run test:unit"),
    ("npm test", "npx jest src/a.test.js"), ("npx eslint .", "ruff check ."), ("npx tsc", "npx eslint ."),
    ("pytest", "pytest tests/a.py"), ("pytest tests/a.py", "pytest tests/ab.py"), ("make test", "make"),
    ("go vet ./... && go build ./...", "go vet ./..."), ("go build ./...", "sed -i s/foo/bar/ main.go"),
    ("go build ./...", "gofmt -w main.go"), ("go build ./...", "go build --help"),
]


@pytest.mark.parametrize("command, later", OPEN)
def test_a_narrower_or_different_run_leaves_it_open(tmp_path, command, later):
    assert left(tmp_path, shell(command, "a.c:1:2: error: broken"), ok(later))


def test_what_was_never_a_failure_of_a_runner_is_not_brought_back(tmp_path):
    trial = ("run_python", {"code": "x"}, "Exit code: 1\nTraceback (most recent call last)\nNameError: x")
    assert left(tmp_path, trial, ok("ls")) is None                                  # a snippet written again another way
    assert left(tmp_path, shell("python try.py", "NameError: x"), ok("ls")) is None
    assert left(tmp_path, shell("grep -rn old src", "(no output)"), ok("ls")) is None
    assert left(tmp_path, shell("npx tsc", "command not found", 127), ok("ls")) is None
    assert left(tmp_path, GO, EDIT, ok("ls")) is None                                # an edit came after: as before
    assert left(tmp_path) is None


def test_an_unknown_command_line_is_not_guessed(tmp_path):
    loop = turn(tmp_path, [EDIT, GO, ok("ls")])
    loop._services.conversations = None
    assert failed_command.last_failure(loop) is None


def test_two_runs_together_cover_a_line_of_two_runners(tmp_path):
    both = shell("go vet ./... && go build ./...", "./a.go:3:2: unreachable code")
    assert left(tmp_path, both, ok("go build ./..."), ok("go vet ./...")) is None


def test_a_hidden_failure_older_than_the_edits_blocks_once_only(tmp_path):
    loop = turn(tmp_path, [GO, EDIT, GO, ok("ls")])
    assert asyncio.run(final_gate.end_gate(loop)) and "it failed before your edits too" in loop.notes[0]
    assert not asyncio.run(final_gate.end_gate(loop)) and loop.final_gate_open == []


def test_a_new_failure_comes_before_an_old_one(tmp_path):
    old = shell("npx eslint .", "/x/other.js\n  3:5  error  'x' is not defined  no-undef")
    failure = left(tmp_path, GO, old, modified_files=["/x/mine.go"])
    assert failure and not failure.before and "go build" in failure.line


def test_the_last_command_is_reported_as_before(tmp_path):
    assert "the last command after your last edit" in left(tmp_path, ok("ls"), GO).line


def test_the_chat_is_read_only_after_a_failure(tmp_path):
    loop = turn(tmp_path, [EDIT, ok("ls"), ok("go build ./...")])
    loop._services.conversations = SimpleNamespace(list_messages=lambda _chat: pytest.fail("read"))
    assert failed_command.last_failure(loop) is None


RED = shell("python -m pytest -q", "FAILED tests/test_a.py::test_x - assert 1 == 2\n1 failed, 3 passed")
GREEN = ("run_tests", {}, "4 passed")


def evidence(*new_failures):
    summary = {"new_failures": list(new_failures), "tests_status": "failed" if new_failures else "passed"}
    return SimpleNamespace(evidence=SimpleNamespace(summary=lambda: summary))


@pytest.mark.parametrize("between", [[], [ok("sed -i s/1/2/ a.py")], [ok("ls")]])
def test_run_tests_green_after_it_takes_a_red_test_command_away(tmp_path, between):
    assert left(tmp_path, RED, *between) is not None
    assert left(tmp_path, RED, *between, GREEN) is None                              # review 2026-12-28: a false block
    assert left(tmp_path, RED, *between, GREEN, verification=evidence()) is None


def test_run_tests_takes_nothing_else_away(tmp_path):
    assert left(tmp_path, GREEN, RED, ok("ls"))                                      # it passed before the failure
    assert left(tmp_path, RED, ok("ls"), GREEN, verification=evidence("tests/test_a.py::test_x"))    # a part of the tests
    assert left(tmp_path, GO, ok("ls"), GREEN)                                       # a build
    assert left(tmp_path, shell("npx eslint . && npm test", "/x/a.js\n  3:5  error  x"), ok("ls"), GREEN)
    loop = turn(tmp_path, [EDIT, RED, ok("ls"), GREEN])
    loop.tool_log[-1] = ("run_tests", False)                                         # red again
    assert failed_command.last_failure(loop)
