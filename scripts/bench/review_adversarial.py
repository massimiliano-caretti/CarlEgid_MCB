"""
The adversarial vote of the review measured on CA-4's seeded cases (TODO_LIST.md RG-7; plan
eval/plans/rg7-adversarial-review.yaml). Two paired arms on the SAME first pass of the reviewer:

  single       the reviewer's findings after the deterministic re-check (review_seeded.py: the review as it is)
  adversarial  the same findings, then each given to N verifiers asked to refute it
               (engine/agents/review/adversarial.py vote_findings and verifier_task, the engine's own code)

Both arms are scored by review_seeded.score (recall, false positives per 10 clean diffs, extra findings, precision).
RG-7 is met when the adversarial arm's precision is higher and its recall is not lower.

Reviewers: review_seeded's oracle / empty / scope, noisy (the oracle plus one decoy finding on a changed line of
every case: a false positive the verifiers should refute), model (a local model through Ollama, no tools).
Verifiers: oracle (upholds exactly the findings on a seed), agree (upholds all), contrarian (refutes all): scripted,
each verdict flipped with probability --verifier-error (seeded) to see what the majority buys; model (Ollama, no
tools, the verifier's role in the task, a seed per verifier).

    python scripts/bench/review_adversarial.py [--reviewer noisy] [--verifier oracle] [--verifiers 3]
        [--verifier-error 0.2] [--width 1] [--tasks 01 07 ...] [--per-task 1] [--json out.json]
        [--model qwen3.5:9b] [--ollama URL]

Scripted runs need no model and no GPU (they check the harness). The model runs (--reviewer model / --verifier
model) are the plan's measurement: they wait for the owner's go and run inside the GPU lock.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
for _folder in (str(PROJECT / "scripts" / "bench"), str(PROJECT)):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import review_seeded as seeded  # noqa: E402
from review_seeded_cases import Case, build_cases, materialize  # noqa: E402

SINGLE, ADVERSARIAL = "single", "adversarial"
VERIFIERS = ("oracle", "agree", "contrarian", "model")
VERIFIER_OPTIONS = {"temperature": 0.2, "top_p": 0.9}        # the engine's reviewer sampling (reviewer.REVIEW_OPTIONS)


# --------------------------------------------------------------------------- #
# Scripted answers
# --------------------------------------------------------------------------- #

def decoy(case: Case, tolerance: int = seeded.DEFAULT_TOLERANCE) -> dict | None:
    """A finding on a changed file's line far from every seed (a false positive), None when no such line."""
    for path, text in sorted(case.after.items()):
        if not text:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip() or any(seed.file == path and seed.start - tolerance - 1 <= number <= seed.end
                                       + tolerance + 1 for seed in case.seeds):
                continue
            return {"severity": "medium", "category": "correctness", "evidence": f"{path}:{number}",
                    "message": "This line may misbehave on unusual input"}
    return None


def noisy_reviewer(case: Case) -> list[dict]:
    extra = decoy(case)
    return seeded.oracle_reviewer(case) + ([extra] if extra else [])


REVIEWERS = {**seeded.REVIEWERS, "noisy": noisy_reviewer}


class Scripted:
    """A verifier session with a fixed answer."""

    def __init__(self, stands: bool):
        self.stands = stands

    async def start(self, task: str) -> str:
        if self.stands:
            return json.dumps({"verdict": "stands", "failure_scenario": "the seeded defect", "severity": "high"})
        return json.dumps({"verdict": "refuted", "reason": "scripted"})


def scripted_factory(kind: str, case: Case, root: Path, error: float, seed: int):
    """factory(finding, index) of a scripted verifier: the truth from the case's seeds, flipped with p = error."""
    seeds = [s.to_dict() for s in case.seeds]

    async def factory(finding, index: int) -> Scripted:
        row = {"file": seeded.relative_file(finding.file, root), "line": finding.line}
        truth = {"oracle": any(seeded.matches(row, s) for s in seeds), "agree": True, "contrarian": False}[kind]
        flip = random.Random(f"{seed}:{case.name}:{finding.evidence}:{index}").random() < error
        return Scripted(truth != flip)
    return factory


def model_factory(model: str, ollama: str):
    from engine.agents.review.adversarial import VERIFIER_ROLE
    from review_seeded_model import OllamaSession

    class Verifier(OllamaSession):
        async def start(self, task: str) -> str:
            return await super().start(f"{VERIFIER_ROLE}\n\n{task}")

    async def factory(finding, index: int):
        return Verifier(model, ollama, options={**VERIFIER_OPTIONS, "seed": 1000 + index})
    return factory


# --------------------------------------------------------------------------- #
# One case, both arms
# --------------------------------------------------------------------------- #

def finding_rows(findings: list, root: Path) -> list[dict]:
    from engine.agents.review.findings import UNVERIFIED

    return [{"file": seeded.relative_file(f.file, root), "line": f.line, "severity": f.severity,
             "category": f.category, "shown": f.verification != UNVERIFIED, "votes": dict(f.votes),
             "failure_scenario": f.failure_scenario} for f in findings]


async def review_pair(case: Case, reviewer, name: str, work_dir: Path, args, session_maker=None) -> dict:
    """The case through the reviewer and the re-check once, then the vote on a copy: the two arms' rows."""
    from engine.agents.review.adversarial import verifier_task, vote_findings
    from engine.agents.review.finding_check import verify_findings
    from engine.agents.review.reviewer import IndependentReviewer, ReviewInputs

    root = materialize(case, Path(work_dir) / case.name.replace("/", "__"))
    session = (session_maker() if session_maker is not None else
               seeded.ScriptedSession(json.dumps({"summary": name, "findings": reviewer(case)}), name))

    async def factory(steps: int):
        return session

    try:
        started = time.perf_counter()
        result = await IndependentReviewer(factory).review(ReviewInputs(case.prompt, case.diff, project_root=str(root)),
                                                           seeded.REVIEW_STEPS)
        await verify_findings(result.findings, root, None, ask=None, diff=case.diff)
        review_seconds = time.perf_counter() - started
        voted = copy.deepcopy(result.findings)
        verifier = (model_factory(args.model, args.ollama) if args.verifier == "model"
                    else scripted_factory(args.verifier, case, root, args.verifier_error, args.seed))
        stats = await vote_findings(voted, verifier, lambda f: verifier_task(f, root, case.diff, case.prompt),
                                    args.verifiers, args.width)
        rows = {SINGLE: finding_rows(result.findings, root), ADVERSARIAL: finding_rows(voted, root)}
    finally:
        shutil.rmtree(root, ignore_errors=True)
    base = {"case": case.name, "task": case.task, "kind": case.kind, "seeds": [s.to_dict() for s in case.seeds],
            "error": result.error}
    return {SINGLE: {**base, "findings": rows[SINGLE], "seconds": review_seconds},
            ADVERSARIAL: {**base, "findings": rows[ADVERSARIAL], "seconds": review_seconds + stats["seconds"]},
            "vote": stats}


async def run_pairs(cases: list[Case], reviewer, name: str, args, session_maker=None) -> list[dict]:
    with tempfile.TemporaryDirectory(prefix="carlegid-review-adversarial-") as work:
        return [await review_pair(case, reviewer, name, Path(work), args, session_maker) for case in cases]


def compare(pairs: list[dict], tolerance: int = seeded.DEFAULT_TOLERANCE) -> dict:
    """Both arms scored, the verifier calls counted, and RG-7's verdict: precision up, recall not down."""
    single = seeded.score([pair[SINGLE] for pair in pairs], tolerance)
    adversarial = seeded.score([pair[ADVERSARIAL] for pair in pairs], tolerance)
    calls = sum(pair["vote"]["calls"] for pair in pairs)
    precision_up = (adversarial["precision"] or 0) > (single["precision"] or 0)
    recall_kept = (adversarial["recall"] or 0) >= (single["recall"] or 0)
    return {SINGLE: single, ADVERSARIAL: adversarial,
            "votes": {"findings": sum(pair["vote"]["voted"] for pair in pairs), "calls": calls,
                      "skipped": sum(pair["vote"]["skipped"] for pair in pairs),
                      "refuted": sum(pair["vote"]["refuted"] for pair in pairs),
                      "seconds": round(sum(pair["vote"]["seconds"] for pair in pairs), 3)},
            "verdict": {"precision_up": precision_up, "recall_kept": recall_kept, "met": precision_up and recall_kept}}


def report(summary: dict, args) -> str:
    lines = [f"Adversarial review on seeded cases: reviewer {args.reviewer}, verifier {args.verifier} x "
             f"{args.verifiers} (error {args.verifier_error}), {summary[SINGLE]['cases']} cases",
             f"{'arm':<13}{'precision':>10}{'recall':>8}{'FP/10 clean':>13}{'extra/seeded':>14}{'shown':>7}"]
    for arm in (SINGLE, ADVERSARIAL):
        row = summary[arm]
        lines.append(f"{arm:<13}{row['precision'] if row['precision'] is not None else '-':>10}"
                     f"{row['recall'] if row['recall'] is not None else '-':>8}{row['fp_per_10_clean']:>13}"
                     f"{row['extra_per_seeded']:>14}{row['shown']:>7}")
    votes, verdict = summary["votes"], summary["verdict"]
    lines.append(f"verifier calls {votes['calls']} ({votes['skipped']} skipped after a majority) on "
                 f"{votes['findings']} findings, {votes['refuted']} refuted, {votes['seconds']} s")
    lines.append(f"RG-7: precision {'up' if verdict['precision_up'] else 'NOT up'}, recall "
                 f"{'kept' if verdict['recall_kept'] else 'LOWER'}: {'met' if verdict['met'] else 'not met'}")
    return "\n".join(lines)


def parser() -> argparse.ArgumentParser:
    parse = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parse.add_argument("--reviewer", choices=sorted([*REVIEWERS, seeded.MODEL_REVIEWER]), default="noisy")
    parse.add_argument("--verifier", choices=VERIFIERS, default="oracle")
    parse.add_argument("--verifiers", type=int, default=3, help="N verifiers per finding (normal effort: 3)")
    parse.add_argument("--verifier-error", type=float, default=0.0, help="scripted verifiers: p of a flipped verdict")
    parse.add_argument("--width", type=int, default=1, help="verifier calls at once (1 = queued, as on one GPU)")
    parse.add_argument("--seed", type=int, default=7)
    parse.add_argument("--model", default="qwen3.5:9b")
    parse.add_argument("--ollama", default="http://127.0.0.1:11434")
    parse.add_argument("--tasks", nargs="*", help="v2 task id prefixes (default: all)")
    parse.add_argument("--per-task", type=int, default=1)
    parse.add_argument("--tolerance", type=int, default=seeded.DEFAULT_TOLERANCE)
    parse.add_argument("--json", help="write both arms' rows and the summary to this file")
    return parse


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    cases = build_cases(args.tasks, per_task=args.per_task)
    maker = None
    if args.reviewer == seeded.MODEL_REVIEWER:
        from review_seeded_model import OllamaSession
        maker = lambda: OllamaSession(args.model, args.ollama)  # noqa: E731
    pairs = asyncio.run(run_pairs(cases, REVIEWERS.get(args.reviewer), args.reviewer, args, maker))
    summary = compare(pairs, args.tolerance)
    print(report(summary, args))
    if args.json:
        Path(args.json).write_text(json.dumps({"reviewer": args.reviewer, "verifier": args.verifier,
                                               "verifiers": args.verifiers, "model": args.model, "summary": summary,
                                               "pairs": pairs}, indent=1), encoding="utf-8")
    return 0 if summary["verdict"]["met"] else 1


if __name__ == "__main__":
    sys.exit(main())
