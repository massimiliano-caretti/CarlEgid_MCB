"""
The last command after the last edit failed (engine/coding/verification/failed_command.py): the exit code of a known
build / test / lint runner is trusted, a program whose non-zero exit is an answer is not, and a failure older than the
turn's edits never blocks for ever.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.coding.verification import failed_command, final_gate
from engine.coding.verification.failed_command import CERTAIN, UNKNOWN, UNSURE, exit_code_trust, failed
from tests.unit.coding.verification.test_final_gate import make_loop


class Chat:
    """The stored calls of a chat: (tool, arguments, output) in order."""

    def __init__(self, calls):
        self.messages = []
        for number, (tool, arguments, output) in enumerate(calls):
            self.messages += [
                {"role": "assistant", "content": "", "tool_calls": [{"id": f"c{number}", "name": tool,
                                                                      "arguments": arguments}]},
                {"role": "tool", "tool_call_id": f"c{number}", "tool_name": tool, "content": output}]

    def list_messages(self, _conversation_id):
        return self.messages


def turn(tmp_path, calls, request="Add a cache", **extra):
    """A loop after `calls`; an edit is ("edit_file", {}, "ok")."""
    loop = make_loop(tmp_path, request, log=[(tool, True) for tool, _args, _out in calls],
                     outputs=[out for _tool, _args, out in calls],
                     edits=[i for i, call in enumerate(calls) if call[0] == "edit_file"])
    loop._services.conversations = Chat(calls)
    for name, value in extra.items():
        setattr(loop, name, value)
    return loop


def shell(command, output, code=1, tool="run_shell"):
    return tool, {"command": command}, f"Exit code: {code}   (folder: x)\n{output}"


EDIT = ("edit_file", {}, "ok")

FAILURES = [
    ("go build ./...", "# acme\n./main.go:5:2: undefined: foo", 1),
    ("go test ./...", "--- FAIL: TestAdd (0.00s)\n    a_test.go:5: got 3 want 4\nFAIL\nFAIL\tacme\t0.01s", 1),
    ("go vet ./...", "./a.go:3:2: unreachable code", 1),
    ("npx tsc --noEmit", "src/a.ts(3,5): error TS2322: Type 'x' is not assignable", 2),
    ("tsc -p .", "src/a.ts:3:5 - error TS2322: Type", 2),
    ("node --test", "TAP version 13\nnot ok 1 - adds\n# tests 1\n# fail 1", 1),
    ("gcc -o app main.c", "main.c:3:5: error: expected ';' before 'return'", 1),
    ("g++ main.cpp -o app", "/usr/bin/ld: main.o: undefined reference to `f()'\ncollect2: error: ld returned 1", 1),
    ("javac Main.java", "Main.java:3: error: cannot find symbol", 1),
    ("mvn -q test", "[ERROR] Failures: \n[ERROR]   AppTest.adds:12 expected:<3> but was:<4>", 1),
    ("./gradlew test", "> Task :test FAILED\nBUILD FAILED in 3s", 1),
    ("npx jest", "FAIL src/a.test.js\n  ● adds\nTests: 1 failed, 1 total", 1),
    ("npx vitest run", " FAIL  a.test.ts > adds\n Tests  1 failed (1)", 1),
    ("npx eslint .", "/x/a.js\n  3:5  error  'x' is not defined  no-undef", 1),
    ("make", "make: *** [Makefile:3: all] Error 1", 2),
    ("cargo test", "test adds ... FAILED\ntest result: FAILED. 0 passed; 1 failed", 101),
    ("cargo run", "thread 'main' panicked at src/main.rs:3:5:\nindex out of bounds", 101),
    ("npm test", "> x@1.0.0 test\n1 failing", 1),
    ("npm run lint", "/x/a.js\n  1:1  warning-free output nobody knows", 1),
    ("yarn typecheck", "src/a.ts(3,5): error TS2322", 2),
]


@pytest.mark.parametrize("command, output, code", FAILURES)
def test_a_failed_build_or_test_command_blocks_the_end(tmp_path, command, output, code):
    loop = turn(tmp_path, [EDIT, shell(command, output, code)])
    lines = final_gate.command_failure(loop)
    assert len(lines) == 1 and f"exit code {code}" in lines[0] and command in lines[0]
    assert asyncio.run(final_gate.end_gate(loop))


@pytest.mark.parametrize("command", [
    "cd web && npm run build", "CI=1 GOFLAGS=-mod=mod go build ./...", "env CGO_ENABLED=0 timeout 60 go test ./...",
    "set -e; cd api; go vet ./... && go test ./...", "npm --prefix web run build", "pnpm -C web lint", "npm run test:unit",
    "go -C api build ./...", "cargo +nightly check", "go test ./... 2>&1 | tail -20", "make -C src all",
    "mkdir -p out && gcc -o out/app a.c 2>/dev/null", "rm -rf dist\nnpx tsc -p .", "pytest || true; go build ./...",
    "node --experimental-vm-modules --test tests/", "(cd api && go build ./...)", "npx --yes tsc --noEmit",
    "cat > a.go <<'E'\npackage a\nE\ngo build ./...", "uv run ruff check .", "python -m mypy src", "ctest --test-dir b",
])
def test_the_runner_behind_wrappers_decides(command):
    assert exit_code_trust(command) == CERTAIN


@pytest.mark.parametrize("command", [
    "grep -rn foo src", "diff a.txt b.txt", "test -f dist/app.js", "[ -d build ]", "cmp a b", "git diff --exit-code",
    "./app --selftest", "python tool.py --check", "node cli.js", "curl -f localhost:8000", "! go build ./...",
    "go build ./... || echo broken", "make; ls missing", "grep -rn 'go build' .", "echo make", "which tsc",
    "gcc --version", "npx jest --listTests", "npm start", "npm run dev", "npm install", "go version", "cargo --help",
    "systemctl status make", "cat Makefile", "pkill -f vitest", "", "   ", "if make; then echo ok; fi",
])
def test_an_answer_or_an_unknown_program_is_never_certain(command):
    assert exit_code_trust(command) == UNKNOWN
    assert not failed(command, "Exit code: 1\nnothing special", 1)


def test_a_pipe_hides_the_exit_code_unless_pipefail_covers_it():
    assert exit_code_trust("make | tail -5") == CERTAIN                                   # run_shell adds pipefail
    assert exit_code_trust("make | tail -5", "shell_session") == UNKNOWN                   # the open shell does not
    assert exit_code_trust("set -o pipefail; make | tail -5", "shell_session") == CERTAIN
    assert exit_code_trust("go test ./... | grep FAIL") == UNSURE                          # grep's 1 = no FAIL found
    assert not failed("go test ./... | grep FAIL", "Exit code: 1\n(no output)", 1)
    assert exit_code_trust("make | head -5") == UNKNOWN


def test_a_runner_with_another_program_needs_an_error_line_of_the_runner():
    build = "gcc -Wall a.c -o a && ./a"
    assert exit_code_trust(build) == UNSURE
    assert failed(build, "Exit code: 1\na.c:3:5: error: expected ';'", 1)
    assert not failed(build, "Exit code: 3\na.c:3:5: warning: unused variable 'x'\nusage: a FILE", 3)
    assert not failed("go run . --help-me", "Exit code: 1\nusage: app FILE\nexit status 1", 1)
    assert failed("go run .", "Exit code: 1\n# acme\n./main.go:5:2: undefined: foo", 1)
    assert not failed("cargo run -- missing.txt", "Exit code: 1\nno such record", 1)
    assert not failed("make run", "Exit code: 2\nusage: app FILE", 2)


@pytest.mark.parametrize("command, output, code", [
    ("npm run lint", 'npm error Missing script: "lint"', 1),
    ("make lint", "make: *** No rule to make target 'lint'.  Stop.", 2),
    ("cargo clippy", "no such command: `clippy`", 101),
    ("tsc --noEmit", "bash: line 1: tsc: command not found", 127),
    ("cd nowhere && go build ./...", "bash: line 1: cd: nowhere: No such file or directory", 1),
    ("npx jest", "No tests found, exiting with code 1", 1),
    ("pytest tests/test_new.py", "collected 0 items\n\n===== no tests ran in 0.01s =====", 5),
    ("mvn test", "Could not resolve host: repo.maven.apache.org", 1),
    ("go test ./...", "signal: killed", 137), ("make", "Timed out after 120 s", -1), ("make", "stopped", 124),
])
def test_a_missing_tool_or_a_stopped_command_is_not_a_failure_of_the_code(command, output, code):
    assert not failed(command, f"Exit code: {code}\n{output}", code)


@pytest.mark.parametrize("command, output, code", [
    ("go test ./...", "?   acme/cmd [no test files]\n--- FAIL: TestAdd (0.00s)\nFAIL\tacme\t0.01s", 1),
    ("cargo test", "running 0 tests\nrunning 1 test\ntest adds ... FAILED", 101),
    ("python -m pytest", "collected 0 items / 1 error\n\nE   ModuleNotFoundError: No module named 'app'\n"
                         "===== 1 error in 0.10s =====", 2),
    ("node --test", "not ok 1 - says unknown command\n# expected 'unknown command'", 1),
])
def test_a_real_failure_next_to_such_words_still_counts(command, output, code):
    assert failed(command, f"Exit code: {code}\n{output}", code)


def test_a_missing_object_file_is_a_failure_of_the_build():
    assert failed("make", "Exit code: 2\nmake: *** No rule to make target 'b.o', needed by 'app'.  Stop.", 2)


def test_only_the_last_command_after_the_last_edit_counts(tmp_path):
    red, green = shell("go build ./...", "./a.go:1:1: undefined: x"), shell("go build ./...", "", 0)
    assert final_gate.command_failure(turn(tmp_path, [EDIT, red, green])) == []
    assert final_gate.command_failure(turn(tmp_path, [red, EDIT])) == []
    assert final_gate.command_failure(turn(tmp_path, [EDIT, green, red]))
    assert final_gate.command_failure(turn(tmp_path, [EDIT, red, ("read_file", {}, "text")]))


def test_a_failure_older_than_the_edits_blocks_once_and_is_then_stated(tmp_path):
    before = shell("npx  eslint src", "/x/old.js\n  3:5  error  'x' is not defined  no-undef\n1 problem")
    after = shell("npx eslint src", "/x/old.js\n  9:5  error  'x' is not defined  no-undef\n1 problem")
    loop = turn(tmp_path, [before, EDIT, after])
    assert asyncio.run(final_gate.end_gate(loop)) and "it failed before your edits too" in loop.notes[0]
    assert not asyncio.run(final_gate.end_gate(loop)) and len(loop.notes) == 1
    assert loop.final_gate_open == [] and final_gate.report_lines(loop)[0].startswith("For information")


def test_a_new_error_of_a_command_that_failed_before_blocks_as_any_other(tmp_path):
    before = shell("npx tsc", "src/old.ts(3,5): error TS2322: Type 'x'", 2)
    after = shell("npx tsc", "src/old.ts(3,5): error TS2322: Type 'x'\nsrc/new.ts(1,1): error TS2304: Cannot find 'y'", 2)
    failure = failed_command.last_failure(turn(tmp_path, [before, EDIT, after]))
    assert failure and not failure.before
    other = failed_command.last_failure(turn(tmp_path, [shell("npx tsc -p a", "x", 2), EDIT, before]))
    assert other and not other.before


def test_failures_of_the_baseline_only(tmp_path):
    red = shell("go test ./...", "--- FAIL: TestOld (0.00s)\nFAIL")
    for status, before in (("only_pre_existing_failures", True), ("failed", False)):
        evidence = SimpleNamespace(summary=lambda status=status: {"tests_status": status})
        loop = turn(tmp_path, [EDIT, red], verification=SimpleNamespace(evidence=evidence))
        assert failed_command.last_failure(loop).before is before


def test_a_style_checker_that_names_no_changed_file(tmp_path):
    old = shell("npx eslint .", "/x/other.js\n  3:5  error  'x' is not defined  no-undef")
    assert failed_command.last_failure(turn(tmp_path, [EDIT, old], modified_files=["/x/mine.js"])).before
    assert not failed_command.last_failure(turn(tmp_path, [EDIT, old], modified_files=["/x/other.js"])).before
    types = shell("npx tsc", "src/caller.ts(3,5): error TS2554: Expected 2 arguments", 2)      # my change broke a caller
    assert not failed_command.last_failure(turn(tmp_path, [EDIT, types], modified_files=["/x/mine.ts"])).before


def test_the_command_comes_from_the_right_call(tmp_path):
    calls = [shell("grep -rn old src", "(no output)"), EDIT, shell("ls", "", 0), shell("grep -rn old src", "(no output)")]
    assert final_gate.command_failure(turn(tmp_path, calls)) == []
    loop = turn(tmp_path, [EDIT, shell("make", "boom", 2)])
    loop._services.conversations.messages[-1]["content"] = "Exit code: 0\nanother call"      # not the same call
    assert final_gate.command_failure(loop) == []
    loop._services.conversations = None                                                      # the chat cannot be read
    assert final_gate.command_failure(loop) == []


def test_the_command_is_read_from_the_real_store_and_the_turn_snapshot(tmp_path):
    from engine.storage.conversation_store import ConversationStore, turn_snapshot
    from engine.storage.database import Database
    store = ConversationStore(Database(tmp_path / "chat.db"))
    chat = store.create_conversation()["id"]
    tool, arguments, output = shell("go build ./...", "./a.go:3: broken in a way no pattern knows")
    store.add_message(chat, "user", "Add a cache")
    store.add_message(chat, "assistant", "", tool_calls=[{"id": "c1", "name": tool, "arguments": arguments}])
    store.add_message(chat, "tool", output, tool_call_id="c1", tool_name=tool, tool_ok=False)
    loop = turn(tmp_path, [EDIT, (tool, arguments, output)])
    loop._services.conversations, loop._ctx.conversation_id = store, chat
    assert "go build ./..." in final_gate.command_failure(loop)[0]
    _snapshot, token = turn_snapshot.begin(store, chat)
    try:
        assert "go build ./..." in final_gate.command_failure(loop)[0]
    finally:
        turn_snapshot.end(token)


@pytest.mark.parametrize("text", ["a:1" * 17000, "make: " * 9000, "x" * 50000, "1:2 " * 12500, "\n" * 50000,
                                  "thread '" * 7000, "a.go:1:" * 7000, "No rule to make target " * 2200])
def test_long_outputs_are_read_in_linear_time(text):
    started = time.perf_counter()
    failed("make && ./x", "Exit code: 1\n" + text, 1)
    failed_command._error_line(text)
    assert time.perf_counter() - started < 1.0
