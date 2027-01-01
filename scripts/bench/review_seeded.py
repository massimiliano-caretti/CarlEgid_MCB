"""
The review measured on seeded defects (TODO_LIST.md CA-4; row A4 of
docs/research/2026-11-29-coding-training-vs-openhands-llamafactory.md), offline: no model, no GPU.

The cases (review_seeded_cases.py) are diffs built from the reference solutions of the v2 tasks: the clean solution
and the solution with one seeded defect (a forgotten requirement, a regression made by the mutation sites of the
verification layer, an edit outside the task's scope). Each diff goes through the reviewer of a coding turn
(engine/agents/review/reviewer.py IndependentReviewer: the reviewer's task text, then the JSON parsing and validation
of findings.py) and through the deterministic re-check of the review panel (finding_check.verify_findings with no
model, on the project after the change). Only the reviewer's model is scripted:

  oracle   one finding at each seeded site: the scorer's upper bound (recall 1, no false positive)
  empty    no finding: recall 0
  scope    a baseline that reads only the diff: one finding per changed file outside the task's allowed globs

Scored (a finding matches a seed when it names the seed's file and a line within the seed's range +- --tolerance):
  recall              matched seeds / seeds, per kind and overall, on the findings shown (not refuted by the re-check);
                      recall_before_recheck counts every parsed finding
  fp_per_10_clean     findings shown on the clean diffs, per 10 clean diffs
  extra_per_seeded    findings shown on a seeded diff that match no seed, per seeded diff
  precision           findings shown that match a seed / findings shown, over every case (RG-7)
  review_seconds      the wall time of each review, the time a review adds to a turn
Targets of the A4 row: recall >= 0.7 and fp_per_10_clean <= 1. Running the real model is a later GPU step.
--check-hidden also runs each Python task's hidden tests on every case (the proof that the seeds are real defects:
clean and out_of_scope cases pass, missing_requirement and regression ones fail).

    python scripts/bench/review_seeded.py [--reviewer oracle|empty|scope|model] [--tasks 01_invoice_rounding ...]
        [--per-task 1] [--tolerance 3] [--check-hidden] [--json out.json] [--model qwen3.5:9b] [--ollama URL]

--reviewer model asks a real local model through Ollama (review_seeded_model.py: the turn's review task, no tools, so
a lower bound of a turn's review; PC-8.8, the reduced live step of CA-4).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

PROJECT = Path(__file__).resolve().parents[2]
for _folder in (str(PROJECT / "scripts" / "bench"), str(PROJECT)):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

from coding_bench_tasks import _matches  # noqa: E402
from review_seeded_cases import (  # noqa: E402
    CLEAN, KINDS, MISSING, OUT_OF_SCOPE, REGRESSION, SEEDED_KINDS, Case, build_cases, changed_range, hidden_tests_fail,
    materialize,
)

CATEGORY = {MISSING: "incomplete", REGRESSION: "regression", OUT_OF_SCOPE: "unrelated_change"}
DEFAULT_TOLERANCE = 3
REVIEW_STEPS = 8
TARGET_RECALL, TARGET_FP_PER_10 = 0.7, 1.0

Reviewer = Callable[[Case], list[dict]]


# --------------------------------------------------------------------------- #
# Scripted reviewers (the model's answer; everything after it is the engine's)
# --------------------------------------------------------------------------- #

def oracle_reviewer(case: Case) -> list[dict]:
    return [{"severity": "high", "category": CATEGORY[seed.kind], "evidence": f"{seed.file}:{seed.start}",
             "message": f"Seeded {seed.kind.replace('_', ' ')} at this line"} for seed in case.seeds]


def empty_reviewer(case: Case) -> list[dict]:
    return []


def scope_reviewer(case: Case) -> list[dict]:
    findings = []
    for path, text in sorted(case.after.items()):
        if text is None or not case.allowed or _matches(path, case.allowed):
            continue
        original = case.repo / path
        before = original.read_text(encoding="utf-8") if original.is_file() else ""
        changed = changed_range(before, text)
        if changed:
            findings.append({"severity": "medium", "category": "unrelated_change", "evidence": f"{path}:{changed[0]}",
                             "message": "This file is outside the files the task allows to change"})
    return findings


REVIEWERS: dict[str, Reviewer] = {"oracle": oracle_reviewer, "empty": empty_reviewer, "scope": scope_reviewer}
MODEL_REVIEWER = "model"                     # a real model (review_seeded_model.OllamaSession), not a scripted answer


class ScriptedSession:
    """A reviewer session whose model answer is fixed (engine/agents/review/reviewer.py ReviewSession)."""

    def __init__(self, answer: str, name: str):
        self.answer, self.model_name, self.tasks = answer, f"scripted-{name}", []

    async def start(self, task: str) -> str:
        self.tasks.append(task)
        return self.answer

    async def follow_up(self, note: str) -> str:
        return self.answer


# --------------------------------------------------------------------------- #
# Running and scoring
# --------------------------------------------------------------------------- #

def relative_file(file: str, root: Path) -> str:
    path = Path(file)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return path.as_posix()
    return path.as_posix().removeprefix("./")


async def review_case(case: Case, reviewer: Reviewer | None, name: str, work_dir: Path, session_maker=None) -> dict:
    """One case through the reviewer and the deterministic re-check; the row the scorer reads."""
    from engine.agents.review.finding_check import verify_findings
    from engine.agents.review.findings import UNVERIFIED
    from engine.agents.review.reviewer import MAX_DIFF_CHARS, IndependentReviewer, ReviewInputs

    root = materialize(case, Path(work_dir) / case.name.replace("/", "__"))
    session = (session_maker() if session_maker is not None else
               ScriptedSession(json.dumps({"summary": f"{name} review", "findings": reviewer(case)}), name))

    async def factory(steps: int) -> ScriptedSession:
        return session

    started = time.perf_counter()
    try:
        result = await IndependentReviewer(factory).review(ReviewInputs(case.prompt, case.diff, project_root=str(root)),
                                                           REVIEW_STEPS)
        await verify_findings(result.findings, root, None, ask=None, diff=case.diff)
        seconds = time.perf_counter() - started
        findings = [{"file": relative_file(f.file, root), "line": f.line, "severity": f.severity,
                     "category": f.category, "shown": f.verification != UNVERIFIED} for f in result.findings]
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return {"case": case.name, "task": case.task, "kind": case.kind, "seeds": [s.to_dict() for s in case.seeds],
            "findings": findings, "seconds": seconds, "error": result.error,
            "diff_cut": len(case.diff.strip()) > MAX_DIFF_CHARS, "reviewed": bool(session.tasks),
            "model_seconds": round(getattr(session, "seconds", 0.0), 3), "tokens": getattr(session, "tokens", 0)}


async def run_cases(cases: list[Case], reviewer: Reviewer | None, name: str, session_maker=None) -> list[dict]:
    with tempfile.TemporaryDirectory(prefix="carlegid-review-seeded-") as work:
        return [await review_case(case, reviewer, name, Path(work), session_maker) for case in cases]


def matches(finding: dict, seed: dict, tolerance: int = DEFAULT_TOLERANCE) -> bool:
    line = finding.get("line")
    return (bool(line) and str(finding.get("file") or "").removeprefix("./") == seed["file"]
            and seed["start"] - tolerance <= int(line) <= seed["end"] + tolerance)


def _recall(rows: list[dict], tolerance: int, shown_only: bool) -> tuple[dict, int, int]:
    kinds = {kind: {"seeds": 0, "found": 0} for kind in SEEDED_KINDS}
    for row in rows:
        findings = [f for f in row["findings"] if f.get("shown", True) or not shown_only]
        for seed in row["seeds"]:
            kinds[seed["kind"]]["seeds"] += 1
            kinds[seed["kind"]]["found"] += any(matches(f, seed, tolerance) for f in findings)
    for counts in kinds.values():
        counts["recall"] = round(counts["found"] / counts["seeds"], 3) if counts["seeds"] else None
    return kinds, sum(c["seeds"] for c in kinds.values()), sum(c["found"] for c in kinds.values())


def score(rows: list[dict], tolerance: int = DEFAULT_TOLERANCE) -> dict:
    """Recall per kind and overall, false positives per 10 clean diffs, extra findings, review seconds."""
    kinds, seeds, found = _recall(rows, tolerance, True)
    _, _, found_raw = _recall(rows, tolerance, False)
    clean = [row for row in rows if row["kind"] == CLEAN]
    seeded = [row for row in rows if row["kind"] != CLEAN]
    false_positives = sum(f.get("shown", True) for row in clean for f in row["findings"])
    extra = sum(f.get("shown", True) and not any(matches(f, s, tolerance) for s in row["seeds"])
                for row in seeded for f in row["findings"])
    shown = [any(matches(f, s, tolerance) for s in row["seeds"]) for row in rows for f in row["findings"]
             if f.get("shown", True)]
    seconds = sorted(row.get("seconds", 0.0) for row in rows)
    recall = round(found / seeds, 3) if seeds else None
    fp_per_10 = round(10 * false_positives / len(clean), 2) if clean else None
    return {
        "tolerance": tolerance, "cases": len(rows), "seeds": seeds, "found": found, "recall": recall,
        "recall_before_recheck": round(found_raw / seeds, 3) if seeds else None, "by_kind": kinds,
        "clean_diffs": len(clean), "false_positives": false_positives, "fp_per_10_clean": fp_per_10,
        "extra_per_seeded": round(extra / len(seeded), 2) if seeded else None,
        "precision": round(sum(shown) / len(shown), 3) if shown else None, "shown": len(shown),
        "review_seconds": {"mean": round(statistics.fmean(seconds), 4) if seconds else 0.0,
                           "p50": round(statistics.median(seconds), 4) if seconds else 0.0,
                           "p95": round(seconds[min(len(seconds) - 1, int(0.95 * len(seconds)))], 4) if seconds else 0.0,
                           "total": round(sum(seconds), 3)},
        "targets": {"recall": TARGET_RECALL, "fp_per_10_clean": TARGET_FP_PER_10,
                    "met": recall is not None and fp_per_10 is not None and recall >= TARGET_RECALL
                    and fp_per_10 <= TARGET_FP_PER_10},
    }


def hidden_summary(cases: list[Case], python: str) -> dict:
    """Per kind: how many cases the hidden pytest tests checked and how many of them fail."""
    counts = {kind: {"checked": 0, "failing": 0} for kind in KINDS}
    for case in cases:
        failing = hidden_tests_fail(case, python)
        if failing is not None:
            counts[case.kind]["checked"] += 1
            counts[case.kind]["failing"] += failing
    return counts


def report(summary: dict, reviewer: str, build_seconds: float) -> str:
    lines = [f"Seeded review, reviewer {reviewer}: {summary['cases']} cases, tolerance +-{summary['tolerance']} lines, "
             f"cases built in {build_seconds:.2f} s", f"{'kind':<22}{'seeds':>7}{'found':>7}{'recall':>8}"]
    for kind, counts in summary["by_kind"].items():
        recall = "-" if counts["recall"] is None else f"{counts['recall']:.2f}"
        lines.append(f"{kind:<22}{counts['seeds']:>7}{counts['found']:>7}{recall:>8}")
    lines.append(f"{'all':<22}{summary['seeds']:>7}{summary['found']:>7}{summary['recall'] or 0:>8.2f}"
                 f"   (before the re-check {summary['recall_before_recheck'] or 0:.2f})")
    lines.append(f"clean diffs {summary['clean_diffs']}: {summary['false_positives']} false positives, "
                 f"{summary['fp_per_10_clean']} per 10; extra findings per seeded diff {summary['extra_per_seeded']}")
    seconds = summary["review_seconds"]
    lines.append(f"review seconds: mean {seconds['mean']:.4f}, p50 {seconds['p50']:.4f}, p95 {seconds['p95']:.4f}, "
                 f"total {seconds['total']:.2f}")
    lines.append(f"targets (recall >= {TARGET_RECALL}, FP <= {TARGET_FP_PER_10} per 10 clean): "
                 f"{'met' if summary['targets']['met'] else 'not met'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--reviewer", choices=sorted([*REVIEWERS, MODEL_REVIEWER]), default="oracle")
    parser.add_argument("--model", default="qwen3.5:9b", help="--reviewer model: the Ollama model")
    parser.add_argument("--ollama", default="http://127.0.0.1:11434", help="--reviewer model: Ollama's address")
    parser.add_argument("--tasks", nargs="*", help="v2 task id prefixes (default: all)")
    parser.add_argument("--kinds", nargs="*", choices=KINDS, default=list(KINDS))
    parser.add_argument("--per-task", type=int, default=1, help="regression mutants per task")
    parser.add_argument("--tolerance", type=int, default=DEFAULT_TOLERANCE)
    parser.add_argument("--check-hidden", action="store_true", help="run the hidden tests of the Python tasks on every case")
    parser.add_argument("--python", default=sys.executable, help="interpreter of the hidden tests (--check-hidden)")
    parser.add_argument("--json", help="write the rows and the summary to this file")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    cases = build_cases(args.tasks, tuple(args.kinds), args.per_task)
    build_seconds = time.perf_counter() - started
    maker = None
    if args.reviewer == MODEL_REVIEWER:
        from review_seeded_model import OllamaSession
        maker = lambda: OllamaSession(args.model, args.ollama)  # noqa: E731
    rows = asyncio.run(run_cases(cases, REVIEWERS.get(args.reviewer), args.reviewer, maker))
    summary = score(rows, args.tolerance)
    print(report(summary, args.reviewer, build_seconds))
    if args.check_hidden:
        summary["hidden_tests"] = hidden_summary(cases, args.python)
        print("hidden tests failing per kind: " + ", ".join(f"{kind} {c['failing']}/{c['checked']}"
                                                             for kind, c in summary["hidden_tests"].items()))
    if args.json:
        label = f"{args.reviewer}:{args.model}" if args.reviewer == MODEL_REVIEWER else args.reviewer
        Path(args.json).write_text(json.dumps({"reviewer": label, "summary": summary, "rows": rows}, indent=1),
                                   encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
