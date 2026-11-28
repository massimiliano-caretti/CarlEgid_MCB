"""
The coding metrics of TODO.md's LAUNCH PLAN L3.3 / L3.4 from recorded bench runs (engine/maintenance/evaluation/
coding.py): offline, deterministic (seeded bootstrap), never runs a model.

    # print the table and, with --plan, the launch criterion (nothing written)
    python scripts/eval/coding_metrics.py --baseline lean --arm lean=20261113_005001 --arm full=20261113_011553
    # record a run of a pre-registered plan (data/results + eval/results), then publish it if it passes
    python scripts/eval/coding_metrics.py --plan l3-coding --arm carlegid=RUN --arm minimal=RUN --record --publish

An arm is CONDITION=RUN[,RUN...]: run ids under --runs-dir (default data/bench/runs) or run folders. Recording needs
the plan's conditions and baseline; publishing (docs/CLAIMS.md) happens only when the recorded result passes.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from engine.maintenance.evaluation import coding, ledger, plans, stats  # noqa: E402


def _arm(text: str, runs_dir: Path) -> tuple[str, list[Path]]:
    name, _, runs = text.partition("=")
    if not name or not runs:
        raise argparse.ArgumentTypeError(f"an arm is CONDITION=RUN[,RUN]: {text!r}")
    return name, [Path(item) if "/" in item else runs_dir / item for item in runs.split(",")]


def _pairs(items: list[str]) -> dict[str, str]:
    return dict(item.split("=", 1) for item in items)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--arm", action="append", default=[], required=True, help="CONDITION=RUN[,RUN]")
    parser.add_argument("--plan", default="", help="a pre-registered plan (eval/plans/<id>.yaml)")
    parser.add_argument("--baseline", default="", help="the baseline condition (default: the plan's)")
    parser.add_argument("--runs-dir", type=Path, default=ROOT / "data" / "bench" / "runs")
    parser.add_argument("--resamples", type=int, default=stats.DEFAULT_RESAMPLES)
    parser.add_argument("--seed", type=int, default=stats.DEFAULT_SEED)
    parser.add_argument("--record", action="store_true", help="record the result under --plan (the ledger)")
    parser.add_argument("--run", default="", help="the result's run id (default: the arms' run ids)")
    parser.add_argument("--model-digest", action="append", default=[], help="MODEL=DIGEST for a row without one")
    parser.add_argument("--publish", action="store_true", help="write the claim to docs/CLAIMS.md if it passes")
    parser.add_argument("--out", type=Path, help="also write the table (Markdown) to this file")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    args = parser.parse_args(argv)
    plan = plans.load(args.plan) if args.plan else None
    baseline = args.baseline or (plan or {}).get("baseline") or ""
    arms = {name: coding.load_arm(paths) for name, paths in (_arm(item, args.runs_dir) for item in args.arm)}
    confidence = float(plan["analysis"]["confidence"]) if plan else 0.95
    correction = plan["analysis"].get("correction", "holm") if plan else "holm"
    summary = coding.analyse(arms, baseline, confidence, correction, args.resamples, args.seed)
    verdict = coding.criterion(plan, summary) if plan else None
    text = coding.table(summary, plan["conditions"] if plan else list(arms))
    print(json.dumps(summary, indent=1) if args.json else text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    for problem in summary["problems"]:
        print(f"NOT COMPARABLE: {problem}")
    if verdict:
        print(f"\nCriterion of {plan['id']} ({verdict['subject']} vs {verdict['baseline']}): "
              f"{'PASSED' if verdict['passed'] else 'not passed'}")
        for check in verdict["checks"]:
            print(f"  {'ok ' if check['ok'] else 'NO '} {check['check']} {check['threshold']}: {check['value']}")
    if not args.record:
        return 0
    if not plan:
        parser.error("--record needs --plan")
    unknown = sorted(set(arms) - set(plan["conditions"]))
    if unknown or baseline != plan["baseline"]:
        parser.error(f"the arms must be conditions of {plan['id']} {plan['conditions']} with its baseline "
                     f"{plan['baseline']} (unknown: {unknown})")
    models = coding.models_of(arms) | _pairs(args.model_digest)
    if "unrecorded" in models.values():
        parser.error(f"a model without its digest (rule R4): {models}; give --model-digest MODEL=DIGEST")
    run = args.run or "-vs-".join("+".join(arm["runs"]) for arm in arms.values())
    rows = {name: arm["rows"] for name, arm in arms.items()}
    ledger.record(plan["id"], run, {"summary": summary, "criterion": verdict, "rows": rows},
                  {"summary": summary, "criterion": verdict}, models)
    print(f"recorded eval/results/{plan['id']}/{run}.json")
    if args.publish:
        try:
            coding.publish(plan["id"], run)
        except plans.PlanError as exc:
            print(exc)
            return 1
        print("published in docs/CLAIMS.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
