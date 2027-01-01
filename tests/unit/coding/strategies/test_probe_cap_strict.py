"""The strict probe cap (agent.probe_cap_strict): only a file change reopens scripts, the refusal comes first as a note."""

from engine.coding.strategies.probe_scripts import ProbeCounter

PROBE = {"code": "print(1)\nprint(2)\nprint(3)\n"}


def test_a_test_run_with_no_change_does_not_reset():
    counter = ProbeCounter(cap=2, strict=True)
    counter.observe("run_python", PROBE, False)
    counter.observe("run_tests", {}, False)
    assert "closed" in counter.observe("run_python", PROBE, False)
    assert counter.observe("run_python", PROBE, False) == ""            # once per run
    assert counter.refusal("run_python", PROBE).startswith("NOT RUN")
    counter.observe("edit_file", {}, True)
    assert counter.run == 0 and not counter.refusal("run_python", PROBE)


def test_inline_scripts_count_in_run_shell_always_and_in_shell_session_when_strict():
    command = {"command": "cd /x && python3 -c 'print(1)'"}
    assert ProbeCounter(strict=True).is_probe("run_shell", command)
    assert ProbeCounter().is_probe("run_shell", command)                 # G32, test_probe_cap.py: not behind the flag
    assert ProbeCounter(strict=True).is_probe("shell_session", command)
    assert not ProbeCounter().is_probe("shell_session", command)
    assert not ProbeCounter(strict=True).is_probe("run_shell", {"command": "python -m pytest"})


def test_not_strict_is_as_before():
    counter = ProbeCounter(cap=2)
    counter.observe("run_python", PROBE, False)
    counter.observe("run_python", PROBE, False)
    assert counter.refusal("run_python", PROBE)
    counter.observe("run_tests", {}, False)
    assert counter.run == 0
