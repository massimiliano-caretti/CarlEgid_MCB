"""
CODE-UNSEEN: the frozen held-out coding set (bench/heldout/code_unseen16, eval/plans/code-unseen16.yaml).

  - the set's shape: 16 tasks in the v2 format, 5 easy / 7 medium / 4 hard, Python and JavaScript, the categories of
    real work, two requests in Italian, every toolchain one both CarlEgid and OpenHands have (python, node)
  - frozen: every task folder's SHA256 equals the one pinned in the plan; the plan's order is exactly the set
  - leakage guard: no task reuses a name, a file's content or a prompt (no 8-word run in common) of the v1, v2,
    micro, pairs, harness_ab and reasoning sets, and no other plan names one of its tasks
  - kept apart: never part of "all" or v2; only the bench harness, the evaluation package and the training-data
    exclusion name its folder
  - through the real grader (slow): the visible tests run as declared, the hidden check FAILS on the starting code
    with its regression group passing, and PASSES on the reference solution within the task's constraints
"""

from __future__ import annotations

import importlib
import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench")
bench = importlib.import_module("run_coding_bench")
tasks_module = importlib.import_module("coding_bench_tasks")
versus = importlib.import_module("coding_vs_openhands")
from engine.maintenance.evaluation import plans  # noqa: E402

PLAN = plans.load("code-unseen16")
TASKS = bench.load_tasks("unseen")
HELD_OUT = tasks_module.SUITE_UNSEEN_DIR
# The other task sets the held-out tasks must not repeat (folders of task.yaml + repo/ + hidden/ ...)
OTHER_SETS = {"v1": PROJECT_ROOT / "bench" / "tasks", "v2": PROJECT_ROOT / "bench" / "suite_v2",
              "micro": PROJECT_ROOT / "bench" / "suite_micro", "pairs": PROJECT_ROOT / "eval" / "lab" / "task_pairs",
              "harness_ab": PROJECT_ROOT / "eval" / "harness_ab" / "tasks",
              "pilot": PROJECT_ROOT / "eval" / "reasoning" / "pilot"}
REASONING_PROBLEMS = PROJECT_ROOT / "eval" / "reasoning" / "problems.jsonl"
SHINGLE = 8                       # words in a row that two prompts may not share
MIN_FILE_CHARS = 80               # shorter files (an __init__.py, a pytest.ini) are too generic to count as reuse
# The only code that may name the held-out folder: the bench's suite table, the comparison harness, the evaluation
# package (reproduction) and the training-data exclusion (so a run on these tasks never becomes a training example)
ALLOWED_READERS = {"scripts/bench/coding_bench_tasks.py", "scripts/bench/coding_vs_openhands.py",
                   "scripts/training/trajectory_filters.py", "scripts/release/eval_package.py"}
HAS_GIT = shutil.which("git") is not None
ITALIAN = re.compile(r"\b(il|che|non|deve|della|sono|alle|anche)\b")


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9àèéìòù]+", text.lower())


def shingles(text: str) -> set[tuple[str, ...]]:
    found = words(text)
    return {tuple(found[i:i + SHINGLE]) for i in range(len(found) - SHINGLE + 1)}


def normalised(text: str) -> str:
    return " ".join(text.split())


def other_tasks() -> list[tuple[str, Path, dict]]:
    found = []
    for name, folder in OTHER_SETS.items():
        for spec in sorted(folder.glob("*/task.yaml")) if folder.is_dir() else []:
            found.append((f"{name}/{spec.parent.name}", spec.parent,
                          yaml.safe_load(spec.read_text(encoding="utf-8")) or {}))
    return found


def text_files(folder: Path):
    for path in sorted(folder.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            try:
                yield path, path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue


# --------------------------------------------------------------------------- #
# The set and its freeze
# --------------------------------------------------------------------------- #

def test_the_set_has_the_planned_shape():
    assert len(TASKS) == 16 and len({task.id for task in TASKS}) == 16
    assert all(task.id.startswith("u") and task.suite == "unseen" for task in TASKS)
    assert Counter(task.spec["difficulty"] for task in TASKS) == {"easy": 5, "medium": 7, "hard": 4}
    languages = Counter(task.spec["language"] for task in TASKS)
    assert set(languages) == {"python", "javascript"} and 3 <= languages["javascript"] <= 4
    categories = Counter(task.category for task in TASKS)
    assert {"bugfix_single", "bugfix_multi", "feature_multi", "refactor_api", "performance", "test_writing",
            "failing_test", "monorepo"} <= set(categories)
    assert sum(1 for task in TASKS if len(ITALIAN.findall(task.spec["prompt"])) >= 4) >= 2
    for task in TASKS:
        assert bench.validate_spec(task) == [], task.id
        assert set(task.spec["requires"]) <= {"python", "node"}, task.id        # both arms can build and test
        assert task.spec["time_budget_s"] == PLAN["frozen"]["budget_s"]
        assert (task.path / "solution").is_dir() and not list((task.path / "repo").rglob("_hidden"))
        assert not [p for p in task.path.rglob("*") if p.name in ("__pycache__", ".pytest_cache", "node_modules")]


def test_every_task_folder_is_frozen_in_the_plan():
    pinned = PLAN["frozen"]["task_sha256"]
    assert PLAN["suite"] == "unseen" and versus.plan_suite(PLAN) == "unseen"
    assert sorted(PLAN["stopping"]["task_order"]) == sorted(pinned) == sorted(task.id for task in TASKS)
    changed = [task.id for task in TASKS if tasks_module.folder_digest(task.path) != pinned[task.id]]
    assert changed == [], (f"frozen held-out tasks changed: {changed}. A frozen task is never edited: retire it and "
                           "add a new one with a new id (bench/heldout/code_unseen16/README.md)")


def test_folder_digest_sees_every_byte_and_path(tmp_path):
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / "a.py").write_text("x = 1\n")
    first = tasks_module.folder_digest(tmp_path)
    (tmp_path / "repo" / "__pycache__").mkdir()
    (tmp_path / "repo" / "__pycache__" / "a.cpython-312.pyc").write_bytes(b"\0")
    assert tasks_module.folder_digest(tmp_path) == first                    # caches are not part of a task
    (tmp_path / "repo" / "a.py").write_text("x = 2\n")
    assert tasks_module.folder_digest(tmp_path) != first
    (tmp_path / "repo" / "a.py").write_text("x = 1\n")
    (tmp_path / "repo" / "a.py").rename(tmp_path / "repo" / "b.py")
    assert tasks_module.folder_digest(tmp_path) != first


def test_the_plan_runs_this_suite_and_its_length_is_the_recorded_one():
    found = versus.estimate(PLAN)
    assert found["tasks"] == 16 and found["arms"] == ["carlegid", "openhands"] and found["budget_s"] == 300
    assert [len(look["tasks"]) for look in found["looks"]] == [8, 8]
    assert found["caps_only_s"] == 16 * 2 * 300
    assert f"{found['longest_s'] / 3600:.1f} h" in (PROJECT_ROOT / "eval" / "plans" / "code-unseen16.yaml").read_text()
    command = versus.bench_command(PLAN["stopping"]["task_order"][:1], "carlegid", "x", "http://e", Path("/r"),
                                   Path("/p"), suite=versus.plan_suite(PLAN))
    assert command[command.index("--suite") + 1] == "unseen"
    with pytest.raises(ValueError):
        versus.plan_suite({"suite": "all"})


# --------------------------------------------------------------------------- #
# Leakage guard
# --------------------------------------------------------------------------- #

def test_no_name_of_another_set_is_reused():
    others = other_tasks()
    assert len(others) > 50                                                 # the other sets were found
    taken_ids = {path.name for _, path, _ in others}
    taken_titles = {normalised(str(spec.get("title") or "")).lower() for _, _, spec in others} - {""}
    for task in TASKS:
        assert task.id not in taken_ids and task.id.split("_", 1)[1] not in {i.split("_", 1)[-1] for i in taken_ids}
        assert normalised(task.spec["title"]).lower() not in taken_titles, task.id


def test_no_file_content_of_another_set_is_reused():
    taken: dict[str, str] = {}
    for key, folder, _ in other_tasks():
        for path, text in text_files(folder):
            if len(normalised(text)) >= MIN_FILE_CHARS:
                taken.setdefault(normalised(text), f"{key}/{path.relative_to(folder)}")
    reused = [(f"{task.id}/{path.relative_to(task.path)}", taken[normalised(text)])
              for task in TASKS for path, text in text_files(task.path)
              if len(normalised(text)) >= MIN_FILE_CHARS and normalised(text) in taken]
    assert reused == []


def test_no_prompt_of_another_set_is_reused():
    prompts = {key: str(spec.get("prompt") or "") for key, _, spec in other_tasks()}
    if REASONING_PROBLEMS.is_file():
        for line in REASONING_PROBLEMS.read_text(encoding="utf-8").splitlines():
            if line.strip():
                problem = json.loads(line)
                prompts[f"reasoning/{problem.get('id')}"] = str(problem.get("prompt") or "")
    taken: dict[tuple[str, ...], str] = {}
    for key, prompt in prompts.items():
        for run in shingles(prompt):
            taken.setdefault(run, key)
    shared = {task.id: sorted({taken[run] for run in shingles(task.spec["prompt"]) if run in taken}) for task in TASKS}
    assert {task: keys for task, keys in shared.items() if keys} == {}
    # and the held-out prompts do not repeat each other
    for index, task in enumerate(TASKS):
        for other in TASKS[index + 1:]:
            assert not shingles(task.spec["prompt"]) & shingles(other.spec["prompt"]), (task.id, other.id)


def test_no_other_plan_names_a_held_out_task():
    ids = {task.id for task in TASKS}
    for path in sorted((PROJECT_ROOT / "eval" / "plans").glob("*.yaml")):
        if path.stem == "code-unseen16":
            continue
        text = path.read_text(encoding="utf-8")
        assert not [task for task in ids if task in text], path.name
        order = ((yaml.safe_load(text) or {}).get("stopping") or {}).get("task_order") or []
        assert not set(order) & ids, path.name


# --------------------------------------------------------------------------- #
# Kept apart from tuning
# --------------------------------------------------------------------------- #

def test_the_set_is_never_part_of_the_tuning_suites():
    assert "unseen" not in tasks_module.ALL_SUITES
    assert not {task.id for task in TASKS} & {task.id for task in bench.load_tasks("all") + bench.load_tasks("micro")}
    assert HELD_OUT.parent.name == "heldout" and HELD_OUT.is_dir()


@pytest.mark.skipif(not HAS_GIT, reason="git not installed")
def test_only_the_harness_names_the_held_out_folder():
    pattern = re.compile(r"code_unseen16|bench/heldout|SUITE_UNSEEN_DIR|load_tasks\(\s*[\"']unseen")
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "engine", "scripts",
                             "interface", "config"], cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=60)
    assert listed.returncode == 0, listed.stderr
    readers = set()
    for name in listed.stdout.splitlines():
        path = PROJECT_ROOT / name
        if path.suffix in (".py", ".js", ".mjs", ".ts", ".yaml", ".yml", ".json", ".md") and path.is_file():
            try:
                if pattern.search(path.read_text(encoding="utf-8")):
                    readers.add(name)
            except (UnicodeDecodeError, OSError):
                continue
    assert readers <= ALLOWED_READERS, sorted(readers - ALLOWED_READERS)


def test_training_data_never_holds_a_held_out_task():
    add_script_folders("training")
    filters = importlib.import_module("trajectory_filters")
    index = filters.BenchIndex.load()
    task = TASKS[0]
    assert index.match([{"role": "user", "content": task.spec["prompt"]}]) == task.key


# --------------------------------------------------------------------------- #
# Through the real grader
# --------------------------------------------------------------------------- #

def run_visible(task, work_dir: Path) -> subprocess.CompletedProcess:
    command = (task.spec.get("visible") or {}).get("command", "pytest")
    if command == "pytest":
        argv = [str(bench.check_python()), "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    elif command == "node":
        argv = ["node", "--test"]
    else:
        argv = ["sh", "-c", command]
    return subprocess.run(argv, cwd=work_dir, capture_output=True, text=True, timeout=300,
                          env=bench._check_env(work_dir, task.spec))


def apply_solution(task, work_dir: Path) -> None:
    for source in (task.path / "solution").rglob("*"):
        if source.is_file() and "__pycache__" not in source.parts:
            target = work_dir / source.relative_to(task.path / "solution")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())


@pytest.mark.parametrize("task", [t for t in TASKS if t.spec["check"]["kind"] == "mutation"], ids=lambda t: t.id)
def test_mutants_apply_to_protected_starting_code(task):
    mutants = yaml.safe_load((task.path / "hidden" / task.spec["check"]["mutants"]).read_text(encoding="utf-8"))
    assert len(mutants) >= 6 and len({m["id"] for m in mutants}) == len(mutants)
    for mutant in mutants:
        assert (task.path / "repo" / mutant["file"]).read_text(encoding="utf-8").count(mutant["find"]) == 1
        assert bench._matches(mutant["file"], task.spec["protected"])


@pytest.mark.slow                                  # every task's toolchain, three times: 2-6 minutes in all
@pytest.mark.parametrize("task", TASKS, ids=[t.id for t in TASKS])
def test_held_out_task_through_the_real_grader(task, tmp_path):
    missing = bench.missing_toolchains(task.spec)
    if missing:
        pytest.skip(f"missing toolchain: {missing}")
    start = tmp_path / "start"
    before = bench.prepare_workdir(task, start)
    visible = run_visible(task, start)
    output = (visible.stdout + visible.stderr)[-1500:]
    if (task.spec.get("visible") or {}).get("expect", "pass") == "pass":
        assert visible.returncode == 0, output
    else:
        assert visible.returncode not in (0, 4, 5), output                    # ran and failed, not a usage error
    graded = bench.grade_task(task, start, before)
    assert not graded["passed"] and not graded["target_ok"], "the hidden check must fail on the starting code"
    assert graded["regression_ok"], graded["output"][-2000:]                # behaviour to keep holds at the start
    solved = tmp_path / "solved"
    before = bench.prepare_workdir(task, solved)
    apply_solution(task, solved)
    graded = bench.grade_task(task, solved, before)
    assert graded["passed"] and graded["regressions"] == 0, graded["output"][-3000:]
    assert graded["constraints"]["protected_violations"] == [] and graded["constraints"]["out_of_scope"] == []
    if task.spec["check"]["kind"] == "mutation":
        assert graded["mutation"]["kill_ratio"] == 1.0 and not graded["mutation"]["invalid"]
    else:
        visible = run_visible(task, solved)
        assert visible.returncode == 0, (visible.stdout + visible.stderr)[-1500:]   # the visible tests pass too
