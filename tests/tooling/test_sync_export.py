"""
scripts/dev/sync_export.py: what the export carries (the app, its public contracts, the launchers of every OS, the
LoRA script the ML agent runs) and what it never carries (dev tools, the evaluation harness); a file the allowlist
now denies leaves the export; --check-private finds the owner's names, places and internal evaluation wording.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT / "scripts" / "dev" / "sync_export.py"


def _sync():
    spec = importlib.util.spec_from_file_location("script_sync_export", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("path", [
    "engine/main.py", "scripts/training/train_lora.py", "docs/openapi.json", "docs/stream_events.schema.json",
    "scripts/launch/windows/carlegid.ps1", "scripts/launch/macos/CarlEgid.command", "scripts/install/install_engine.ps1",
    "engine/assistant/personality/evaluation/__init__.py", "engine/assistant/personality/evaluation/probes.py",
    "engine/assistant/personality/evaluation/questionnaire.py", "requirements/engine.txt",
    "engine/assistant/personality/evaluation/autobiographical.py", "engine/assistant/personality/evaluation/results.py",
    "scripts/launch/start_carlegid.sh", "scripts/launch/windows/start_carlegid.cmd", "scripts/install/install_cli.sh",
    "scripts/install/ollama_tuning.sh", "scripts/install/windows/install_shortcuts.ps1"])
def test_exported(path):
    assert _sync().exported(path)


@pytest.mark.parametrize("path", [
    "requirements/dev.txt", "requirements/dev.lock.txt", "scripts/dev/js_typedefs.py", "tests/test_structure.py",
    "scripts/eval/personality_harness/dialogue_run.py", "scripts/eval/personality_harness/gate.py",
    "docs/DEVELOPMENT_RULES.md", "config/settings.local.yaml", "scripts/bench/run_coding_bench.py",
    "scripts/release/release_gate.py", "scripts/i18n/extract_i18n.py", "scripts/training/export_trajectories.py"])
def test_not_exported(path):
    assert not _sync().exported(path)


def test_every_exported_file_the_engine_reads_exists_in_dev():
    """The files the shipped code opens by path are in the allowlist (the export would miss them otherwise)."""
    sync = _sync()
    for path in ("scripts/training/train_lora.py", "docs/openapi.json", "docs/stream_events.schema.json"):
        assert (PROJECT / path).is_file() and sync.exported(path)


def test_denied_files_leave_the_export_and_private_words_are_found(tmp_path, monkeypatch):
    sync = _sync()
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for path, text in {"requirements/dev.txt": "ruff\n", "README.md": "Alex's project\n",
                       "engine/maintenance/evaluation/launch_plan.py": "x = 1\n",
                       "engine/a.py": '"""Seen in the Wave 0 pilot."""\n',
                       "engine/domains/engineering/architecture/loads.py": '"Emilia-Romagna, Marche"\n',
                       "docs/openapi.json": '{"description": "Liveness (AR-35): cached."}\n'}.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    monkeypatch.setattr(sync, "EXP", tmp_path)
    monkeypatch.setattr(sync, "git", lambda *args, cwd=sync.DEV: "" if cwd == sync.DEV else subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout)
    assert sorted(sync.changes("HEAD")) == [
        ("D", "engine/maintenance/evaluation/launch_plan.py"), ("D", "requirements/dev.txt")]
    assert sync.private_hits(["engine/a.py", "engine/domains/engineering/architecture/loads.py", "docs/openapi.json"]) == [
        'engine/a.py:1: """Seen in the Wave 0 pilot."""',
        'docs/openapi.json:1: {"description": "Liveness (AR-35): cached."}']   # README is the export's own file


def test_a_file_moved_out_of_an_allowed_path_leaves_the_export(tmp_path, monkeypatch):
    sync = _sync()
    old = "scripts/" + "stop_carlegid.sh"                     # a launcher's path before the layout move (built, not named)
    new = "scripts/launch/stop_carlegid.sh"
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / old).parent.mkdir(parents=True)
    (tmp_path / old).write_text("#!/bin/sh\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    monkeypatch.setattr(sync, "EXP", tmp_path)

    def git(*args, cwd=sync.DEV):
        if cwd != sync.DEV:
            return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout
        return f"D\t{old}\nA\t{new}\n" if args[0] == "diff" else new + "\n"

    monkeypatch.setattr(sync, "git", git)
    assert not sync.exported(old) and sorted(sync.changes("HEAD")) == [("A", new), ("D", old)]
