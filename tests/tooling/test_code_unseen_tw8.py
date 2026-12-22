"""
CODE-UNSEEN-TW8: the frozen held-out test-writing set (bench/heldout/code_unseen_tw8, eval/plans/code-unseen-tw8.yaml).

  - the set's shape: 8 test-writing tasks in the v2 format graded by hidden mutants (the rule of v2/13, v2/14, m08 and
    u10: the written tests pass on the original code and kill at least min_kill_ratio of the mutants), 5 Python
    (pytest) and 3 JavaScript (node:test, ESM and CommonJS), one request in Italian, one request broken across lines,
    one 40-line module up to a 2-file project of about 200 lines, 8-12 mutants per task
  - frozen: every task folder's SHA256 equals the one pinned in the plan, and the set's hash the one in its README
  - the reference suites (solution/, never in the agent's view), run as the bench's mutation grading runs them: each
    passes on the original code and kills EVERY mutant (so no mutant is equivalent; the mutants run in parallel, one
    copy each); a language whose runtime is missing is skipped, with the reason
  - the plan is valid, runs this suite, and its recorded length is the dry run's
  - leakage guard: no task reuses a name, a file's content or a prompt (no 8-word run in common) of the other sets,
    code_unseen16 included, and no other plan names one of its tasks; only the harness names its folder
  - through the real grader (slow): the hidden check FAILS on the starting code (the smoke test alone kills too few
    mutants) and PASSES on the reference solution within the task's constraints
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench")
bench = importlib.import_module("run_coding_bench")
tasks_module = importlib.import_module("coding_bench_tasks")
versus = importlib.import_module("coding_vs_openhands")
plan_module = importlib.import_module("coding_vs_openhands_plan")
unseen16 = importlib.import_module("tests.tooling.test_code_unseen")
from engine.maintenance.evaluation import plans  # noqa: E402

PLAN_ID = "code-unseen-tw8"
PLAN_FILE = PROJECT_ROOT / "eval" / "plans" / f"{PLAN_ID}.yaml"
PLAN = plans.load(PLAN_ID)
SUITE = "unseen_tw8"
TASKS = bench.load_tasks(SUITE)
HELD_OUT = tasks_module.SUITE_UNSEEN_TW8_DIR
README = HELD_OUT / "README.md"
OTHER_SETS = {**unseen16.OTHER_SETS, "unseen16": tasks_module.SUITE_UNSEEN_DIR}
ALLOWED_READERS = {"scripts/bench/coding_bench_tasks.py", "scripts/bench/coding_vs_openhands.py",
                   "scripts/bench/coding_vs_openhands_plan.py", "scripts/training/trajectory_filters.py"}
HAS_GIT = shutil.which("git") is not None
WORKERS = max(1, min(4, (os.cpu_count() or 2) // 2))
RUNTIME = {"python": "the agent's Python (or this one) with pytest", "node": "node (node --test)"}


def mutants_of(task) -> list[dict]:
    return yaml.safe_load((task.path / "hidden" / task.spec["check"]["mutants"]).read_text(encoding="utf-8"))


def source_files(task) -> list[Path]:
    """The code under test: the repo's files the task protects."""
    repo = task.path / "repo"
    return [p for p in sorted(repo.rglob("*")) if p.is_file()
            and bench._matches(p.relative_to(repo).as_posix(), task.spec["protected"])]


def set_hash(digests: dict[str, str]) -> str:
    """The whole set's fingerprint: SHA256 of "<task id> <folder digest>" lines in id order."""
    return hashlib.sha256("".join(f"{key} {digests[key]}\n" for key in sorted(digests)).encode("ascii")).hexdigest()


def skip_without_runtime(task) -> None:
    missing = bench.missing_toolchains(task.spec)
    if missing:
        pytest.skip(f"{task.id}: {', '.join(RUNTIME.get(m, m) for m in missing)} not installed here, so its "
                    f"{task.spec['language']} reference suite cannot run")


def solved_copy(task, work_dir: Path) -> dict[str, str]:
    before = bench.prepare_workdir(task, work_dir)
    unseen16.apply_solution(task, work_dir)
    return before


# --------------------------------------------------------------------------- #
# The set and its freeze
# --------------------------------------------------------------------------- #

def test_the_set_has_the_planned_shape():
    assert len(TASKS) == 8 and len({task.id for task in TASKS}) == 8
    assert all(task.id.startswith("w") and task.suite == SUITE for task in TASKS)
    assert Counter(task.spec["language"] for task in TASKS) == {"python": 5, "javascript": 3}
    for task in TASKS:
        check = task.spec["check"]
        assert bench.validate_spec(task) == [], task.id
        assert task.category == "test_writing" and check["kind"] == "mutation", task.id
        assert check["min_kill_ratio"] == 0.8                                   # the rule of v2/13, v2/14, m08, u10
        assert check["framework"] == {"python": "pytest", "javascript": "node"}[task.spec["language"]]
        assert set(task.spec["requires"]) <= {"python", "node"}, task.id        # both arms can build and test
        assert task.spec["time_budget_s"] == PLAN["frozen"]["budget_s"]
        assert (task.path / "solution").is_dir() and not list((task.path / "repo").rglob("_hidden"))
        assert not [p for p in task.path.rglob("*") if p.name in ("__pycache__", ".pytest_cache", "node_modules")]
    module_types = {json_type(task) for task in TASKS if task.spec["language"] == "javascript"}
    assert module_types == {"module", "commonjs"}                               # ESM and CommonJS both
    assert sum(1 for task in TASKS if len(unseen16.ITALIAN.findall(task.spec["prompt"])) >= 4) == 1
    assert sum(1 for task in TASKS if broken_across_lines(task.spec["prompt"])) == 1
    sizes = {task.id: (len(source_files(task)), sum(len(p.read_text().splitlines()) for p in source_files(task)))
             for task in TASKS}
    assert min(lines for _, lines in sizes.values()) <= 45                    # a module of about 40 lines
    assert any(files >= 2 and 180 <= lines <= 220 for files, lines in sizes.values())   # 2 files, about 200 lines
    assert all(lines <= 220 for _, lines in sizes.values())


def json_type(task) -> str:
    return json.loads((task.path / "repo" / "package.json").read_text(encoding="utf-8")).get("type", "commonjs")


def broken_across_lines(prompt: str) -> bool:
    """A request typed in short fragments: most lines short, several ending mid-sentence."""
    lines = [line.strip() for line in prompt.strip().splitlines()]
    short = [line for line in lines if len(line.split()) <= 7]
    mid_sentence = [line for line in lines[:-1] if not line.endswith((".", ":", ";", "?", "!"))]
    return len(lines) >= 8 and len(short) >= len(lines) // 2 and len(mid_sentence) >= 6


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_mutants_are_well_formed(task):
    mutants = mutants_of(task)
    assert 8 <= len(mutants) <= 12 and len({m["id"] for m in mutants}) == len(mutants)
    for mutant in mutants:
        assert mutant["find"] != mutant["replace"], mutant["id"]
        assert (task.path / "repo" / mutant["file"]).read_text(encoding="utf-8").count(mutant["find"]) == 1, mutant["id"]
        assert bench._matches(mutant["file"], task.spec["protected"]), mutant["id"]
    # the reference suite is the only file of solution/, in the folder the task's tests glob looks at
    solution = [p.relative_to(task.path / "solution").as_posix() for p in (task.path / "solution").rglob("*")
                if p.is_file()]
    assert len(solution) == 1 and bench._matches(solution[0], task.spec["allowed"]), solution
    assert any(Path(solution[0]).match(pattern) for pattern in task.spec["check"]["tests"])
    assert solution[0].split("/")[-1] in task.spec["prompt"]                    # the file the request asks for


def test_every_task_folder_and_the_set_are_frozen():
    pinned = PLAN["frozen"]["task_sha256"]
    assert PLAN["suite"] == SUITE and versus.plan_suite(PLAN) == SUITE
    assert sorted(PLAN["stopping"]["task_order"]) == sorted(pinned) == sorted(task.id for task in TASKS)
    found = {task.id: tasks_module.folder_digest(task.path) for task in TASKS}
    changed = [key for key in found if found[key] != pinned[key]]
    assert changed == [], (f"frozen held-out tasks changed: {changed}. A frozen task is never edited: retire it and "
                           "add a new one with a new id (bench/heldout/code_unseen_tw8/README.md)")
    text = README.read_text(encoding="utf-8")
    assert "2026-12-22" in text and PLAN["fixed_at"].startswith("2026-12-22")
    assert f"`{set_hash(pinned)}`" in text                                      # the set's hash, in its README


# --------------------------------------------------------------------------- #
# The reference suites against the mutants (the bench's own mutation grading)
# --------------------------------------------------------------------------- #

def run_tests(task, work: Path) -> tuple[int, str]:
    """The task's tests glob run as the bench's mutation grading runs it (the same command, environment, time-out)."""
    check = task.spec["check"]
    files = sorted({p.relative_to(work).as_posix() for pattern in check["tests"] for p in work.glob(pattern)
                    if p.is_file()})
    command = bench._test_command(check.get("framework", "pytest"), files, bench.check_python())
    return bench._run(command, work, bench._check_env(work, task.spec), timeout=120)


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_the_reference_suite_passes_and_kills_every_mutant(task, tmp_path):
    skip_without_runtime(task)
    solved = tmp_path / "solved"
    solved_copy(task, solved)
    code, output = run_tests(task, solved)
    assert code == 0, f"the reference suite fails on the original code:\n{output[-2000:]}"

    def killed(item: tuple[int, dict]) -> tuple[str, bool]:
        index, mutant = item
        work = tmp_path / f"mutant{index}"
        shutil.copytree(solved, work, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        path = work / mutant["file"]
        path.write_text(path.read_text(encoding="utf-8").replace(mutant["find"], mutant["replace"], 1), encoding="utf-8")
        return mutant["id"], run_tests(task, work)[0] != 0

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:                    # one copy per mutant: in parallel
        results = list(pool.map(killed, enumerate(mutants_of(task))))
    survivors = [name for name, dead in results if not dead]
    assert len(results) == len(mutants_of(task)) and survivors == [], \
        f"mutants the reference suite does not kill (equivalent or untested): {survivors}"


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def test_the_plan_is_valid_and_its_length_is_the_recorded_one():
    assert plans.problems(yaml.safe_load(PLAN_FILE.read_text(encoding="utf-8")), PLAN_ID) == []
    assert PLAN["conditions"] == ["carlegid", "openhands"] and PLAN["baseline"] == "openhands"
    assert PLAN["sample"]["n"] == 8 and PLAN["analysis"]["test"] == "mcnemar"
    assert PLAN["frozen"]["budget_s"] == 300 and PLAN["frozen"]["model"] == "qwen3.5:9b"
    found = versus.estimate(PLAN)
    assert found["tasks"] == 8 and found["arms"] == ["carlegid", "openhands"] and found["budget_s"] == 300
    assert [len(look["tasks"]) for look in found["looks"]] == [4, 4]           # two blocks, the arms' order swapped
    assert [look["is_look"] for look in found["looks"]] == [False, True]
    assert found["caps_only_s"] == 8 * 2 * 300
    assert found["longest_s"] <= plan_module.OWNER_LIMIT_S                      # within the owner's 5 h
    assert f"{found['longest_s'] / 3600:.1f} h" in PLAN_FILE.read_text(encoding="utf-8")
    command = versus.bench_command(PLAN["stopping"]["task_order"][:1], "carlegid", "x", "http://e", Path("/r"),
                                   Path("/p"), suite=versus.plan_suite(PLAN))
    assert command[command.index("--suite") + 1] == SUITE
    row = (PROJECT_ROOT / "eval" / "REPRODUCE.md").read_text(encoding="utf-8")
    assert f"| {PLAN_ID} |" in row and f"--plan {PLAN_ID} --dry-run" in row


# --------------------------------------------------------------------------- #
# Leakage guard and kept apart
# --------------------------------------------------------------------------- #

def other_tasks() -> list[tuple[str, Path, dict]]:
    found = []
    for name, folder in OTHER_SETS.items():
        for spec in sorted(folder.glob("*/task.yaml")) if folder.is_dir() else []:
            found.append((f"{name}/{spec.parent.name}", spec.parent,
                          yaml.safe_load(spec.read_text(encoding="utf-8")) or {}))
    return found


def test_no_name_file_or_prompt_of_another_set_is_reused():
    others = other_tasks()
    assert len(others) > 60 and any(key.startswith("unseen16/") for key, _, _ in others)
    taken_ids = {path.name for _, path, _ in others}
    suffixes = {i.split("_", 1)[-1] for i in taken_ids}
    titles = {unseen16.normalised(str(spec.get("title") or "")).lower() for _, _, spec in others} - {""}
    for task in TASKS:
        assert task.id not in taken_ids and task.id.split("_", 1)[1] not in suffixes, task.id
        assert unseen16.normalised(task.spec["title"]).lower() not in titles, task.id
    contents: dict[str, str] = {}
    for key, folder, _ in others:
        for path, text in unseen16.text_files(folder):
            if len(unseen16.normalised(text)) >= unseen16.MIN_FILE_CHARS:
                contents.setdefault(unseen16.normalised(text), f"{key}/{path.relative_to(folder)}")
    reused = [f"{task.id}/{path.relative_to(task.path)}" for task in TASKS for path, text in unseen16.text_files(task.path)
              if len(unseen16.normalised(text)) >= unseen16.MIN_FILE_CHARS and unseen16.normalised(text) in contents]
    assert reused == []
    runs: dict[tuple[str, ...], str] = {}
    for key, _, spec in others:
        for run in unseen16.shingles(str(spec.get("prompt") or "")):
            runs.setdefault(run, key)
    shared = {task.id: sorted({runs[r] for r in unseen16.shingles(task.spec["prompt"]) if r in runs}) for task in TASKS}
    assert {key: found for key, found in shared.items() if found} == {}
    for index, task in enumerate(TASKS):
        for other in TASKS[index + 1:]:
            assert not unseen16.shingles(task.spec["prompt"]) & unseen16.shingles(other.spec["prompt"]), (task.id, other.id)


def test_no_other_plan_names_a_held_out_task():
    ids = {task.id for task in TASKS}
    for path in sorted((PROJECT_ROOT / "eval" / "plans").glob("*.yaml")):
        if path.stem == PLAN_ID:
            continue
        text = path.read_text(encoding="utf-8")
        assert not [task for task in ids if task in text], path.name


def test_the_set_is_never_part_of_the_tuning_suites():
    assert SUITE not in tasks_module.ALL_SUITES and SUITE in tasks_module.V2_FORMAT
    tuning = {task.id for task in bench.load_tasks("all") + bench.load_tasks("micro") + bench.load_tasks("unseen")}
    assert not {task.id for task in TASKS} & tuning
    assert HELD_OUT.parent.name == "heldout" and HELD_OUT.is_dir()


@pytest.mark.skipif(not HAS_GIT, reason="git not installed")
def test_only_the_harness_names_the_held_out_folder():
    pattern = re.compile(r"code_unseen_tw8|SUITE_UNSEEN_TW8_DIR|unseen_tw8")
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
    for task in TASKS:
        assert index.match([{"role": "user", "content": task.spec["prompt"]}]) == task.key


# --------------------------------------------------------------------------- #
# Through the real grader
# --------------------------------------------------------------------------- #

@pytest.mark.slow                    # every mutant twice through the real grader: 2-15 minutes in all
@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_held_out_task_through_the_real_grader(task, tmp_path):
    skip_without_runtime(task)
    start = tmp_path / "start"
    before = bench.prepare_workdir(task, start)
    visible = unseen16.run_visible(task, start)
    assert visible.returncode == 0, (visible.stdout + visible.stderr)[-1500:]   # the smoke test passes
    graded = bench.grade_task(task, start, before)
    assert not graded["passed"] and not graded["target_ok"], "the hidden check must fail on the starting code"
    assert graded["mutation"]["base_ok"] and graded["mutation"]["kill_ratio"] < 0.8
    solved = tmp_path / "solved"
    before = solved_copy(task, solved)
    graded = bench.grade_task(task, solved, before)
    assert graded["passed"], graded["output"][-3000:]
    assert graded["constraints"]["protected_violations"] == [] and graded["constraints"]["out_of_scope"] == []
    assert graded["mutation"]["kill_ratio"] == 1.0 and not graded["mutation"]["invalid"]
    visible = unseen16.run_visible(task, solved)
    assert visible.returncode == 0, (visible.stdout + visible.stderr)[-1500:]
