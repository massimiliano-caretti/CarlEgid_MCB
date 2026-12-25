"""
The end-to-end check after a step replay (coding_step_replay.py): writes the plan of one short run of
coding_vs_openhands.py in which every setting that proved itself is on, against all four off, on the same whole tasks.

    python scripts/bench/coding_step_safety.py --from-run RUN        reads the replay's recorded verdicts
    python scripts/bench/coding_step_safety.py --settings D,P        the same, the settings named (P always joins)

It writes eval/plans/ca0-step-safety.yaml (never over an existing one), to be read and committed before its run. All of
it but the settings is fixed here, before the replay: the tasks, their order, the caps, the rule. Six tasks, one run per
arm: v2/02, where the safe mode's unproven patches were applied, and five the dev nights usually resolved, so that a
harm has something to break. It can show gross harm only: with six pairs even an interval at 0.95 excludes 0 only when
all six agree. Nothing here can show a win, and no harm seen is not "safe".
"""

from __future__ import annotations

import argparse
import copy
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engine.maintenance.evaluation import ledger, plans  # noqa: E402

PLAN_ID, REPLAY_ID, MODEL_PLAN = "ca0-step-safety", "ca0-step-replay", "ca0-four"
MAX_MINUTES = 96                       # 240 less the replay's 144
TASKS = ["05_agenda_tags", "08_split_utils_module", "02_report_dates",           # these three run "off" first
         "24_price_cache_ttl", "01_invoice_rounding", "15_perf_dedup"]           # these three run "on" first
FROM_RECORDS = ("P",)                  # decided without the replay (its plan, replay.not_run.P)


def proved(run: dict) -> list[str]:
    """The settings a recorded replay proved."""
    return [name for name, item in run["data"]["settings"].items() if item["verdict"] == "proved"]


def safety_plan(settings: list[str], base: dict, written: str) -> dict:
    """ca0-four's frozen facts and settings, with one pair of arms: all off, and `settings` on."""
    factors = base["design"]["factors"]
    names = [name for name in factors if name in {*settings, *FROM_RECORDS}]
    unknown = sorted(set(settings) - set(factors))
    if unknown:
        raise ValueError(f"unknown settings {unknown} (known: {sorted(factors)})")

    def sets(on: bool) -> list[str]:
        return [f"{item['key']}={item['on_value' if on and name in names else 'off_value']}"
                for name, item in factors.items()]
    plan = copy.deepcopy({key: base[key] for key in ("metrics", "sets", "frozen")})
    plan["frozen"]["carlegid_arms"] = {"carlegid_off": sets(False), "carlegid_on": sets(True)}
    plan["sets"]["tuning"] = "bench/suite_v2, the 19 development tasks"
    first = names[0]                   # the arms differ in `names` together: one factor stands for all of them
    return {
        "id": PLAN_ID, "item": f"CODE-SPEED / CODE-WASTE: {', '.join(names)} on together, end to end (harm only)",
        "fixed_at": written,
        "hypothesis": f"With {', '.join(factors[name]['key'] for name in names)} on together, whole tasks are not "
                      "grossly worse than with all four settings off.",
        **plan, "conditions": ["carlegid_off", "carlegid_on"], "baseline": "carlegid_off",
        "sample": {"n": len(TASKS), "rationale": "what is left of the owner's 4 hours after the replay; gross harm only"},
        "analysis": {"test": "factorial", "confidence": 0.95, "correction": "none"},
        "stopping": {"rule": "interval_excludes_zero", "looks": [len(TASKS)], "confidence_per_look": 0.95,
                     "blocks": [len(TASKS)], "max_minutes": MAX_MINUTES, "task_order": list(TASKS)},
        "design": {"kind": "fold_over", "factors": {first: {**factors[first], "metric": "seconds"}},
                   "blocks": [{"arms": ["carlegid_off", "carlegid_on"], "tasks": list(TASKS)}]},
        "thresholds": {"max_resolved_loss": 1 / len(TASKS), "max_false_done_rise": 1 / len(TASKS), "min_pairs": 6}}


HEADER = """# Written by scripts/bench/coding_step_safety.py from the verdicts of the step replay: {names} on together against all
# four settings off, whole tasks. The tasks, caps and rule were fixed with ca0-step-replay, before its run.
# It can show GROSS HARM only (six pairs: an interval excludes 0 only when all six agree). "candidate" or "not shown"
# here is no win and no proof of safety: next come a held-out run and the owner's word. The factor named in `design`
# stands for every setting that is on. NOT LAUNCHED: it runs only on the owner's word.
"""


def main(argv: list[str] | None = None) -> int:
    import yaml

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    given = parser.add_mutually_exclusive_group(required=True)
    given.add_argument("--from-run", default="", help="the replay's run id in the ledger")
    given.add_argument("--settings", default="", help="the settings that proved themselves, e.g. D,T")
    parser.add_argument("--folder", type=Path, default=plans.PLANS)
    args = parser.parse_args(argv)
    if args.from_run:
        run = next((item for item in ledger.runs(REPLAY_ID) if item["run"] == args.from_run), None)
        if run is None or not ledger.current(run, plans.load(REPLAY_ID)):
            print(f"refused: no run {args.from_run!r} recorded under {REPLAY_ID} as it is now", file=sys.stderr)
            return 2
        settings = proved(run)
    else:
        settings = [name.strip() for name in args.settings.split(",") if name.strip()]
    path = args.folder / f"{PLAN_ID}.yaml"
    if path.exists():
        print(f"refused: {path} exists", file=sys.stderr)
        return 2
    plan = safety_plan(settings, plans.load(MODEL_PLAN), datetime.now().astimezone().isoformat(timespec="seconds"))
    path.write_text(HEADER.format(names=", ".join(plan["item"].split(": ")[1].split(" on ")[0].split(", ")))
                    + yaml.safe_dump(plan, sort_keys=False, width=110), encoding="utf-8")
    print(f"written {path}: read it, commit it, then coding_vs_openhands.py --plan {PLAN_ID} --dry-run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
