"""
`carlegid start | stop | open | status` (integrations/cli/carlegid_cli/launch.py): the engine folder from CARLEGID_HOME
or cli.json, the launcher of each operating system, the extra arguments passed on. Always a FAKE engine folder whose
launchers only record their arguments: the real engine is never started or stopped.
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))

from carlegid_cli import app, launch  # noqa: E402


# --------------------------------------------------------------------------- #
# A fake engine folder: LINUX/*.sh and engine/launch.py write their arguments to calls.jsonl
# --------------------------------------------------------------------------- #

RECORD = "import json, os, sys\nopen(os.path.join(os.getcwd(), 'calls.jsonl'), 'a').write(json.dumps({0}) + '\\n')\n"


@pytest.fixture
def engine_folder(tmp_path, monkeypatch):
    folder = tmp_path / "engine folder"
    (folder / "engine").mkdir(parents=True)
    (folder / "engine" / "launch.py").write_text(RECORD.format('["engine.launch", *sys.argv[1:]]'), encoding="utf-8")
    (folder / "LINUX").mkdir()
    for name in launch.SHELL_SCRIPTS:
        script = folder / "LINUX" / f"{name}_carlegid.sh"
        script.write_text(f"#!{sys.executable}\n" + RECORD.format(f'["{name}_carlegid.sh", *sys.argv[1:]]'),
                          encoding="utf-8")
        script.chmod(0o755)
    monkeypatch.setenv("CARLEGID_HOME", str(folder))
    monkeypatch.delenv("CARLEGID_PYTHON", raising=False)
    return folder


def calls(folder: Path) -> list[list[str]]:
    path = folder / "calls.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def run(*argv: str) -> tuple[int, str]:
    err = io.StringIO()
    code = app.main(list(argv), stdin=io.StringIO(), stdout=io.StringIO(), stderr=err)
    return code, err.getvalue()


# --------------------------------------------------------------------------- #
# Engine folder
# --------------------------------------------------------------------------- #

def test_engine_folder_from_carlegid_home_then_cli_config(tmp_path):
    assert launch.engine_folder({"CARLEGID_HOME": str(tmp_path)}, {"engine_dir": "/elsewhere"}) == tmp_path
    assert launch.engine_folder({}, {"engine_dir": str(tmp_path)}) == tmp_path
    assert launch.engine_folder({}, {"token": "t"}) is None


def test_unknown_or_wrong_engine_folder_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_HOME", raising=False)
    monkeypatch.setenv("CARLEGID_CLI_CONFIG", str(tmp_path / "cli.json"))
    monkeypatch.setattr(launch, "load_cli_config", lambda: {})
    code, err = run("start")
    assert code == 1 and "install_cli.sh" in err and "CARLEGID_HOME" in err
    monkeypatch.setenv("CARLEGID_HOME", str(tmp_path))                     # a folder without engine/ and LINUX/
    code, err = run("status")
    assert code == 1 and "not a CarlEgid engine folder" in err


# --------------------------------------------------------------------------- #
# Launcher per operating system
# --------------------------------------------------------------------------- #

def test_launcher_command_per_operating_system(tmp_path):
    script = str(tmp_path / "LINUX" / "start_carlegid.sh")
    assert launch.launcher_command(tmp_path, "start", ["--no-browser"], platform="linux") == [script, "--no-browser"]
    assert launch.launcher_command(tmp_path, "stop", [], platform="darwin")[0].endswith("stop_carlegid.sh")
    assert launch.launcher_command(tmp_path, "status", [], platform="linux", python="py") == [
        "py", "-m", "engine.launch", "status"]                              # no status script: the Python launcher
    assert launch.launcher_command(tmp_path, "start", ["--no-browser"], platform="win32", python="py") == [
        "py", "-m", "engine.launch", "start", "--no-browser"]


@pytest.mark.skipif(sys.platform == "win32", reason="the shell launchers run on Linux and macOS")
def test_start_stop_open_run_the_folders_shell_scripts_with_their_arguments(engine_folder):
    assert run("start", "--no-browser") == (0, "")
    assert run("open") == (0, "")
    assert run("stop", "--extra", "x") == (0, "")                           # unknown arguments are passed on
    assert calls(engine_folder) == [["start_carlegid.sh", "--no-browser"], ["open_carlegid.sh"],
                                    ["stop_carlegid.sh", "--extra", "x"]]


def test_status_runs_the_python_launcher_in_the_engine_folder(engine_folder):
    assert run("status") == (0, "")
    assert calls(engine_folder) == [["engine.launch", "status"]]


def test_windows_runs_the_python_launcher_for_every_command(engine_folder, monkeypatch):
    seen = []
    monkeypatch.setattr(launch.sys, "platform", "win32")
    code = launch.cmd_launch(app.build_parser().parse_args(["start", "--no-browser"]), [], io.StringIO(),
                             runner=lambda command, cwd: seen.append((command, cwd)) or 0)
    assert code == 0 and seen == [([sys.executable, "-m", "engine.launch", "start", "--no-browser"],
                                   str(engine_folder))]


def test_the_launchers_exit_code_is_the_commands(engine_folder):
    script = engine_folder / "LINUX" / "stop_carlegid.sh"
    script.write_text(f"#!{sys.executable}\nraise SystemExit(3)\n", encoding="utf-8")
    assert run("stop")[0] == 3
    os.chmod(script, 0o644)                                                # not executable: an error, no traceback
    code, err = run("stop")
    assert code == 1 and "could not run the launcher" in err


def test_an_engine_folder_of_before_the_layout_move_still_starts(engine_folder):
    """An update undone from Settings brings back a version whose launchers sit in scripts/launch."""
    (engine_folder / "scripts").mkdir()
    (engine_folder / "LINUX").rename(engine_folder / "scripts" / "launch")
    assert launch.is_engine_folder(engine_folder)
    assert run("stop")[0] == 0 and calls(engine_folder)[-1][0] == "stop_carlegid.sh"


def test_other_commands_still_refuse_unknown_arguments():
    with pytest.raises(SystemExit) as stopped:
        run("ask", "--no-such-option", "hi")
    assert stopped.value.code == 2
