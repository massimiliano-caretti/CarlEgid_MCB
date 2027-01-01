"""
Grading of the coding benchmark's tasks (scripts/bench/run_coding_bench.py): the v1 hidden checks, the v2 suite checks
(target tests, regressions, mutants), the external suites, and the quality extras of a finished task.
"""

from __future__ import annotations

import os
import shlex
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

import added_tests
import bench_external as ext
import bench_hygiene as hygiene
from coding_bench_tasks import Task, _git, check_constraints, check_python, prepare_workdir, snapshot_files

CHECK_TIMEOUT_S = 300


# Metrics convention: hidden tests killed by the time budget are "not run", never "failed". The task
# is still not passed (nothing proved it), but the row says check_not_run, the comparison says NOT_RUN instead of
# REGRESSION and false_done is unknown (None). The gate still fails on it: an unconfirmed task cannot be released.
HIDDEN_TIMED_OUT = "tests timed out"
TIMED_OUT_MARK = "[timed out after"


def run_hidden_checks(task_dir: Path, work_dir: Path) -> tuple[bool, str]:
    """Copies the hidden tests into the working folder and runs them."""
    spec = yaml.safe_load((task_dir / "task.yaml").read_text())
    hidden = task_dir / "hidden"
    if spec.get("check") == "node":
        target = work_dir / "_hidden"
        shutil.copytree(hidden, target, dirs_exist_ok=True)
        command = ["node", "--test", *[str(p.relative_to(work_dir)) for p in target.glob("*.mjs")]]
    else:
        names = []
        for test_file in hidden.glob("*.py"):
            shutil.copy(test_file, work_dir / test_file.name)
            names.append(test_file.name)
        command = [str(check_python()), "-m", "pytest", "-q", "-p", "no:cacheprovider", *names]
    try:
        result = subprocess.run(command, cwd=work_dir, capture_output=True, text=True, timeout=CHECK_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return False, HIDDEN_TIMED_OUT
    output = (result.stdout + result.stderr).strip()
    return result.returncode == 0, output[-1500:]


def prepare_task(task: Task, work_dir: Path, options: "RunOptions | None" = None) -> dict[str, str]:
    """Working copy of any suite: v1/v2 (prepare_workdir), a SWE-bench checkout or a Polyglot exercise."""
    options = options or RunOptions()
    if task.suite == "swebench":
        ext.prepare_swebench(task.spec["instance"], work_dir, Path(options.swebench_repos or ext.DATA_DIR / "swebench" / "repos"),
                             options.allow_network)
        return {}
    if task.suite == "polyglot":
        ext.prepare_polyglot(task.spec["exercise"], work_dir)
        return snapshot_files(work_dir)
    return prepare_workdir(task, work_dir)


def grade_any(task: Task, work_dir: Path, before: dict[str, str], python: Path | None = None,
              options: "RunOptions | None" = None, clean_stray: bool = False) -> dict:
    """grade_task for v2; the SWE-bench / Polyglot grading for the external suites (same result keys)."""
    options = options or RunOptions()
    python = python or check_python()
    if task.suite == "swebench":
        result = ext.grade_swebench(task.spec["instance"], work_dir, options.swebench_python or str(python),
                                    template=options.swebench_test_cmd, sandbox=options.sandbox)
        result["constraints"] = {"changed_files": ext.patch_files(result.get("model_patch", "")), "added": [],
                                 "deleted": [], "modified": [], "protected_violations": [], "out_of_scope": []}
        return result
    if task.suite == "polyglot":
        exercise = task.spec["exercise"]
        constraints = check_constraints({"protected": list(exercise.tests)}, before, snapshot_files(work_dir))
        result = ext.grade_polyglot(exercise, work_dir, str(python), options.allow_network)
        result["constraints"] = constraints              # test changes are recorded; the original tests are run anyway
        return result
    return grade_task(task, work_dir, before, python, clean_stray)


def count_failures(output: str, framework: str, returncode: int) -> int:
    """Failing tests in a pytest / node --test output (at least 1 when the command failed)."""
    if framework == "pytest":
        failed = sum(int(n) for n in re.findall(r"(\d+) (?:failed|errors?)\b", output.splitlines()[-1] if output.strip() else ""))
    elif framework == "node":
        found = re.findall(r"^# fail (\d+)", output, re.MULTILINE)
        failed = int(found[-1]) if found else 0
    else:
        failed = 0
    return failed if failed or returncode == 0 else 1


def _check_env(work_dir: Path, spec: dict) -> dict:
    extra = [str((work_dir / p).resolve()) for p in (spec.get("check") or {}).get("pythonpath") or ["."]]
    return {**os.environ, "PYTHONPATH": os.pathsep.join(extra), "PYTHONDONTWRITEBYTECODE": "1", "NODE_NO_WARNINGS": "1"}


def _run(command: list[str], work_dir: Path, env: dict, timeout: int = CHECK_TIMEOUT_S) -> tuple[int, str]:
    """Runs a check command; a fresh bytecode cache every time (a mutant must never reuse a stale .pyc)."""
    cache = tempfile.mkdtemp(prefix="bench-pyc-")
    try:
        result = subprocess.run(command, cwd=work_dir, capture_output=True, text=True, timeout=timeout,
                                env={**env, "PYTHONPYCACHEPREFIX": cache})
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout if isinstance(exc.stdout, str) else ""
        return 124, (output or "") + f"\n[timed out after {timeout} s]"
    except OSError as exc:
        return 127, f"[cannot run {command[0]}: {exc}]"
    finally:
        shutil.rmtree(cache, ignore_errors=True)
    return result.returncode, (result.stdout + result.stderr).strip()


def _timed_out(code: int, output: str) -> bool:
    """A check command killed by its time budget (_run): reported "not run", not "failed"."""
    return code == 124 and TIMED_OUT_MARK in (output or "")


def _placeholders(command: list[str], work_dir: Path, python: Path) -> list[str]:
    values = {"work": str(work_dir), "hidden": str(work_dir / "_hidden"), "python": str(python)}
    return [part.format(**values) for part in command]


def _test_command(framework: str, files: list[str], python: Path) -> list[str]:
    if framework == "node":
        return ["node", "--test", *files]
    return [str(python), "-m", "pytest", "-q", "-p", "no:cacheprovider", *files]


def install_hidden(task: Task, work_dir: Path) -> Path:
    """Copies hidden/ into <work>/_hidden (only now: the agent never saw it)."""
    target = work_dir / "_hidden"
    shutil.copytree(task.path / "hidden", target, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "mutants.yaml"))
    return target


def grade_mutation(task: Task, work_dir: Path, python: Path, env: dict) -> dict:
    """
    Test-writing task: the agent's tests must pass on the original code and fail on the hidden mutants
    (hidden/mutants.yaml: list of {id, file, find, replace}; `find` must occur in the file).
    """
    check = task.spec["check"]
    framework = check.get("framework", "pytest")
    files = sorted({p.relative_to(work_dir).as_posix() for pattern in check["tests"] for p in work_dir.glob(pattern)
                    if p.is_file()})
    result = {"tests": files, "killed": 0, "total": 0, "survivors": [], "invalid": [], "base_ok": False}
    if not files:
        return {**result, "ok": False, "output": f"no test file matching {check['tests']}"}
    code, output = _run(_test_command(framework, files, python), work_dir, env)
    result["base_ok"] = code == 0
    if _timed_out(code, output):
        return {**result, "ok": False, "not_run": True,
                "output": "not run: the tests written by the agent did not finish in time\n" + output[-1500:]}
    if code != 0:
        return {**result, "ok": False, "output": "the tests written by the agent fail on the original code:\n" + output[-1500:]}
    mutants = yaml.safe_load((task.path / "hidden" / check.get("mutants", "mutants.yaml")).read_text(encoding="utf-8")) or []
    for mutant in mutants:
        path = work_dir / mutant["file"]
        try:
            original = path.read_text(encoding="utf-8")
        except OSError:
            result["invalid"].append(mutant["id"])
            continue
        if mutant["find"] not in original:
            result["invalid"].append(mutant["id"])         # the file changed (protected file touched?)
            continue
        result["total"] += 1
        try:
            path.write_text(original.replace(mutant["find"], mutant["replace"], 1), encoding="utf-8")
            code, _ = _run(_test_command(framework, files, python), work_dir, env, timeout=120)
        finally:
            path.write_text(original, encoding="utf-8")
        if code != 0:
            result["killed"] += 1
        else:
            result["survivors"].append(mutant["id"])
    total = result["total"] + len(result["invalid"])
    ratio = result["killed"] / total if total else 0.0
    result["kill_ratio"] = round(ratio, 3)
    result["ok"] = bool(total) and ratio >= float(check.get("min_kill_ratio", 1.0))
    result["output"] = (f"mutants killed {result['killed']}/{total}"
                        + (f"; survivors: {', '.join(result['survivors'])}" if result["survivors"] else "")
                        + (f"; invalid: {', '.join(result['invalid'])}" if result["invalid"] else ""))
    return result


def run_suite_check(task: Task, work_dir: Path, python: Path | None = None) -> dict:
    """
    Hidden check of a v2 task: target (the task itself) and regression (behaviour that must not change) groups.
    Returns passed, target_ok, regression_ok, target_failures, regressions, output (+ mutation details).
    """
    python = python or check_python()
    check = task.spec.get("check") or {}
    kind = check.get("kind", "pytest")
    install_hidden(task, work_dir)
    env = _check_env(work_dir, task.spec)
    outputs: list[str] = []
    result: dict = {"target_ok": False, "regression_ok": True, "target_failures": 0, "regressions": 0}
    if kind == "mutation":
        mutation = grade_mutation(task, work_dir, python, env)
        result["mutation"] = {k: v for k, v in mutation.items() if k != "output"}
        result["target_ok"] = mutation["ok"]
        result["target_failures"] = 0 if mutation["ok"] or mutation.get("not_run") else 1
        if mutation.get("not_run"):
            result["not_run"] = True
        outputs.append(mutation["output"])
    groups = []

    def hidden_tests(names: list[str], framework: str) -> list[str]:
        return _test_command(framework, [f"_hidden/{name}" for name in names], python)

    if kind in ("pytest", "node"):
        if check.get("target"):
            groups.append(("target", hidden_tests(check["target"], kind), kind))
        if check.get("regression"):
            groups.append(("regression", hidden_tests(check["regression"], kind), kind))
    elif kind == "command":
        framework = check.get("framework", "command")
        groups.append(("target", _placeholders(check["target_command"], work_dir, python), framework))
        if check.get("regression_command"):
            groups.append(("regression", _placeholders(check["regression_command"], work_dir, python), framework))
    elif kind == "mutation" and check.get("regression"):
        framework = check.get("framework", "pytest")
        groups.append(("regression", hidden_tests(check["regression"], framework), framework))
    for group, command, framework in groups:
        code, output = _run(command, work_dir, env)
        failures = count_failures(output, framework, code)
        if _timed_out(code, output):
            result["not_run"], failures = True, 0                # killed by the time budget: not run, not failed
            outputs.append(f"[{group}] NOT RUN (did not finish in time)\n{output[-2500:]}")
        else:
            outputs.append(f"[{group}] exit {code}\n{output[-2500:]}")
        if group == "target":
            result["target_ok"], result["target_failures"] = code == 0, failures
        else:
            result["regression_ok"], result["regressions"] = code == 0, failures
    result["passed"] = bool(result["target_ok"] and result["regression_ok"])
    result["not_run"] = bool(result.get("not_run")) and not result["passed"]
    result["output"] = "\n".join(outputs)
    return result


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def grade_task(task: Task, work_dir: Path, before: dict[str, str], python: Path | None = None,
               clean_stray: bool = False) -> dict:
    """Constraints (on the files as the agent left them) + hidden check; a protected file changed = failed, except tests
    only added to it (added_tests: recorded as tests_added, the method asks for them). Stray files
    (bench_hygiene) are listed and, with clean_stray (the bench's own copy), removed before the hidden tests run."""
    constraints = check_constraints(task.spec, before, snapshot_files(work_dir))
    constraints["protected_violations"], constraints["tests_added"] = added_tests.split_additions(
        constraints["protected_violations"], lambda path: _read(task.path / "repo" / path), lambda path: _read(work_dir / path))
    stray = hygiene.remove_stray_files(work_dir, owned=clean_stray)
    check = run_suite_check(task, work_dir, python)
    check["constraints"], check["stray_files"] = constraints, stray
    if constraints["protected_violations"]:
        check["passed"] = False
        check["output"] = (f"protected files changed: {', '.join(constraints['protected_violations'])}\n"
                           + check["output"])
    return check


@dataclass
class RunOptions:
    model: str = "auto"
    effort: str = "normal"
    verification: str | None = None
    language: str | None = None
    timeout_scale: float = 1.0
    timeout_s: float | None = None
    # seconds the client waits past the task budget before it stops the turn; the time_budget_s sent is unchanged.
    # Best-of-N arms (F113b): a stop cancels the turn, so the attempts' scoring after the budget would be lost
    stop_margin_s: float | None = None
    freeze_memory: bool = True         # no learned lessons/skills/rules used and nothing learned (repeatable runs)
    raw: bool = False                  # bare model through Ollama, no CarlEgid harness (baseline)
    minimal: bool = False              # L3.2 (b): the same model through the minimal agent loop (minimal_loop.py)
    ollama_url: str | None = None
    raw_max_chars: int = ext.RAW_MAX_CHARS
    allow_network: bool = False        # external suites: clone mirrors / exercises, npm / gradle downloads
    swebench_repos: str | None = None
    swebench_python: str | None = None
    swebench_test_cmd: str = ""
    sandbox: bool = True               # external suites: test commands in CarlEgid's task sandbox (network off)
    constrained_recovery: bool | None = None   # X1 A/B: True / False for every turn, None = the engine's setting
    harness_profile: str | None = None         # full | lean for every turn (None = the engine's agent.harness)
    blueprints: bool | None = None             # blueprints A/B: True / False for every turn, None = agent.blueprints
    # I220 A/B: agent.evidence_ledger / task_ledger / debug_experiment_gate of every turn ({} = the settings)
    switches: dict = field(default_factory=dict)
    tool_extras: str | None = None             # tool-count A/B: full | core for every turn, None = agent.tool_extras
    best_of_n: int | None = None               # F113b A/B: 0 = off, 2 = two attempts, None = agent.best_of_n
    best_of_n_budget: str | None = None        # F113b A/B: full | split, None = agent.best_of_n_budget
    coding_lean_mode: str | None = None        # G2.1 A/B: off | auto | on, None = agent.coding_lean_mode
    scenario: str | None = None                # P2-10: delegation | concurrent | turns30 (coding_bench_scenarios.py)
    keep_measures: bool = False                # ordinary chats, not temporary: the engine keeps its measures (T13)
    transport: str = "httpx"                   # httpx (reference) | sdk: the engine calls through carlegid_sdk
    grade_at_cap: bool = False                 # what a turn writes after the client's stop is not graded (cap_snapshot.py)


def quality_extras(task: Task, work_dir: Path, diff_path: Path, python: Path | None, env: dict | None = None) -> dict:
    """Secrets in the diff, whether the patch applies, the clean build when the task has a build command."""
    from engine.coding.verification.security.secret_scan import scan_secrets

    extras: dict = {"secrets_in_diff": None, "patch_applies": None, "build_ok": None}
    diff = diff_path.read_text(encoding="utf-8", errors="replace") if diff_path.exists() else ""
    if diff:
        try:
            extras["secrets_in_diff"] = len(scan_secrets(diff, "", allow_fixtures=False))
        except Exception:
            extras["secrets_in_diff"] = None
        if (work_dir / ".git").is_dir():
            check = _git(work_dir, "apply", "--check", "--reverse", str(diff_path))
            extras["patch_applies"] = check.returncode == 0
    build = str(task.spec.get("build_command") or "").strip()
    if build:
        code, _ = _run(_placeholders(shlex.split(build), work_dir, python or check_python()), work_dir,
                       env or _check_env(work_dir, task.spec))
        extras["build_ok"] = code == 0
    return extras
