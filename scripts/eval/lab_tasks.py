"""
The lab's task cases (LAB-1b, engine/agents/lab/task_cases.py, docs/LAB.md): prepared, run and graded with the coding
benchmark's own code (scripts/bench/coding_bench_tasks.py, coding_bench_grading.py: read, never changed here).

    python scripts/eval/lab_tasks.py --smoke [--json]      offline, no model: every untouched repository must FAIL
                                                           its hidden tests and every reference must PASS them
                                                           (22 min measured under load: 44 run, 4 skipped;
                                                           a task whose toolchain is missing here is listed
                                                           "skipped"); exit 0 ok, 1 a case wrong
    python scripts/eval/lab_tasks.py --write-split         writes eval/lab/task_split.json (the pre-registered split:
                                                           once, before any run; never rewrite a registered one)

run_task() is the A/B's task runner (scripts/eval/lab_ab.py --cases tasks): a fresh copy of the repository with its
git history, the request as a turn of the isolated engine on that folder (full access to the copy only; irreversible
actions refused as in every replay), then the hidden tests. Offline (no --live) the model is the REFERENCE AGENT: a
scripted model that writes the reference's files and stops (the plumbing, deterministic); --live uses the real model
(GPU: the owner's go). An unseen case's title, request and errors are never printed.
"""

from __future__ import annotations

import argparse
import json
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


def bench_task(case: dict):
    """The coding bench's Task of a task case."""
    from coding_bench_tasks import load_tasks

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


def grade(case: dict, task, work: Path, before: dict) -> dict:
    """{"passed", "output"}: the hidden tests (and regressions, protected files) by the bench's grader."""
    if case["suite"] == "v1":
        from coding_bench_grading import run_hidden_checks

        passed, output = run_hidden_checks(task.path, work)
        return {"passed": passed, "output": output}
    from coding_bench_grading import grade_any

    result = grade_any(task, work, before)
    return {"passed": bool(result.get("passed")), "output": str(result.get("output") or "")}


def prepared(task, work: Path) -> dict:
    from coding_bench_grading import prepare_task

    return prepare_task(task, work)


# --------------------------------------------------------------------------- #
# The offline smoke
# --------------------------------------------------------------------------- #

def smoke_case(case: dict) -> dict:
    """One case: its untouched repository fails, its reference passes (or why it was skipped)."""
    from engine.agents.lab import case_sets, task_cases

    row = {"case_id": case["id"], "set": case_sets.set_of(case), "title": case.get("title") or "",
           "untouched_fails": None, "reference_passes": None, "skipped": "", "error": ""}
    try:
        task = bench_task(case)
        lacking = missing(case, task)
        reference = task_cases.reference_of(ROOT, case["suite"], case["task"])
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
    from engine.agents.lab import task_cases

    overlay = task_cases.reference_of(ROOT, case["suite"], case["task"])
    files = [p for p in sorted(overlay.rglob("*")) if p.is_file() and p.name != ".deleted"
             and "__pycache__" not in p.parts] if overlay is not None else []
    repo = ROOT / task_cases.SUITES[case["suite"]] / case["task"] / "repo"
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


async def run_task(services, runner, case: dict, seed: int, live: bool = False) -> dict:
    """One seeded run of a task case on this engine: {"passed", "seconds", "error"} (never raises)."""
    from engine.agents.lab import scripted as sc
    from engine.agents.replay.permission_policy import SAME_AS_ORIGINAL
    from engine.agents.replay.replay_run import ReplayOptions, finish, prepare
    from engine.agents.replay.turn_source import ReplaySource

    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="carlegid-lab-task-") as folder:
        try:
            task = bench_task(case)
            work = Path(folder) / "work"
            before = prepared(task, work)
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
            record = await finish(services, runner, record, request, ReplaySource.from_dict(source), options, None)
            result = grade(case, task, work, before)
            return {"passed": result["passed"], "seconds": round(time.monotonic() - started, 2),
                    "error": "; ".join(record.get("errors") or [])[:300]}
        except Exception as exc:
            return {"passed": False, "seconds": round(time.monotonic() - started, 2),
                    "error": f"{type(exc).__name__}: {exc}"[:300]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--smoke", action="store_true", help="untouched fails, reference passes (offline)")
    parser.add_argument("--write-split", action="store_true", help="write eval/lab/task_split.json (once)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    from engine.agents.lab import task_cases

    if args.write_split:
        target = ROOT / task_cases.SPLIT_FILE
        if target.exists():
            print(f"{target} exists: a registered split is never rewritten", file=sys.stderr)
            return 1
        record = task_cases.split_record([c["id"] for c in task_cases.load(ROOT)])
        target.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        print(f"{target}: {record['counts']} digest {record['digest'][:16]}")
        return 0
    if not args.smoke:
        parser.error("--smoke or --write-split")
    report = smoke(task_cases.load(ROOT))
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
