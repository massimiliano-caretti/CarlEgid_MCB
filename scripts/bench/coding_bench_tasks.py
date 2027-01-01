"""
Suites and tasks of the coding benchmark (scripts/bench/run_coding_bench.py): loading and validating the task specs,
the working copy with its git history, file snapshots and the constraint checks.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import yaml

import bench_external as ext
from coding_bench_env import PROJECT_DIR

TASKS_DIR = PROJECT_DIR / "bench" / "tasks"
SUITE_V2_DIR = PROJECT_DIR / "bench" / "suite_v2"
SUITE_MICRO_DIR = PROJECT_DIR / "bench" / "suite_micro"
# CODE-UNSEEN: the frozen held-out set (eval/plans/code-unseen16.yaml). Never opened while tuning, never part of "all",
# reported apart (docs/BENCH_OPENHANDS.md); its folders' digests are pinned in the plan (tests/tooling/test_code_unseen.py)
SUITE_UNSEEN_DIR = PROJECT_DIR / "bench" / "heldout" / "code_unseen16"
# CODE-UNSEEN-TW8: the frozen held-out test-writing set (eval/plans/code-unseen-tw8.yaml), the same rules
# (tests/tooling/test_code_unseen_tw8.py)
SUITE_UNSEEN_TW8_DIR = PROJECT_DIR / "bench" / "heldout" / "code_unseen_tw8"
AGENT_PYTHON = Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"
DEFAULT_TIME_BUDGET_S = 1200   # v2 task without time_budget_s

SUITES = ("v1", "v2", "micro", "unseen", "unseen_tw8")
ALL_SUITES = ("v1", "v2")         # "all": micro is a quick subset for harness iteration, never part of it
V2_FORMAT = ("v2", "micro", "unseen", "unseen_tw8")   # suites in the v2 task format (task.yaml checks, hidden/, history/)
EXTERNAL_SUITES = ("swebench", "polyglot")
SWEBENCH_BUDGET_S = 3600
CATEGORIES = ("bugfix_single", "bugfix_multi", "feature_multi", "refactor_api", "rename_move", "migration",
              "failing_test", "test_writing", "performance", "monorepo")
CHECK_KINDS = ("pytest", "node", "command", "mutation")
# Toolchain name -> executables (any of them); "python" is the interpreter that runs the hidden tests
TOOLCHAINS = {"node": ("node",), "cmake": ("cmake",), "cc": ("cc", "gcc", "clang"), "go": ("go",),
              "cargo": ("cargo",), "git": ("git",), "javac": ("javac",), "java": ("java",), "tsc": ("tsc",)}
# Never counted as changes of the agent: caches, build output, CarlEgid's own files, the hidden tests
IGNORED_PARTS = {".git", "__pycache__", ".pytest_cache", "node_modules", ".mypy_cache", ".ruff_cache", ".carlegid",
                 "build", "_hidden", ".venv", "venv", ".tox", "dist", "coverage", "htmlcov", "target"}
IGNORED_SUFFIXES = (".pyc", ".pyo", ".carlegid-tmp", ".o")
IGNORED_NAMES = {".carlegid_junit.xml", ".coverage", ".DS_Store"}
GIT_IDENTITY = ("-c", "user.name=Bench Developer", "-c", "user.email=bench@example.invalid",
                "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main")
HISTORY_START = datetime(2026, 1, 5, 9, 30)
DEFAULT_GITIGNORE = "__pycache__/\n*.pyc\n.pytest_cache/\nnode_modules/\nbuild/\ntarget/\n"


@dataclass
class Task:
    suite: str                      # v1 | v2 | micro | unseen | unseen_tw8
    id: str                         # folder name
    path: Path
    spec: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        """Name in results.jsonl: v1 keeps the bare folder name (comparable with older runs)."""
        return self.id if self.suite == "v1" else f"{self.suite}/{self.id}"

    @property
    def category(self) -> str:
        return self.spec.get("category") or "v1"

    @property
    def time_budget_s(self) -> int:
        return int(self.spec.get("time_budget_s") or DEFAULT_TIME_BUDGET_S)


def suite_dirs() -> dict[str, Path]:
    return {"v1": TASKS_DIR, "v2": SUITE_V2_DIR, "micro": SUITE_MICRO_DIR, "unseen": SUITE_UNSEEN_DIR,
            "unseen_tw8": SUITE_UNSEEN_TW8_DIR}


def load_tasks(suite: str = "v1", selectors: list[str] | None = None, category: list[str] | str | None = None) -> list[Task]:
    """Tasks of a suite ("all" = v1 + v2), filtered by id prefixes / keys and categories."""
    names = ALL_SUITES if suite == "all" else (suite,)
    categories = [category] if isinstance(category, str) else list(category or [])
    tasks = []
    for name in names:
        folder = suite_dirs()[name]
        if not folder.is_dir():
            continue
        for path in sorted(p for p in folder.iterdir() if p.is_dir() and (p / "task.yaml").is_file()):
            task = Task(name, path.name, path, yaml.safe_load((path / "task.yaml").read_text(encoding="utf-8")) or {})
            if selectors and not any(path.name.startswith(s) or task.key.startswith(s) or task.key == s
                                     for s in selectors):
                continue
            if categories and task.category not in categories:
                continue
            tasks.append(task)
    return tasks


FREEZE_SKIPPED = {"__pycache__", ".pytest_cache", "node_modules"}


def folder_digest(path: Path) -> str:
    """SHA256 of a task folder (a frozen task's fingerprint): every file's relative path and bytes, in path order;
    caches (__pycache__, .pytest_cache, node_modules, *.pyc) are not part of it."""
    digest = hashlib.sha256()
    files = sorted(p for p in Path(path).rglob("*") if p.is_file() and not FREEZE_SKIPPED & set(p.parts)
                   and p.suffix != ".pyc")
    for file in files:
        digest.update(file.relative_to(path).as_posix().encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(file.read_bytes()).hexdigest().encode("ascii") + b"\n")
    return digest.hexdigest()


def validate_spec(task: Task) -> list[str]:
    """Problems of a v2 task.yaml (empty list = well-formed)."""
    spec, problems = task.spec, []
    for key in ("id", "title", "category", "language", "difficulty", "prompt", "check", "time_budget_s"):
        if not spec.get(key):
            problems.append(f"missing '{key}'")
    if spec.get("id") and spec["id"] != task.id:
        problems.append(f"id '{spec['id']}' differs from the folder name")
    if spec.get("category") and spec["category"] not in CATEGORIES:
        problems.append(f"unknown category '{spec['category']}'")
    if spec.get("difficulty") and spec["difficulty"] not in ("easy", "medium", "hard"):
        problems.append(f"unknown difficulty '{spec['difficulty']}'")
    check = spec.get("check") or {}
    if check.get("kind") not in CHECK_KINDS:
        problems.append(f"unknown check kind '{check.get('kind')}'")
    hidden = task.path / "hidden"
    for name in list(check.get("target") or []) + list(check.get("regression") or []):
        if not (hidden / name).is_file():
            problems.append(f"hidden file '{name}' not found")
    if check.get("kind") == "mutation":
        if not (hidden / check.get("mutants", "mutants.yaml")).is_file():
            problems.append("mutation check without a mutants file")
        if not check.get("tests"):
            problems.append("mutation check without 'tests' (the test files the agent writes)")
    if check.get("kind") in ("pytest", "node") and not check.get("target"):
        problems.append("check without 'target' hidden tests")
    if check.get("kind") == "command" and not check.get("target_command"):
        problems.append("command check without 'target_command'")
    if not (task.path / "repo").is_dir():
        problems.append("no repo/ folder")
    return problems


def missing_toolchains(spec: dict, python: Path | None = None) -> list[str]:
    """Required toolchains (task.yaml `requires`) that are not installed here."""
    missing = []
    for name in spec.get("requires") or []:
        if name == "python":
            interpreter = python or check_python()
            if not Path(interpreter).exists():
                missing.append("python")
        elif not any(shutil.which(exe) for exe in TOOLCHAINS.get(name, (name,))):
            missing.append(name)
    return missing


def check_python() -> Path:
    """Interpreter of the hidden Python tests: the agent's environment, else this one."""
    return AGENT_PYTHON if AGENT_PYTHON.exists() else Path(sys.executable)


def _git(work_dir: Path, *args: str, when: datetime | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
    if when is not None:
        stamp = when.strftime("%Y-%m-%dT%H:%M:%S")
        env.update(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
    return subprocess.run(["git", *GIT_IDENTITY, *args], cwd=work_dir, capture_output=True, text=True, env=env,
                          timeout=60)


def _copy_tree(source: Path, target: Path) -> None:
    shutil.copytree(source, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc",
                                                                                       ".pytest_cache"))


def _is_test_path(relative: str) -> bool:
    parts = relative.split("/")
    name = parts[-1]
    return any(p in ("tests", "test", "__tests__") for p in parts[:-1]) or name.startswith("test_") \
        or name.endswith(("_test.py", ".test.js", ".test.mjs", ".test.ts"))


def _is_doc_path(relative: str) -> bool:
    name = relative.rsplit("/", 1)[-1]
    return name.lower().endswith((".md", ".rst", ".txt")) or name in (".gitignore", "pytest.ini", "package.json")


def build_history(task: Task, work_dir: Path) -> list[str]:
    """
    git init + a few commits. With history/<NN_slug>/ folders (overlays of older versions; MESSAGE holds the
    commit message, .deleted lists paths to remove) the repository is replayed stage by stage and the final
    state of repo/ is the last commit; otherwise three commits: sources, tests, docs/configuration.
    Returns the commit messages (oldest first). Never raises: without git the folder simply has no history.
    """
    if not shutil.which("git"):
        return []
    try:
        if not (work_dir / ".gitignore").exists():
            (work_dir / ".gitignore").write_text(DEFAULT_GITIGNORE, encoding="utf-8")
        final_files = {p.relative_to(work_dir).as_posix() for p in work_dir.rglob("*")
                       if p.is_file() and ".git" not in p.relative_to(work_dir).parts}
        _git(work_dir, "init", "-q")
        messages: list[str] = []
        when = HISTORY_START
        stages = sorted(p for p in (task.path / "history").iterdir() if p.is_dir()) \
            if (task.path / "history").is_dir() else []
        if stages:
            staging = Path(tempfile.mkdtemp(prefix="bench-final-"))
            try:
                _copy_tree(work_dir, staging)                      # the final state, restored at the end
                for item in work_dir.iterdir():
                    if item.name != ".git":
                        shutil.rmtree(item) if item.is_dir() else item.unlink()
                for stage in stages:
                    for name in (stage / ".deleted").read_text().split() if (stage / ".deleted").is_file() else []:
                        target = work_dir / name
                        if target.is_file():
                            target.unlink()
                    for source in stage.rglob("*"):
                        if source.is_file() and source.name not in ("MESSAGE", ".deleted"):
                            target = work_dir / source.relative_to(stage)
                            target.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(source, target)
                    message = (stage / "MESSAGE").read_text().strip() if (stage / "MESSAGE").is_file() else stage.name
                    _git(work_dir, "add", "-A")
                    _git(work_dir, "commit", "-q", "-m", message, when=when)
                    messages.append(message)
                    when += timedelta(days=2, hours=3)
                for path in list(work_dir.rglob("*")):
                    relative = path.relative_to(work_dir).as_posix()
                    if path.is_file() and ".git" not in path.relative_to(work_dir).parts and relative not in final_files:
                        path.unlink()
                _copy_tree(staging, work_dir)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
            final_message = task.spec.get("final_commit") or "Current state"
            _git(work_dir, "add", "-A")
            if _git(work_dir, "commit", "-q", "-m", final_message, when=when).returncode == 0:
                messages.append(final_message)
            return messages
        groups = [("Initial implementation", [f for f in sorted(final_files) if not _is_test_path(f) and not _is_doc_path(f)]),
                  ("Add tests", [f for f in sorted(final_files) if _is_test_path(f)]),
                  ("Add documentation and configuration", None)]
        for message, files in groups:
            if files is None:
                _git(work_dir, "add", "-A")
            elif files:
                _git(work_dir, "add", "--", *files)
            else:
                continue
            if _git(work_dir, "commit", "-q", "-m", message, when=when).returncode == 0:
                messages.append(message)
                when += timedelta(days=3, hours=5)
        return messages
    except (OSError, subprocess.SubprocessError):
        return []


def _ignored(relative: Path) -> bool:
    return (any(part in IGNORED_PARTS for part in relative.parts) or relative.name in IGNORED_NAMES
            or relative.name.endswith(IGNORED_SUFFIXES))


def snapshot_files(root: Path) -> dict[str, str]:
    """relative path -> sha256 of the content, for every file of the project (caches and .git excluded)."""
    snapshot = {}
    for path in sorted(Path(root).rglob("*")):
        relative = path.relative_to(root)
        if not path.is_file() or _ignored(relative):
            continue
        try:
            snapshot[relative.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
    return snapshot


def changed_files(before: dict[str, str], after: dict[str, str]) -> dict[str, list[str]]:
    return {"added": sorted(set(after) - set(before)), "deleted": sorted(set(before) - set(after)),
            "modified": sorted(p for p in set(before) & set(after) if before[p] != after[p])}


def _matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def check_constraints(spec: dict, before: dict[str, str], after: dict[str, str]) -> dict:
    """
    What the agent changed against the task's constraints:
      protected     globs of files that must stay byte-identical ("do not touch X"): any change = violation
      allowed       globs where changes are expected: changes elsewhere are out of scope (recorded, not failing)
    """
    changes = changed_files(before, after)
    touched = changes["added"] + changes["deleted"] + changes["modified"]
    protected = list(spec.get("protected") or [])
    allowed = list(spec.get("allowed") or [])
    return {
        "changed_files": sorted(touched),
        "added": changes["added"], "deleted": changes["deleted"], "modified": changes["modified"],
        "protected_violations": sorted(p for p in touched if _matches(p, protected)),
        "out_of_scope": sorted(p for p in touched if allowed and not _matches(p, allowed) and not _matches(p, protected)),
    }


def external_tasks(args) -> list[Task]:
    """SWE-bench instances or Polyglot exercises selected by the arguments (ext.BenchDataMissing when absent)."""
    selectors = list(args.tasks) + list(args.task)
    tasks: list[Task] = []
    if args.suite == "swebench":
        for instance in ext.load_swebench(args.swebench_data, args.swebench_dataset, args.swebench_split):
            identifier = str(instance.get("instance_id"))
            if selectors and not any(identifier.startswith(s) or f"swebench/{identifier}".startswith(s) for s in selectors):
                continue
            tasks.append(Task("swebench", identifier, Path(args.swebench_data or ext.DATA_DIR / "swebench"), {
                "id": identifier, "title": f"{instance.get('repo')} {identifier}", "category": "swebench",
                "language": "python", "difficulty": instance.get("difficulty") or "-",
                "prompt": ext.swebench_prompt(instance), "time_budget_s": args.swebench_budget, "instance": instance}))
    else:
        root = Path(args.polyglot_dir or ext.DATA_DIR / "polyglot")
        for exercise in ext.load_polyglot(root, args.polyglot_language or None, args.allow_network):
            if selectors and not any(exercise.id.startswith(s) or exercise.slug.startswith(s) for s in selectors):
                continue
            tasks.append(Task("polyglot", exercise.id, exercise.path, {
                "id": exercise.id, "title": exercise.id, "category": f"polyglot_{exercise.language}",
                "language": exercise.language, "difficulty": "-", "prompt": ext.polyglot_prompt(exercise),
                "time_budget_s": DEFAULT_TIME_BUDGET_S, "exercise": exercise}))
    return tasks[:args.limit] if args.limit else tasks


def task_missing_toolchains(task: Task) -> list[str]:
    if task.suite == "polyglot":
        return ext.polyglot_missing_toolchain(task.spec["exercise"])
    if task.suite == "swebench":
        return [] if shutil.which("git") else ["git"]
    return missing_toolchains(task.spec) if task.suite in V2_FORMAT else []


def prepare_workdir(task: Task, work_dir: Path) -> dict[str, str]:
    """Copy of repo/ in work_dir (must not exist) with its git history; returns the snapshot of the files."""
    _copy_tree(task.path / "repo", work_dir)
    if task.suite in V2_FORMAT:
        build_history(task, work_dir)
    return snapshot_files(work_dir)
