"""
Reused arms of coding_vs_openhands.py (docs/BENCH_OPENHANDS.md, "Reusing an arm"): an arm's per-task rows taken from
a recorded run instead of running it again, ONLY when every frozen identity of that arm matches exactly.

Every run records, per arm, its identity (arm_identity): the suite, the task ids in order and a digest of each task's
folder, the cap of each task, the starting context, the model and its digest, grading at the cap, a digest of the
grading files and of the arm's own driver files; OpenHands: the image id and tag, the tool name, the pause wait, the
container's settings and the frozen setup; CarlEgid: the commit (clean), every staging setting of the arm, the
harness profile, the lean switch, the extra models, a digest of the live local settings; and, measured at the start,
Ollama's version and the machine's fingerprint. A run reusing an arm (plan field reuse_arms, --reuse ARM=RECORD, the
private record data/results/<plan>/<run>.json of the run that measured it) computes the same identity and refuses on
the first difference, naming every differing field. A CarlEgid arm is never reused across different CarlEgid settings
(its settings and its commit are part of its identity). The reused arm is recorded with its source (plan, run, date,
commit, the record's digest) and the statement that it was not paired in time; McNemar still pairs it by task.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BENCH_DIR = ROOT / "scripts" / "bench"
for folder in (ROOT, BENCH_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import openhands_runs as oh  # noqa: E402
from coding_bench_tasks import load_tasks  # noqa: E402
from coding_staging_ab import COMMON  # noqa: E402
from coding_vs_openhands_plan import (  # noqa: E402
    DEFAULT_NUM_CTX, IMAGE, LEAN_ARM, MINIMAL_ARM, MODEL, OPENHANDS_ENV, STAGING_SETS, TOOL_NAME, plan_arm_sets,
    plan_arms, plan_extra_models, plan_num_ctx, plan_reuse, plan_suite)
from engine.maintenance.evaluation import ledger  # noqa: E402

# the hidden checks and how a working copy is graded at the cap: the same files grade every arm
GRADER_FILES = ("run_coding_bench.py", "coding_bench_grading.py", "coding_bench_tasks.py", "coding_bench_env.py",
                "coding_bench_results.py", "coding_bench_cli.py", "added_tests.py", "bench_hygiene.py",
                "bench_external.py", "cap_snapshot.py", "bench_run_record.py")
DRIVER_FILES = {"openhands": ("openhands_runs.py", "ollama_openai_proxy.py"),
                "minimal_loop": ("minimal_loop.py",),
                "carlegid": ("coding_bench_turns.py", "coding_bench_sdk.py", "live_chat_guard.py",
                             "coding_staging_ab.py")}
CACHES = {"__pycache__", ".pytest_cache"}               # written by a test run, not part of a task
LIVE_FIELDS = ("ollama_version", "hardware")          # measured at the start of a run, not by a dry run
NOT_PAIRED = ("not paired in time: this arm was not run in this run; its rows come from the recorded run named here, "
              "whose identity matched field by field; the comparison still pairs it with the other arms by task")


class ReuseRefused(ValueError):
    """An arm cannot be reused: the message names what differs."""


def kind(arm: str) -> str:
    return "openhands" if arm == "openhands" else MINIMAL_ARM if arm == MINIMAL_ARM else "carlegid"


def files_digest(names, folder: Path = BENCH_DIR) -> str:
    return ledger.digest_named((name, (folder / name).read_bytes()) for name in names)


def folder_digest(path: Path) -> str:
    """Every file of a task's folder (relative path and bytes, sorted; caches left out)."""
    sha = hashlib.sha256()
    for item in sorted(p for p in Path(path).rglob("*") if p.is_file() and p.suffix != ".pyc"
                       and not CACHES & set(p.relative_to(path).parts)):
        sha.update(item.relative_to(path).as_posix().encode())
        sha.update(item.read_bytes())
    return sha.hexdigest()[:16]


def live_config_digest(path: Path | None) -> str:
    """The live local settings the staging copy merges in (digest only: they can hold secrets)."""
    return ledger.digest_named([(path.name, path.read_bytes())]) if path is not None and path.is_file() else "none"


def arm_identity(plan: dict, arm: str, *, commit: str, local_config: str, task_digest=None,
                 live: dict | None = None) -> dict:
    """What the arm's rows depend on (JSON values, compared field by field). `live`: ollama_version and hardware,
    measured at the start of a run."""
    frozen, order = plan["frozen"], list(plan["stopping"]["task_order"])
    tasks = {task.id: task for task in load_tasks(plan_suite(plan), order)}
    budget, task_digest = frozen.get("budget_s"), task_digest or folder_digest
    found = {"arm": kind(arm), "suite": plan_suite(plan), "task_order": order,
             "task_digests": {task: task_digest(tasks[task].path) for task in order},
             "caps": {task: float(budget or tasks[task].time_budget_s) for task in order}, "budget_s": budget,
             "num_ctx": plan_num_ctx(plan), "model": MODEL, "model_digest": frozen["digests"]["model"],
             "grade_at_cap": True, "grader_digest": files_digest(GRADER_FILES),
             "driver_digest": files_digest(DRIVER_FILES[kind(arm)])}
    if arm == "openhands":
        found.update(image=frozen.get("openhands_image"), image_tag=IMAGE, tool_name=TOOL_NAME,
                     repo_digest=frozen.get("openhands_repo_digest"), pause_wait_s=oh.PAUSE_WAIT_S,
                     container_env=list(OPENHANDS_ENV), proxy_num_ctx=plan_num_ctx(plan) or DEFAULT_NUM_CTX,
                     setup=" ".join(str(frozen.get("openhands_setup") or "").split()))
    elif kind(arm) == "carlegid":
        found.update(commit=commit, sets=[*STAGING_SETS, *plan_arm_sets(plan)[arm]], harness_profile=list(COMMON),
                     lean_mode=("on" if arm == LEAN_ARM else "off") if LEAN_ARM in plan_arms(plan) else None,
                     keep_measures=frozen.get("keep_measures", True) is not False,
                     extra_models=plan_extra_models(plan), local_config=local_config)
    found.update(live or {})
    return json.loads(json.dumps(found))


def differences(mine: dict, source: dict, live: bool = True) -> list[str]:
    """Every field where the source's identity differs from this run's ([] = the same arm). This run's tasks may be
    the first of the source's (--max-tasks); a CarlEgid commit must be clean on both sides."""
    found = []
    order, theirs = mine.get("task_order") or [], source.get("task_order") or []
    if theirs[:len(order)] != order:
        found.append(f"task_order: this run {order}, the source {theirs}")
    for key in ("task_digests", "caps"):
        for task in order:
            if (mine.get(key) or {}).get(task) != (source.get(key) or {}).get(task):
                found.append(f"{key}[{task}]: this run {(mine.get(key) or {}).get(task)!r}, the source "
                             f"{(source.get(key) or {}).get(task)!r}")
    if mine.get("arm") == "carlegid":
        for side, value in (("this run", mine.get("commit")), ("the source", source.get("commit"))):
            if not value or str(value).endswith("-dirty"):
                found.append(f"commit: {side} {value!r} is not a clean commit")
    for key in sorted(set(mine) | set(source)):
        if key in ("task_order", "task_digests", "caps") or (key in LIVE_FIELDS and not live):
            continue
        if key in LIVE_FIELDS and (not mine.get(key) or not source.get(key)):
            found.append(f"{key}: not measured ({'this run' if not mine.get(key) else 'the source'})")
        elif mine.get(key) != source.get(key):
            found.append(f"{key}: this run {mine.get(key)!r}, the source {source.get(key)!r}")
    return found


def load_record(path: Path) -> dict:
    """A run's private record (data/results/<plan>/<run>.json): {provenance, data}."""
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReuseRefused(f"{path}: not a readable record ({exc})") from exc
    if not isinstance(record, dict) or "provenance" not in record or not isinstance(record.get("data"), dict):
        raise ReuseRefused(f"{path}: not a run's record (provenance and data)")
    return record


def reused_arm(plan: dict, arm: str, path: Path, mine: dict, live: bool = True) -> tuple[dict, dict, dict]:
    """(rows by task, the source's identity, the note recorded with the result) of `arm` from the record at `path`;
    ReuseRefused naming every difference."""
    record = load_record(path)
    data, origin = record["data"], record["provenance"]
    wanted = plan_reuse(plan).get(arm)
    if wanted and origin.get("plan") != wanted:
        raise ReuseRefused(f"{arm}: the plan reuses a run of {wanted}, the record is of {origin.get('plan')!r}")
    if arm in (data.get("reused_arms") or {}):
        raise ReuseRefused(f"{arm}: the source reused this arm itself ({data['reused_arms'][arm].get('source_run')}):"
                           " give the record of the run that measured it")
    source = (data.get("arm_identity") or {}).get(arm)
    if not isinstance(source, dict):
        raise ReuseRefused(f"{arm}: the source records no identity for this arm (recorded before reuse existed, or "
                           "no such arm): it is never reused")
    found = differences(mine, source, live)
    if found:
        raise ReuseRefused(f"{arm}: the source's identity differs: " + "; ".join(found))
    rows = (data.get("rows") or {}).get(arm) or {}
    missing = [task for task in mine["task_order"] if task not in rows]
    if missing:
        raise ReuseRefused(f"{arm}: the source has no row for {missing} (stopped or cut earlier): run those tasks "
                           "live, or fewer tasks (--max-tasks)")
    note = {"source_plan": origin.get("plan"), "source_run": Path(path).stem,
            "source_recorded_at": origin.get("recorded_at"), "source_commit": origin.get("commit"),
            "source_plan_digest": origin.get("plan_digest"),
            "record_digest": hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16],
            "fields_checked": sorted(source) if live else sorted(set(source) - set(LIVE_FIELDS)),
            "paired_in_time": False, "statement": NOT_PAIRED}
    return {task: rows[task] for task in mine["task_order"]}, source, note


def overlay(rows: dict[str, dict[str, dict]], reused: dict[str, dict[str, dict]], arms) -> dict[str, dict[str, dict]]:
    """The run's rows with each reused arm's rows put in, in the plan's order of arms."""
    return {arm: reused[arm] if arm in reused else rows.get(arm, {}) for arm in arms}


def parse_reuse(items: list[str]) -> dict[str, Path]:
    """--reuse ARM=RECORD (repeatable) -> {arm: record path}."""
    found = {}
    for item in items or []:
        arm, sep, path = item.partition("=")
        if not sep or not arm or not path:
            raise ReuseRefused(f"--reuse {item!r}: ARM=RECORD (the private record data/results/<plan>/<run>.json)")
        found[arm] = Path(path).expanduser()
    return found


def chosen(plan: dict, records: dict[str, Path], live_arms: list[str], dry_run: bool = False) -> dict[str, Path | None]:
    """The arms this run reuses -> their record: the plan's reuse_arms but those asked --live, plus every --reuse.
    Refused when a reused arm has no record (unless a dry run), or an arm is not a condition of the plan."""
    arms = plan_arms(plan)
    unknown = [arm for arm in (*records, *live_arms) if arm not in arms]
    if unknown:
        raise ReuseRefused(f"{unknown}: not conditions of the plan ({', '.join(arms)})")
    found = {arm: records.get(arm) for arm in plan_reuse(plan) if arm not in live_arms}
    found.update({arm: path for arm, path in records.items() if arm not in live_arms})
    if len(found) >= len(arms):
        raise ReuseRefused("every arm would be reused: at least one arm runs")
    absent = [arm for arm, path in found.items() if path is None]
    if absent and not dry_run:
        raise ReuseRefused(f"{absent}: the plan reuses them from {[plan_reuse(plan)[arm] for arm in absent]}: give "
                           "--reuse ARM=RECORD (that run's data/results/<plan>/<run>.json), or --live ARM to run it")
    return found
