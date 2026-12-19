"""
LRN-R, the second-encounter benchmark for repository learning (eval/lab/task_pairs, engine/agents/lab/task_cases.py,
scripts/eval/lab_tasks.py), offline:

  - 15 pairs load as LAB-1b task cases (30 tasks): step 1 and 2 of each pair, one set per pair, registered in the
    pre-registered split, each with a reference and a lesson;
  - the second task meets the project as the first left it: its repository is the first's with the first's reference
    applied, and its hidden tests include the first's as regression;
  - grading: the hidden tests and the conventions; an untouched repository fails, the reference passes, a planted
    convention break fails a solution whose tests pass;
  - the two tasks of a pair run in the same folder path for a seed and the project's own memory (.carlegid/) crosses
    from the first to the second (the arm's engine meets the same project twice).
"""

from __future__ import annotations

import importlib
import shutil
from pathlib import Path

import pytest
import yaml

from engine.agents.lab import case_sets, task_cases
from engine.core.settings.config_files import PROJECT_ROOT
from tests.support.script_folders import add_script_folders

PAIRS = [c for c in task_cases.load() if c["suite"] == task_cases.PAIRS]
FOLDER = PROJECT_ROOT / task_cases.SUITES[task_cases.PAIRS]
HAS_GIT = shutil.which("git") is not None


def lab_tasks():
    add_script_folders("eval")
    return importlib.import_module("lab_tasks")


def _files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts}


def test_fifteen_pairs_load_as_task_cases_with_one_set_each():
    by_pair: dict[str, list[dict]] = {}
    for case in PAIRS:
        by_pair.setdefault(case["pair"]["id"], []).append(case)
    assert len(by_pair) == 15 and len(PAIRS) == 30
    registered = task_cases.read_split().get("cases") or {}
    for pair, cases in by_pair.items():
        assert sorted(c["pair"]["step"] for c in cases) == [1, 2], pair
        assert len({c["set"] for c in cases}) == 1 and all(registered.get(c["id"]) == c["set"] for c in cases)
        assert all(c["reference"] and c["pair"]["lesson"] and c["source"]["request"] for c in cases)
    assert not task_cases.check()
    assert case_sets.counts(PAIRS)[case_sets.UNSEEN] >= 10


def test_the_second_task_meets_the_project_the_first_left():
    for first in (c for c in PAIRS if c["pair"]["step"] == 1):
        second = FOLDER / f"{first['task'][:-2]}_2"
        expected = {**_files(FOLDER / first["task"] / "repo"), **_files(FOLDER / first["task"] / "solution")}
        assert _files(second / "repo") == expected, second.name
        spec = yaml.safe_load((second / "task.yaml").read_text(encoding="utf-8"))
        first_hidden = sorted(p.name for p in (FOLDER / first["task"] / "hidden").glob("*.py"))
        assert spec["check"]["regression"] == first_hidden                   # the first task stays solved
        assert all((second / "hidden" / name).is_file() for name in first_hidden)


@pytest.mark.skipif(not HAS_GIT, reason="the bench's task copy builds a git history")
def test_a_pair_grades_offline_untouched_fails_reference_passes():
    script = lab_tasks()
    pair = [c for c in PAIRS if c["pair"]["id"] == "p04_clock_seam"]
    rows = [script.smoke_case(case) for case in pair]
    assert [(r["untouched_fails"], r["reference_passes"]) for r in rows] == [(True, True), (True, True)], rows


@pytest.mark.skipif(not HAS_GIT, reason="the bench's task copy builds a git history")
def test_a_broken_convention_fails_a_solution_whose_tests_pass(tmp_path):
    script = lab_tasks()
    case = next(c for c in PAIRS if c["task"] == "p01_error_idiom_2")
    task = script.bench_task(case)
    work = tmp_path / "work"
    before = script.prepared(task, work)
    script.apply_overlay(task_cases.reference_of(PROJECT_ROOT, case["suite"], case["task"]), work)
    assert script.grade(case, task, work, before)["passed"]
    with (work / "shop" / "users.py").open("a", encoding="utf-8") as handle:     # the pitfall the pair teaches
        handle.write("\n\ndef parse_age(text):\n    if not text.isdigit():\n        raise ValueError(text)\n"
                     "    return int(text)\n")
    graded = script.grade(case, task, work, before)
    assert not graded["passed"] and graded["conventions"] == ["shop/users.py: the project's errors are AppError with "
                                                              "a code"]


def test_conventions_globs_and_skips(tmp_path):
    script = lab_tasks()
    (tmp_path / "app" / "deep").mkdir(parents=True)
    (tmp_path / "app" / "clock.py").write_text("datetime.now()\n")
    (tmp_path / "app" / "deep" / "x.py").write_text("datetime.now()\n")
    (tmp_path / "other.py").write_text("datetime.now()\n")
    rule = {"glob": "app/**/*.py", "must_not": r"datetime\.now\(", "skip": ["app/clock.py"], "why": "clock"}
    assert script.convention_problems([rule], tmp_path) == ["app/deep/x.py: clock"]
    assert script.convention_problems([{**rule, "glob": "app/*.py", "skip": []}], tmp_path) == ["app/clock.py: clock"]


def test_a_pairs_two_tasks_share_their_folder_path_for_a_seed():
    script = lab_tasks()
    first, second = (next(c for c in PAIRS if c["task"] == f"p02_money_cents_{n}") for n in (1, 2))
    with script._work_folder(first, 7) as one:
        assert Path(one).is_dir()
    with script._work_folder(second, 7) as two:
        assert two == one and not any(Path(two).iterdir())                   # the same path, a fresh folder
    with script._work_folder(second, 8) as other:
        assert other != one
    assert not Path(one).exists()
    plain = next(c for c in task_cases.load() if c["suite"] == "micro")
    with script._work_folder(plain, 7) as a, script._work_folder(plain, 7) as b:
        assert a != b


def test_the_project_memory_crosses_from_the_first_task_to_the_second(tmp_path):
    script = lab_tasks()
    first, second = (next(c for c in PAIRS if c["task"] == f"p06_logging_not_print_{n}") for n in (1, 2))
    one, two = tmp_path / "one", tmp_path / "two"
    (one / ".carlegid").mkdir(parents=True)
    (one / ".carlegid" / "knowledge.md").write_text("log with tool.logs.get_logger, never print\n")
    two.mkdir()
    script.carry_project_memory(first, one, 3, save=True)
    script.carry_project_memory(second, two, 3, save=False)
    assert (two / ".carlegid" / "knowledge.md").read_text().startswith("log with")
    third = tmp_path / "three"
    third.mkdir()
    script.carry_project_memory(second, third, 3, save=False)                 # taken once, then dropped
    assert not (third / ".carlegid").exists()
