"""
engine/tools/code/shell_outcome.py on real bash, with the lines of the owner's history (#9760 pip | tail).
"""

from __future__ import annotations

import subprocess

import pytest

from engine.tools.code.shell_outcome import PIPEFAIL, guarded, reported, settled


def _exit(line: str) -> int:
    return settled(line, subprocess.run(["/bin/bash", "-c", line], capture_output=True).returncode)


def test_the_failure_of_pip_behind_tail_is_real():
    command = "(echo 'ERROR: Could not install packages'; exit 1) 2>&1 | tail -5"
    assert guarded("pip install x --quiet 2>&1 | tail -5").startswith(PIPEFAIL)
    assert _exit(guarded(command)) == 1


@pytest.mark.parametrize("command", [
    "pip list | grep -i outlier",                   # the last stage's own exit, as before
    "printf 'a\\n' | grep b | wc -l",               # nothing matched: a count, no failure
    "find /nonexistent -name x 2>/dev/null | wc -l",
    "yes | head -1",
    "printf 'a\\n' | grep b 2>&1 | wc -l",
    "ls -la | grep -q .",
    "echo a || echo b",
    "cat <<EOF | tail -1\nx\nEOF",
])
def test_lines_that_stay_as_they_were(command):
    line = guarded(command)
    assert subprocess.run(["/bin/bash", "-c", line], capture_output=True).returncode \
        == subprocess.run(["/bin/bash", "-c", command], capture_output=True).returncode


def test_a_producer_told_to_stop_is_no_failure():
    line = PIPEFAIL + "yes | sed -n 1q"
    assert subprocess.run(["/bin/bash", "-c", line], capture_output=True).returncode == 141
    assert _exit(line) == 0
    assert settled("yes | sed -n 1q", 141) == 141      # not ours: the code as it came


def test_powershell_is_left_alone(monkeypatch):
    from engine.tools.code import shell_outcome
    from engine.core.platform.os_support import Shell

    monkeypatch.setattr(shell_outcome, "resolve_shell", lambda: Shell("powershell", "pwsh"))
    assert guarded("pip install x | tail -5") == "pip install x | tail -5"


@pytest.mark.parametrize("command,output", [
    ("pip install x --quiet 2>&1 | tail -5", "ERROR: Could not install packages due to an OSError: [Errno 30]"),
    ("foo; echo done", "/bin/bash: riga 1: foo: comando non trovato\ndone"),
    ("pip install nothing", "ERROR: No matching distribution found for nothing"),
])
def test_a_failure_only_the_output_tells(command, output):
    assert "This call failed" in reported(command, output)


@pytest.mark.parametrize("command,output", [
    ("grep -rn 'Could not' log.txt", "ERROR: Could not install packages"),    # a reader prints, it did not fail
    ("cat install.log | tail -3", "ERROR: Could not install packages"),
    ("cd logs && cat install.log", "ERROR: Could not install packages"),
    ("foo || echo fallback", "/bin/bash: line 1: foo: command not found\nfallback"),
    ("python -m pip --version", "pip 26.0"),
])
def test_output_that_is_no_failure(command, output):
    assert reported(command, output) == ""


def _context(services, tmp_path):
    from engine.tools.framework.base import ToolContext

    async def emit(_):
        return None

    return ToolContext(services=services, conversation_id="c1", emit=emit, model_name="m", project_root=tmp_path)


def _run(services, tmp_path, command):
    import asyncio

    from engine.tools.code.execution import RunShellTool

    return asyncio.run(RunShellTool().run({"command": command}, _context(services, tmp_path)))


def test_run_shell_reports_the_pipeline_and_the_output(services, tmp_path):
    failed = _run(services, tmp_path, "(echo 'some output'; exit 3) | tail -5")
    assert not failed.ok and failed.output.startswith("Exit code: 3")
    masked = _run(services, tmp_path, "python3 -c \"print('ERROR: Could not install packages')\"; true")
    assert not masked.ok and "This call failed" in masked.output
    assert _run(services, tmp_path, "yes | head -2").ok


def test_a_path_with_spaces_is_quoted_before_the_permission_checks(services, tmp_path):
    """#9809: the write scope read "/home/x/PYTHON" as the target of an unquoted cp."""
    from engine.tools.code.execution import RunShellTool

    root = tmp_path / "PYTHON CODE" / "WEBCAM"
    root.mkdir(parents=True)
    tool = RunShellTool()
    expanded = tool.expand_arguments({"command": f"mkdir -p {root}/models && ls {root}"}, _context(services, root))
    assert f'"{root}/models"' in expanded["command"] and expanded[tool.QUOTED_KEY]
    plain = {"command": "ls"}
    assert tool.expand_arguments(plain, _context(services, root)) is plain


def test_pip_from_the_shell_on_a_read_only_folder_points_to_install_package():
    """Live 2026-11-06 (FACE_TAG): pip install from run_shell failed on [Errno 30] in ~/.local; the route is install_package."""
    from engine.tools.code.shell_outcome import install_route

    failed = "ERROR: Could not install packages due to an OSError: [Errno 30] File system in sola lettura: '/h/.local'"
    assert "install_package" in install_route("pip install deepface flask 2>&1 | tail -5", failed)
    assert install_route("cd x && python3 -m pip install numpy", "OSError: [Errno 30] Read-only file system")
    assert install_route("ls -la", failed) == ""
    assert install_route("pip install numpy", "Successfully installed numpy-2.0") == ""


def test_a_pip_timeout_does_not_become_a_network_block_diagnosis():
    from engine.tools.code.shell_outcome import install_route

    timeout = install_route("pip install torch 2>&1 | tail -30", "Timed out after 300 seconds: process terminated.")
    assert "time limit" in timeout and "does not establish that Internet is blocked" in timeout
    assert "install_package" in timeout
    network = install_route("python -m pip install torch", "Failed to resolve 'pypi.org'")
    assert "could not resolve" in network and "install_package" in network
    assert install_route("python long_job.py", "Timed out after 300 seconds") == ""
