"""Debug protocol stages (review 2026-10-29): look-only commands, CLEANUP runs/edits, write_file added lines."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.modes.debug_mode import CLEANUP, REPRODUCE, VERIFY, DebugProtocol, edit_added_lines


def _fixed() -> DebugProtocol:
    protocol = DebugProtocol()
    protocol.activate("it crashes")
    protocol.record_failure("AssertionError", "run_tests: tests/test_x.py", "run_tests")
    protocol.record_hypotheses(["the cache is stale here", "the key is lower-cased"])
    protocol.observe_edit("pkg/x.py", ["return value + 1"], scratch=False)
    return protocol


def test_a_grep_without_matches_is_no_reproduction():
    protocol = DebugProtocol()
    protocol.activate("it crashes")
    assert protocol.observe_run("run_shell", "run_shell: grep -rn missing .", False, "Exit code: 1") == []
    assert protocol.stage == REPRODUCE and not protocol.failure


def test_a_git_diff_does_not_verify_the_fix():
    protocol = _fixed()
    protocol.reproduction_tool = "run_shell"
    protocol.observe_run("run_shell", "run_shell: git diff", True, "")
    assert not protocol.verified and protocol.stage == VERIFY


def test_a_failing_run_in_cleanup_undoes_the_verification():
    protocol = _fixed()
    protocol.observe_run("run_tests", "run_tests: tests/test_x.py", True, "1 passed")
    assert protocol.verified and protocol.stage == CLEANUP
    notes = protocol.observe_run("run_tests", "run_tests: tests/test_x.py", False, "FAILED tests/test_x.py")
    assert notes and not protocol.verified and protocol.stage == VERIFY


def test_a_cleanup_edit_that_adds_code_must_be_verified_again():
    protocol = _fixed()
    protocol.observe_run("run_tests", "run_tests: tests/test_x.py", True, "1 passed")
    protocol.observe_edit("pkg/x.py", [], scratch=False)                     # a removal
    assert protocol.verified
    protocol.observe_edit("pkg/x.py", ["return value + 2"], scratch=False)   # a second fix
    assert not protocol.verified


def test_an_overwrite_counts_only_the_lines_it_added():
    result = SimpleNamespace(edit_texts=("x.py", "print('ready')\n", "print('ready')\nprint(x)\n"))
    assert edit_added_lines("write_file", {"content": "print('ready')\nprint(x)\n"}, result) == ["print(x)"]
