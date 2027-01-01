"""
The lab's task cases (LAB-1b, engine/agents/lab/task_cases.py, docs/LAB.md): prepared, run and graded with the coding
benchmark's own code (scripts/bench/coding_bench_tasks.py, coding_bench_grading.py: read, never changed here).

    python scripts/eval/lab_tasks.py --smoke [--json]      offline, no model: every untouched repository must FAIL
                                                           its hidden tests and every reference must PASS them
                                                           (22 min measured under load: 44 run, 4 skipped;
                                                           a task whose toolchain is missing here is listed
                                                           "skipped"); exit 0 ok, 1 a case wrong
    python scripts/eval/lab_tasks.py --smoke --suite pairs  the same for LRN-R's 30 pair tasks only (their
                                                           conventions too: a reference must keep every one)
    python scripts/eval/lab_tasks.py --write-split         writes eval/lab/task_split.json (the pre-registered split,
                                                           before any run of a case): adds the cases it lacks, a
                                                           registered case never moves

run_task() is the A/B's task runner (scripts/eval/lab_ab.py --cases tasks): a fresh copy of the repository with its
git history, the request as a turn of the isolated engine on that folder (full access to the copy only; irreversible
actions refused as in every replay), then the hidden tests. Offline (no --live) the model is the REFERENCE AGENT: a
scripted model that writes the reference's files and stops (the plumbing, deterministic); --live uses the real model
(GPU: the owner's go). An unseen case's title, request and errors are never printed. A pair's two tasks (LRN-R) run
in the same folder path for a seed, so the arm's engine meets the second as the same project after the first.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

UNTOUCHED, REFERENCE = "untouched", "reference"
# v2-format task folders that are NOT lab task cases (task_cases.discover never lists them, the split never holds
# them): RSN-M2's method-ranker pilot problems (scripts/eval/reasoning_pilot.py), run with this runner and grader
EXTRA_SUITES = {"rsn": "eval/reasoning/pilot"}
STOP_GRACE_S = 30.0                     # run_task with a cap: how long the stopped turn may take to finish writing


def task_folder(case: dict) -> Path:
    """The task's folder (the lab's suites, or an EXTRA_SUITES one)."""
    from engine.agents.lab import task_cases

    return ROOT / (EXTRA_SUITES.get(case["suite"]) or task_cases.SUITES[case["suite"]]) / case["task"]


def reference_folder(case: dict) -> Path | None:
    """The reference solution's overlay (None without one)."""
    from engine.agents.lab import task_cases

    if case["suite"] in EXTRA_SUITES:
        found = task_folder(case) / "solution"
        return found if found.is_dir() else None
    return task_cases.reference_of(ROOT, case["suite"], case["task"])


def bench_task(case: dict):
    """The coding bench's Task of a task case (a pair's task, or an EXTRA_SUITES one, is a v2-format task kept
    outside bench/)."""
    from coding_bench_tasks import Task, load_tasks

    if case["suite"] == "pairs" or case["suite"] in EXTRA_SUITES:
        import yaml

        path = task_folder(case)
        return Task("v2", case["task"], path, yaml.safe_load((path / "task.yaml").read_text(encoding="utf-8")) or {})

    found = [t for t in load_tasks(case["suite"], [case["task"]]) if t.id == case["task"]]
    if not found:
        raise LookupError(f"no task {case['suite']}/{case['task']}")
    return found[0]


def missing(case: dict, task) -> list[str]:
    """The toolchains this computer lacks for the case (git, node, go, cargo...)."""
    from coding_bench_tasks import task_missing_toolchains

    lacking = list(task_missing_toolchains(task)) + ([] if shutil.which("git") else ["git"])
    if case["suite"] == "v1" and task.spec.get("check") == "node" and not shutil.which("node"):
        lacking.append("node")
    return sorted(set(lacking))


def apply_overlay(overlay: Path, work: Path) -> list[str]:
    """The reference's files written over the working copy (.deleted lists paths removed); the paths written."""
    written = []
    deleted = overlay / ".deleted"
    for name in deleted.read_text().split() if deleted.is_file() else []:
        target = work / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    for source in sorted(overlay.rglob("*")):
        if source.is_file() and source.name != ".deleted" and "__pycache__" not in source.parts:
            target = work / source.relative_to(overlay)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            written.append(str(source.relative_to(overlay)))
    return written


def _glob(pattern: str):
    """A path glob as a regex: ** spans folders, * stays inside one."""
    import re

    out, index = "", 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out, index = out + "(?:.*/)?", index + 3
        elif pattern[index] == "*":
            out, index = out + "[^/]*", index + 1
        else:
            out, index = out + re.escape(pattern[index]), index + 1
    return re.compile(out + r"\Z")


def convention_problems(conventions: list[dict], work: Path) -> list[str]:
    """LRN-R: the project's conventions a solution broke ("path: why"); each rule is a glob of the files it covers,
    a pattern they never contain (must_not, multi-line) and the files it skips."""
    import re

    problems = []
    for rule in conventions or []:
        pattern, matcher = re.compile(rule["must_not"], re.M), _glob(rule["glob"])
        for path in sorted(work.rglob("*")):
            relative = path.relative_to(work).as_posix()
            if (path.is_file() and matcher.match(relative) and relative not in (rule.get("skip") or [])
                    and not relative.startswith(("_hidden/", ".git/")) and "__pycache__" not in relative
                    and pattern.search(path.read_text(encoding="utf-8", errors="replace"))):
                problems.append(f"{relative}: {rule.get('why') or rule['must_not']}")
    return problems


def grade(case: dict, task, work: Path, before: dict) -> dict:
    """{"passed", "output"}: the hidden tests (and regressions, protected files) by the bench's grader; a pair's task
    also by its conventions (a broken one fails it: "conventions" lists them)."""
    if case["suite"] == "v1":
        from coding_bench_grading import run_hidden_checks

        passed, output = run_hidden_checks(task.path, work)
        return {"passed": passed, "output": output}
    from coding_bench_grading import grade_any

    result = grade_any(task, work, before)
    graded = {"passed": bool(result.get("passed")), "output": str(result.get("output") or "")}
    if case.get("conventions"):
        graded["conventions"] = convention_problems(case["conventions"], work)
        if graded["conventions"]:
            graded["passed"] = False
            graded["output"] = "conventions broken: " + "; ".join(graded["conventions"]) + "\n" + graded["output"]
    return graded


def prepared(task, work: Path) -> dict:
    from coding_bench_grading import prepare_task

    return prepare_task(task, work)


# --------------------------------------------------------------------------- #
# The offline smoke
# --------------------------------------------------------------------------- #

def smoke_case(case: dict) -> dict:
    """One case: its untouched repository fails, its reference passes (or why it was skipped)."""
    from engine.agents.lab import case_sets

    row = {"case_id": case["id"], "set": case_sets.set_of(case), "title": case.get("title") or "",
           "untouched_fails": None, "reference_passes": None, "skipped": "", "error": ""}
    try:
        task = bench_task(case)
        lacking = missing(case, task)
        reference = reference_folder(case)
        if lacking or reference is None:
            row["skipped"] = f"missing toolchain: {', '.join(lacking)}" if lacking else "no reference solution"
            return case_sets.redacted(row)
        with tempfile.TemporaryDirectory(prefix="carlegid-lab-task-") as folder:
            for side, key, wanted in ((UNTOUCHED, "untouched_fails", False), (REFERENCE, "reference_passes", True)):
                work = Path(folder) / side
                before = prepared(task, work)
                if side == REFERENCE:
                    apply_overlay(reference, work)
                result = grade(case, task, work, before)
                row[key] = result["passed"] is wanted
                if not row[key]:
                    row["error"] = f"{side}: {result['output'][-300:]}"
    except Exception as exc:                          # one broken case never hides the others
        row["error"] = f"{type(exc).__name__}: {exc}"[:300]
    return case_sets.redacted(row)


def smoke(cases: list[dict]) -> dict:
    started = time.monotonic()
    rows = [smoke_case(c) for c in cases]
    ran = [r for r in rows if not r["skipped"]]
    wrong = [r["case_id"] for r in ran if not (r["untouched_fails"] and r["reference_passes"])]
    return {"cases": len(rows), "ran": len(ran), "skipped": len(rows) - len(ran), "wrong": wrong, "ok": not wrong,
            "seconds": round(time.monotonic() - started, 1), "rows": rows}


# --------------------------------------------------------------------------- #
# The A/B's task runner
# --------------------------------------------------------------------------- #

def reference_script(case: dict) -> list[dict]:
    """The reference agent's script: the files it replaces read first (write_file overwrites only a file read in the
    chat), one write_file per reference file, then a short answer. A reference that deletes files (.deleted) is
    written but not deleted: those cases fail with this agent (the plumbing check only)."""
    overlay = reference_folder(case)
    files = [p for p in sorted(overlay.rglob("*")) if p.is_file() and p.name != ".deleted"
             and "__pycache__" not in p.parts] if overlay is not None else []
    repo = task_folder(case) / "repo"
    names = [str(p.relative_to(overlay)) for p in files]
    reads = [{"name": "read_file", "arguments": {"path": name}} for name in names if (repo / name).is_file()]
    writes = [{"name": "write_file", "arguments": {"path": name, "content": p.read_text(encoding="utf-8")}}
              for name, p in zip(names, files)]
    return [*([{"content": "", "tool_calls": reads}] if reads else []), {"content": "", "tool_calls": writes},
            {"content": "Done: the change is written."}]


class ReferenceModel:
    """The reference agent as the isolated engine's model: it answers from what the conversation already holds, so a
    side call of the turn (an analysis, a check) never makes it skip a step: the reads until a read is in the
    messages, then the writes until a write is, then the answer."""

    def __init__(self, script: list[dict]):
        self.steps = [step for step in script if step.get("tool_calls")]
        self.answer = script[-1]

    def __call__(self, model, messages, tools=None, think=None, options=None, **kwargs):
        from engine.agents.lab import scripted as sc

        called = {call.get("function", {}).get("name") for message in messages or []
                  if message.get("role") == "assistant" for call in message.get("tool_calls") or []}
        step = next((s for s in self.steps if s["tool_calls"][0]["name"] not in called), self.answer)

        async def stream():
            yield sc.chunk(step)
        return stream()


@contextlib.contextmanager
def _work_folder(case: dict, seed: int):
    """A fresh temporary folder; a pair's two tasks get the SAME path for a seed (the second encounter: lessons and
    project memory are kept per project folder by the arm's engine, which lives through both tasks)."""
    pair = (case.get("pair") or {}).get("id")
    if not pair:
        with tempfile.TemporaryDirectory(prefix="carlegid-lab-task-") as folder:
            yield folder
        return
    folder = Path(tempfile.gettempdir()) / f"carlegid-lab-pair-{os.getpid()}-{pair}-s{seed}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        yield str(folder)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


PROJECT_MEMORY = ".carlegid"            # agent.project_memory's folder, inside the project


def carry_project_memory(case: dict, work: Path, seed: int, *, save: bool) -> None:
    """A pair's project memory crosses from its first task to its second (the repository is copied fresh, the
    project's own .carlegid/ folder would be lost): saved after step 1, put back before step 2 and then dropped."""
    pair = case.get("pair") or {}
    if not pair.get("id"):
        return
    kept = Path(tempfile.gettempdir()) / f"carlegid-lab-pair-{os.getpid()}-{pair['id']}-s{seed}-memory"
    if save and pair.get("step") == 1:
        shutil.rmtree(kept, ignore_errors=True)
        if (work / PROJECT_MEMORY).is_dir():
            shutil.copytree(work / PROJECT_MEMORY, kept)
    elif not save and pair.get("step") == 2:
        if kept.is_dir():
            shutil.copytree(kept, work / PROJECT_MEMORY, dirs_exist_ok=True)
        shutil.rmtree(kept, ignore_errors=True)


async def capped(services, runner, record: dict, turn, cap_s: float | None, work: Path) -> tuple[dict, bool]:
    """The replay's turn within cap_s seconds (None: no cap): (its record, whether the cap stopped it). At the cap
    the working copy is kept as it is (scripts/bench/cap_snapshot.py), the turn is stopped (at most STOP_GRACE_S
    to finish writing) and whatever it wrote after the cap is put back: only the work done within the cap is
    graded, the same rule for every arm."""
    if not cap_s:
        return await turn, False
    import asyncio

    from cap_snapshot import CapSnapshot

    try:
        return await asyncio.wait_for(turn, cap_s), False
    except (TimeoutError, asyncio.TimeoutError):
        snapshot = CapSnapshot(work, work.parent / f".cap-{work.name}")
        snapshot.take()
        await runner.stop_and_wait(record["conversation_id"], STOP_GRACE_S)
        after_cap = snapshot.restore()
        errors = [*(record.get("errors") or []), f"stopped at the {cap_s:g} s cap"
                  + (f" ({len(after_cap)} file(s) written after it put back)" if after_cap else "")]
        return {**record, "errors": errors}, True


async def run_task(services, runner, case: dict, seed: int, live: bool = False, cap_s: float | None = None) -> dict:
    """One seeded run of a task case on this engine: {"passed", "seconds", "error", "capped"} (never raises). With
    cap_s the turn is stopped at that many seconds and graded as it was then (capped())."""
    from engine.agents.lab import scripted as sc
    from engine.agents.replay.permission_policy import SAME_AS_ORIGINAL
    from engine.agents.replay.replay_run import ReplayOptions, finish, prepare
    from engine.agents.replay.turn_source import ReplaySource

    started = time.monotonic()
    with _work_folder(case, seed) as folder:
        try:
            task = bench_task(case)
            work = Path(folder) / "work"
            before = prepared(task, work)
            carry_project_memory(case, work, seed, save=False)
            source = {**(case.get("source") or {}), "chat": {"code_folder": str(work)}, "title": case["id"]}
            source["options"] = {**(source.get("options") or {}), "seed": seed}
            if not live:
                script = reference_script(case)
                sc.install(services, script)
                services.ollama.chat_stream = ReferenceModel(script)
                source.update(model=sc.SCRIPTED_MODEL,
                              allowed=sc.allowed_signatures({"script": script}))
            options = ReplayOptions(policy=SAME_AS_ORIGINAL, allow_irreversible=False, judge=False)
            record, request = prepare(services, runner, ReplaySource.from_dict(source), {}, options,
                                      case_id=case["id"], user_id=None)
            services.permissions.set_full_access(record["conversation_id"], True)     # the temporary copy only
            record, stopped = await capped(services, runner, record, finish(
                services, runner, record, request, ReplaySource.from_dict(source), options, None), cap_s, work)
            result = grade(case, task, work, before)
            carry_project_memory(case, work, seed, save=True)
            seconds = round(time.monotonic() - started, 2)
            return {"passed": result["passed"], "seconds": seconds, "error": "; ".join(record.get("errors") or [])[:300],
                    "capped": stopped,
                    "record": run_record(services, case, seed, record, result["passed"], seconds, live)}
        except Exception as exc:
            return {"passed": False, "seconds": round(time.monotonic() - started, 2),
                    "error": f"{type(exc).__name__}: {exc}"[:300]}


def run_record(services, case: dict, seed: int, record: dict, passed: bool, seconds: float, live: bool) -> dict | None:
    """The run's line for the user's lab files (engine/agents/reasoning/experience/sources.py), None when it cannot
    be read (a record is a help: never a reason to fail the task)."""
    try:
        from engine.agents.reasoning.experience import sources
        from engine.agents.runs.task_store import TaskStore

        store = TaskStore(services.database)
        run = store.latest_run(record["conversation_id"])
        if run is None:
            return None
        return sources.run_record(case, seed, run, store.state(run["id"]), store.events(run["id"]), passed=passed,
                                  seconds=seconds, model=str(run.get("model") or ""), live=live)
    except Exception:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--smoke", action="store_true", help="untouched fails, reference passes (offline)")
    parser.add_argument("--write-split", action="store_true", help="write eval/lab/task_split.json (once)")
    parser.add_argument("--suite", nargs="*", default=None, help="only these suites (v2, micro, v1, pairs)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    from engine.agents.lab import task_cases

    if args.write_split:
        target = ROOT / task_cases.SPLIT_FILE
        registered = task_cases.read_split(ROOT).get("cases") or {}
        if registered and task_cases.check(ROOT):
            print(f"{target}: {task_cases.check(ROOT)}", file=sys.stderr)
            return 1
        record = task_cases.split_record([c["id"] for c in task_cases.load(ROOT)], registered)
        if record["cases"] == registered:
            print(f"{target}: every case is registered already (a registered case never moves)")
            return 0
        target.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        print(f"{target}: {len(record['cases']) - len(registered)} case(s) added, the {len(registered)} registered "
              f"kept; {record['counts']} digest {record['digest'][:16]}")
        return 0
    if not args.smoke:
        parser.error("--smoke or --write-split")
    report = smoke([c for c in task_cases.load(ROOT) if not args.suite or c["suite"] in args.suite])
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(f"Task smoke {'OK' if report['ok'] else 'WRONG'}: {report['ran']} of {report['cases']} task cases ran "
              f"({report['skipped']} skipped) in {report['seconds']} s")
        for row in report["rows"]:
            if row["skipped"] or row["case_id"] in report["wrong"]:
                why = row["skipped"] or row["error"] or "wrong"
                print(f"  {'skipped' if row['skipped'] else 'WRONG'} {row['case_id']} ({row['set']}): {why}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
