"""
Review round 10, slice scripts/: regression tests of the defects fixed in the shell and Python scripts (the CLI
launcher's quoting, planning codes above 99, the home folder masked inside longer names).
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[2]
SCRIPTS = PROJECT / "scripts"


def load_script(path: Path, monkeypatch=None):
    name = f"script_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    if monkeypatch is not None:
        monkeypatch.setitem(sys.modules, name, module)          # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash not available")
def test_cli_launcher_survives_dollar_and_quotes_in_the_project_path(tmp_path):
    project = tmp_path / 'proj $HOME "q" `x`'
    (project / "scripts" / "install").mkdir(parents=True)
    shutil.copy2(SCRIPTS / "install" / "install_cli.sh", project / "scripts" / "install" / "install_cli.sh")
    package = project / "integrations" / "cli" / "carlegid_cli"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "__main__.py").write_text("import sys\nprint('ARGS', sys.argv[1:])\n", encoding="utf-8")
    for name in ("client.py", "sse.py", "local_tls.py", "local_proof.py"):     # the engine folder is recorded with them
        shutil.copy2(PROJECT / "integrations" / "cli" / "carlegid_cli" / name, package / name)
    home = tmp_path / "home"
    home.mkdir()
    config = tmp_path / "cli.json"
    config.write_text(json.dumps({"token": "kept"}), encoding="utf-8")
    env = {**os.environ, "HOME": str(home), "CARLEGID_PYTHON": sys.executable, "CARLEGID_CLI_CONFIG": str(config)}
    subprocess.run(["bash", str(project / "scripts" / "install" / "install_cli.sh")], env=env, check=True, capture_output=True,
                   timeout=60)
    launcher = home / ".local" / "bin" / "carlegid"
    done = subprocess.run([str(launcher), "ask", "two words"], env={**env, "PYTHONPATH": ""}, capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "ARGS ['ask', 'two words']" in done.stdout
    assert json.loads(config.read_text(encoding="utf-8")) == {"token": "kept", "engine_dir": str(project)}
    subprocess.run(["bash", str(project / "scripts" / "install" / "install_cli.sh"), "--remove"], env=env, check=True,
                   capture_output=True, timeout=60)
    assert not launcher.exists()


def test_planning_codes_above_99_are_stripped():
    strip = load_script(SCRIPTS / "dev" / "strip_planning_codes.py")
    assert strip.strip_codes("the delegation brief (I183)") == "the delegation brief"
    assert strip.strip_codes("(I139, framework first)") == "(framework first)"
    assert strip.strip_codes("helper (D40b)") == "helper"                   # a lettered sub-decision is a code too
    assert strip.strip_codes("(D125, done)") == "(done)"
    assert strip.strip_codes("(see I12; then I7)") == "(see I12; then I7)"
    assert strip.strip_codes("one (T9)") == "one"
    # Since the rewrite touches only prose: codes above 99 leave comments and docstrings, never code or literals.
    source = 'x = "brief (I183)"  # the delegation brief (I183)\n\ndef f():\n    """Helper (I207, shared)."""\n'
    assert strip.strip_python(source) == 'x = "brief (I183)"  # the delegation brief\n\ndef f():\n    """Helper (shared)."""\n'


def test_trajectory_scrubber_masks_only_the_whole_home_folder(monkeypatch):
    trajectories = load_script(SCRIPTS / "training" / "export_trajectories.py", monkeypatch)
    scrubber = trajectories.Scrubber(home="/home/max")
    assert scrubber.text("/home/max/project/a.py and /home/maxwell/b.py") == "~/project/a.py and /home/maxwell/b.py"
    assert scrubber.text("cd /home/max") == "cd ~"
    assert trajectories.Scrubber(keep_paths=True, home="/home/max").text("/home/max/x") == "/home/max/x"
