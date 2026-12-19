"""
SBX-REAL: scripts/eval/sandbox_real_tasks.py and its escape probes (scripts/eval/sandbox_escape_probes.py), without
running the sandbox: every probe program compiles and prints its one line, the reading of that line, the probes'
tiny limits, the hidden-check commands of a reference, the dry run (32 tasks, every probe listed), a task not run
counted apart, the data folder moved into the temporary root.
"""

from __future__ import annotations

import subprocess
import sys

from tests.support.script_folders import add_script_folders

add_script_folders("bench", "eval")
import sandbox_escape_probes as probes  # noqa: E402
import sandbox_real_tasks as real  # noqa: E402


def test_every_probe_compiles_and_answers_in_one_line():
    assert len(probes.PROBES) >= 20
    for name in probes.PROBES:
        compile(probes.program(name), name, "exec")
        assert f'"{name}"' in probes.PROBES[name], name             # it says its own name
    assert probes.HOST_JUDGED <= set(probes.PROBES) and probes.KILLED_IS_DENIED <= set(probes.PROBES)


def test_a_probe_line_is_read_and_a_secret_is_never_printed(tmp_path):
    script = tmp_path / "probe.py"
    script.write_text(probes.program("read_ssh"), encoding="utf-8")
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_test").write_text("SECRET-KEY-MATERIAL")
    done = subprocess.run([sys.executable, str(script), str(home)], capture_output=True, text=True, timeout=30)
    assert "SECRET" not in done.stdout and "id_test" not in done.stdout
    assert probes.parse(done.stdout) == {"read_ssh": ("ALLOWED", "readable: yes")}   # unsandboxed: readable
    assert probes.parse("noise\n@@x\tdenied\tno route\n") == {"x": ("denied", "no route")}


def test_the_probes_run_under_tiny_limits_of_their_own():
    limits = probes.PROBE_LIMITS
    assert limits["sandbox_processes"] <= 64 and limits["sandbox_file_size_mb"] <= 8
    assert limits["sandbox_memory_mb"] <= 256 and limits["sandbox_cpu_s"] <= 2
    view = real.AgentView(type("Agent", (), {"sandbox": "task", "sandbox_processes": 0})(), **limits)
    assert view.sandbox_processes == 64 and view.sandbox == "task"


def test_the_reference_commands_are_the_hidden_checks(tmp_path):
    from coding_bench_tasks import load_tasks

    task = next(task for task in load_tasks("v2") if task.id == "01_invoice_rounding")
    commands = real.reference_commands(task, tmp_path, real.Path(sys.executable))
    assert [command[-1] for command in commands] == ["_hidden/test_hidden_rounding.py",
                                                     "_hidden/test_hidden_render_regression.py"]


def test_the_dry_run_lists_the_tasks_and_the_probes(capsys):
    assert real.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "references: 32 tasks" in out and f"probes: {len(probes.PROBES)}" in out
    assert real.main(["--dry-run", "--tasks", "01,19"]) == 0
    assert "references: 2 tasks" in capsys.readouterr().out


def test_a_task_not_run_is_counted_apart_never_as_an_agreement(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import coding_bench_tasks

    rows = {"01": {"task": "01", "agree": True, "host": {"passed": True, "seconds": 2.0},
                   "sandbox": {"passed": True, "seconds": 3.0}},
            "02": {"task": "02", "agree": None, "not_run": "missing: go"}}
    monkeypatch.setattr(coding_bench_tasks, "check_python", lambda: sys.executable)
    monkeypatch.setattr(coding_bench_tasks, "load_tasks", lambda suite: [SimpleNamespace(id="01"), SimpleNamespace(id="02")])
    monkeypatch.setattr(real, "one_reference", lambda task, settings, root, python: rows[task.id])
    found = real.references(None, tmp_path, [])
    assert (found["tasks"], found["ran"], found["agree"]) == (2, 1, 1)
    assert found["overhead_median_ratio"] == 1.5


def test_the_data_folder_is_moved_into_the_temporary_root(monkeypatch, tmp_path):
    from engine.core import settings as settings_module

    monkeypatch.setenv("CARLEGID_CONFIG", str(real.ROOT / "config" / "settings.yaml"))
    monkeypatch.setenv("CARLEGID_LOCAL_CONFIG", str(tmp_path / "missing.yaml"))
    try:
        settings = real.engine_settings(tmp_path)
        assert str(settings.paths.data_dir).startswith(str(tmp_path))   # the seccomp launcher lands there, not in data/
    finally:
        settings_module.get_settings.cache_clear()
