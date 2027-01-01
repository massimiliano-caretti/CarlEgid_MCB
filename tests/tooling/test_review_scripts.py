"""
Review R13 (scripts/): regression tests of the defects fixed in the benchmark / evaluation scripts.

  - check_ui.sh: a big headless-Chrome dump made `echo | grep -q` die of SIGPIPE under `pipefail`
  - run_coding_bench.run_hidden_checks: the v1 hidden tests ran with a hard-coded interpreter of one machine
  - run_coding_bench.main: --gate-pass-rate met, yet exit code 1 because one task failed (release_gate.sh aborted)
  - read-only SQLite opens: a '#' / '?' in the folder name cut the URI (wrong file opened, created, mode=ro lost)
  - long_context_probe: a relative data_dir was resolved against the current folder, not the project (as the engine)
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench", "release", "training")
bench = importlib.import_module("run_coding_bench")
profiler = importlib.import_module("profile_runs")
trajectories = importlib.import_module("export_trajectories")


# --------------------------------------------------------------------------- #
# check_ui.sh
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(shutil.which("bash") is None or shutil.which("timeout") is None, reason="needs bash + coreutils")
def test_check_ui_accepts_a_big_dom_dump(tmp_path):
    """The marker comes first, then more than a pipe buffer of output: the interface DID load."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    chrome = fake_bin / "google-chrome"
    chrome.write_text("#!/usr/bin/env bash\necho '<div class=\"chat-column\" id=\"chat-column\"></div>'\n"
                      "head -c 2000000 /dev/zero | tr '\\0' 'x'\necho\n", encoding="utf-8")
    chrome.chmod(0o755)
    env = {**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
    done = subprocess.run(["bash", str(PROJECT_ROOT / "scripts" / "dev" / "check_ui.sh"), "http://127.0.0.1:1/"],
                          capture_output=True, text=True, env=env, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Interface OK" in done.stdout


# --------------------------------------------------------------------------- #
# run_coding_bench: v1 hidden checks interpreter
# --------------------------------------------------------------------------- #

def test_v1_hidden_checks_fall_back_to_this_interpreter(tmp_path, monkeypatch):
    """Without the chatbot_agent environment (any other machine) the v1 check still runs, with this python."""
    monkeypatch.setattr("coding_bench_tasks.AGENT_PYTHON", tmp_path / "no-such-env" / "bin" / "python")
    task_dir = bench.TASKS_DIR / "01_off_by_one"
    work = tmp_path / "01_off_by_one"
    shutil.copytree(task_dir / "repo", work)
    passed, output = bench.run_hidden_checks(task_dir, work)        # FileNotFoundError before the fix
    assert passed is False and output


# --------------------------------------------------------------------------- #
# run_coding_bench: --gate-pass-rate exit code
# --------------------------------------------------------------------------- #

def _gate_run(tmp_path, monkeypatch, rate: str) -> tuple[int, Path]:
    results = tmp_path / "results"
    results.mkdir()
    suite = tmp_path / "suite"
    for name in ("01_a", "02_b", "03_c"):
        (suite / name).mkdir(parents=True)
        (suite / name / "task.yaml").write_text(yaml.safe_dump({"id": name, "title": name, "category": "bugfix_single",
                                                                 "prompt": "x"}), encoding="utf-8")
    monkeypatch.setattr(bench, "RESULTS_DIR", results)
    monkeypatch.setattr("coding_bench_tasks.SUITE_V2_DIR", suite)
    monkeypatch.setattr(bench, "environment_facts", lambda **k: {"gpu_busy": False, "other_gpu_processes": []})
    monkeypatch.setattr(bench, "fixture_state", lambda *a, **k: None)
    monkeypatch.setattr(bench, "ollama_facts", lambda *a, **k: {})
    monkeypatch.setattr(bench, "_ollama_url", lambda: None)
    monkeypatch.setattr(bench, "learning_counts", lambda *a, **k: None)

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(bench.httpx, "Client", Client)

    def fake_task(client, base, task, work_dir, artifacts, options, python=None):
        return {"task": task.key, "suite": task.suite, "category": task.category, "passed": task.id != "03_c",
                "seconds": 1, "steps": 1}

    monkeypatch.setattr(bench, "run_suite_task", fake_task)
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--suite", "v2", "--engine", "http://engine",
                                      "--work-root", str(tmp_path / "work"), "--gate-pass-rate", rate])
    with pytest.raises(SystemExit) as exit_info:
        bench.main()
    return exit_info.value.code, results


def test_gate_pass_rate_met_exits_zero(tmp_path, monkeypatch, capsys):
    code, _ = _gate_run(tmp_path, monkeypatch, "0.5")            # 2/3 passed >= 50%
    out = capsys.readouterr().out
    assert "GATE: pass rate 67% meets 50%" in out
    assert code == 0                                             # was 1: release_gate.sh stopped on `set -e`


def test_gate_pass_rate_missed_exits_one(tmp_path, monkeypatch, capsys):
    code, _ = _gate_run(tmp_path, monkeypatch, "0.9")
    assert code == 1 and "below 90%" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# Read-only SQLite opens with special characters in the path
# --------------------------------------------------------------------------- #

def _odd_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "data #1"
    folder.mkdir()
    return folder


def test_profile_runs_reads_a_database_in_a_folder_with_hash(tmp_path):
    folder = _odd_folder(tmp_path)
    with sqlite3.connect(folder / "chat_history.sqlite3") as conn:
        conn.execute("CREATE TABLE task_state (run_id TEXT, part TEXT, data TEXT)")
        conn.execute("INSERT INTO task_state VALUES ('r1', 'routing', ?)", (json.dumps({"auto": True}),))
    parts = profiler.load_routing_parts(folder)                  # SystemExit (no such table) before the fix
    assert parts == [{"auto": True}]
    assert not (tmp_path / "data ").exists()                     # nothing created next to it


def test_export_trajectories_opens_a_database_in_a_folder_with_hash(tmp_path):
    folder = _odd_folder(tmp_path)
    with sqlite3.connect(folder / "chat_history.sqlite3") as conn:
        conn.execute("CREATE TABLE users (id TEXT, role TEXT)")
        conn.execute("INSERT INTO users VALUES ('u1', 'admin')")
    conn = trajectories.open_readonly(folder / "chat_history.sqlite3")
    try:
        assert trajectories.owner_accounts(conn) == {"u1"}
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("CREATE TABLE x (a)")                   # still read-only
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# long_context_probe: database path of the engine
# --------------------------------------------------------------------------- #

def test_long_context_probe_resolves_a_relative_data_dir_like_the_engine(tmp_path, monkeypatch):
    probe_module = importlib.import_module("long_context_probe")
    settings = tmp_path / "settings.yaml"
    settings.write_text(yaml.safe_dump({"paths": {"data_dir": "data"}}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)                                 # run from another folder
    probe = probe_module.Probe.__new__(probe_module.Probe)
    probe.args = SimpleNamespace(database=None, settings=str(settings))
    assert probe._database_path() == PROJECT_ROOT / "data" / "chat_history.sqlite3"
