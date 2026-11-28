"""
`python -c CODE ARG...` whose code starts subprocess.run(sys.argv[N:]): the guard judges the program in ARG... itself.

Live case (2026-11-20): the static check runs ruff through STDIN_RUNNER (`python -c "...subprocess.run(sys.argv[2:],
stdin=source)..." FILE ruff check ...`); the deletion guard read `sys.argv[2:]` as a command computed while the script
runs and refused it, so ruff never checked the new server.py ("REFUSED by CarlEgid's deletion guard ... sys.argv[2:]").
"""

from __future__ import annotations

from engine.coding.verification.static_checks.common import STDIN_RUNNER
from engine.security.guards.destructive_rules import _argv_candidates, python_candidates, shell_candidates

RUNNER = "import subprocess, sys\nsubprocess.run(sys.argv[1:])"


def test_the_stdin_runner_of_the_static_checks_is_not_flagged():
    argv = ["/usr/bin/python3", "-c", STDIN_RUNNER, "/tmp/copy/server.py", "ruff", "check", "--stdin-filename",
            "face_tag/gui_web/server.py", "-"]
    assert _argv_candidates(argv) == []


def test_a_destructive_program_given_as_arguments_is_still_judged():
    found = _argv_candidates(["python3", "-c", RUNNER, "rm", "-rf", "/home/someone/project"])
    assert [c.kind for c in found] == ["delete"]
    assert found[0].targets == ["/home/someone/project"] and found[0].recursive


def test_the_slice_bounds_pick_the_program():
    code = "import subprocess, sys\nsubprocess.run(sys.argv[2:])"
    assert [c.kind for c in _argv_candidates(["python3", "-c", code, "rm", "ls", "-l"])] == []
    assert [c.kind for c in _argv_candidates(["python3", "-c", code, "ls", "rm", "/x"])] == ["delete"]


def test_unknown_arguments_stay_unknown():
    # a shell line whose arguments expand ($HOME): what runs is not known, asked as before
    assert [c.kind for c in shell_candidates(f"python3 -c '{RUNNER}' rm -rf $HOME")] == ["unknown"]
    # no -c arguments known (run_python code, notebooks): sys.argv stays computed
    assert [c.kind for c in python_candidates(RUNNER)] == ["unknown"]


def test_a_shell_string_slice_is_not_resolved():
    code = "import subprocess, sys\nsubprocess.run(sys.argv[1:], shell=True)"
    assert [c.kind for c in _argv_candidates(["python3", "-c", code, "ls"])] == ["unknown"]


def test_a_quoted_shell_line_with_literal_arguments_is_resolved():
    assert shell_candidates(f"python3 -c '{RUNNER}' ruff check -") == []
    assert [c.kind for c in shell_candidates(f"python3 -c '{RUNNER}' rm -rf /home/someone/x")] == ["delete"]
