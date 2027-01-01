"""
The task set of the harness A/B (eval/harness_ab/tasks.yaml): loading it, the balanced order (round-robin over the
decision categories, so any prefix of the order is as balanced as it can be), the throwaway workspace of a task and
its grading by the coding bench's hidden checks (scripts/bench/coding_bench_grading.py), never the user's projects.
"""

from __future__ import annotations

import hashlib
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR / "scripts" / "bench"))

from coding_bench_grading import grade_task  # noqa: E402
from coding_bench_tasks import Task, _copy_tree, build_history, missing_toolchains, snapshot_files  # noqa: E402

MANIFEST = PROJECT_DIR / "eval" / "harness_ab" / "tasks.yaml"
SUITE_FOLDERS = {"micro": PROJECT_DIR / "bench" / "suite_micro", "v2": PROJECT_DIR / "bench" / "suite_v2",
                 "own": PROJECT_DIR / "eval" / "harness_ab" / "tasks"}


@dataclass(frozen=True)
class AbTask:
    key: str                  # <suite>/<folder>, e.g. micro/m01_clamp_order
    category: str             # decision category of the manifest
    minutes: float            # prior size (a fast local model's minutes): scales the planner's estimates
    task: Task                # the coding bench's task (spec, folder)

    @property
    def prompt(self) -> str:
        return str(self.task.spec.get("prompt") or "").strip()


def load_manifest(path: Path = MANIFEST) -> tuple[list[str], list[AbTask]]:
    """(categories, tasks in the manifest's order). Unknown suites or folders raise ValueError."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    categories = [str(name) for name in data.get("categories") or []]
    tasks = []
    for entry in data.get("tasks") or []:
        suite, _, folder = str(entry["ref"]).partition("/")
        root = SUITE_FOLDERS.get(suite)
        if root is None or not (root / folder / "task.yaml").is_file():
            raise ValueError(f"unknown task {entry['ref']}")
        category = str(entry["category"])
        if category not in categories:
            raise ValueError(f"task {entry['ref']}: category {category} is not in the manifest's categories")
        spec = yaml.safe_load((root / folder / "task.yaml").read_text(encoding="utf-8")) or {}
        tasks.append(AbTask(f"{suite}/{folder}", category, float(entry.get("minutes") or 5), Task(suite, folder,
                                                                                                root / folder, spec)))
    return categories, tasks


def _rank(seed: int, key: str) -> str:
    return hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()


def balanced_order(tasks: list[AbTask], categories: list[str], seed: int = 0) -> list[AbTask]:
    """
    Round-robin over the categories (in the manifest's order), each category's smaller tasks first (ties in a
    seeded order): the first k tasks hold every category floor(k / C) or ceil(k / C) times, so a run cut short is
    still balanced, and a tight budget spends its time on as many tasks as it can.
    """
    queues = {name: sorted((t for t in tasks if t.category == name), key=lambda t: (t.minutes, _rank(seed, t.key)))
              for name in categories}
    ordered: list[AbTask] = []
    while any(queues.values()):
        for name in categories:
            if queues[name]:
                ordered.append(queues[name].pop(0))
    return ordered


def unavailable(task: AbTask) -> list[str]:
    """Toolchains the task needs that this computer lacks (the task is left out of the A/B, with the reason)."""
    return missing_toolchains(task.task.spec)


# --------------------------------------------------------------------------- #
# Workspace and grading
# --------------------------------------------------------------------------- #

def prepare(task: AbTask, work_dir: Path) -> dict[str, str]:
    """A fresh copy of repo/ with its git history in work_dir (must not exist); returns the file snapshot."""
    _copy_tree(task.task.path / "repo", work_dir)
    build_history(task.task, work_dir)
    return snapshot_files(work_dir)


def grade(task: AbTask, work_dir: Path, before: dict[str, str]) -> dict:
    """The hidden check (target + regression tests, or mutants) and the constraints; key "passed"."""
    return grade_task(task.task, work_dir, before, clean_stray=True)


def apply_solution(task: AbTask, work_dir: Path) -> None:
    """The reference solution over the workspace (solution/ overlay, .deleted lists removed paths): the fake agent."""
    source = task.task.path / "solution"
    deleted = source / ".deleted"
    for name in deleted.read_text(encoding="utf-8").split() if deleted.is_file() else []:
        target = work_dir / name
        if target.is_file():
            target.unlink()                       # the throwaway workspace only, never a user file
    for path in source.rglob("*"):
        if path.is_file() and path.name != ".deleted":
            target = work_dir / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
