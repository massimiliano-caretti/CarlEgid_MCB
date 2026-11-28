"""
The benchmark notices when a task changed the ORIGINAL fixtures under bench/ (the agent escaped its working copy):
the task is marked invalid and the fixtures are put back (tracked files restored, new files removed).
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench")
bench = importlib.import_module("run_coding_bench")


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def test_changed_fixtures_are_detected_and_restored(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    fixtures = repo / "bench" / "suite_v2" / "02_task" / "repo"
    fixtures.mkdir(parents=True)
    (fixtures / "parsing.py").write_text("FORMATS = ('%m/%d/%Y',)\n", encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "fixtures")
    monkeypatch.setattr(bench, "PROJECT_DIR", repo)
    monkeypatch.setattr(bench, "BENCH_FIXTURES", repo / "bench")

    before = bench.fixture_state(repo / "bench")
    assert before == {}
    # What the agent did in the real run: edited the original and added test files next to it
    (fixtures / "parsing.py").write_text("FORMATS = ('%d/%m/%Y',)\n", encoding="utf-8")
    (fixtures / "test_bug_reproduction.py").write_text("def test(): pass\n", encoding="utf-8")
    after = bench.fixture_state(repo / "bench")
    touched = bench.fixture_changes(before, after)
    assert touched == ["bench/suite_v2/02_task/repo/parsing.py", "bench/suite_v2/02_task/repo/test_bug_reproduction.py"]

    assert bench.restore_fixtures(touched) == []
    assert (fixtures / "parsing.py").read_text(encoding="utf-8") == "FORMATS = ('%m/%d/%Y',)\n"
    assert not (fixtures / "test_bug_reproduction.py").exists()
    assert bench.fixture_state(repo / "bench") == {}


def test_without_git_nothing_is_flagged():
    assert bench.fixture_changes(None, {"x": "M "}) == [] and bench.fixture_changes({}, None) == []
