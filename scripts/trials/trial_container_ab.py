"""
Trial cpu-container-ab (CPU lane, PC-3.1 reduced): the session container (sandbox.session_container) against
bubblewrap. The pre-registered pilot (eval/plans/pc3-session-container.yaml) needed the model on six v2 tasks for about
one hour; this reduced design keeps its six tasks, its image (localhost/carlegid-bench-python:3.12, built from
python:3.12-slim + pytest 8.3.4 by `plan_cpu_extra.py --prepare` when missing) and its thresholds, and replays WITHOUT
a model the commands an agent runs on each task (tests before, a script, the reference fix, tests after, the hidden
checks, a shell line) through the engine's own sandbox path, both arms back to back, 2 repetitions, the order
alternating (tests/integration/trials_live/test_live_container_ab.py). About 10 minutes, capped at 20.

The rule (the plan's thresholds, on commands instead of turns):
  lost         no task whose hidden checks pass in bubblewrap fails them in the container          (max_lost 0)
  share        at least 80 % of the container arm's commands ran in the container                 (min_container_runs)
  slowdown     the median paired per-session command time, the container's start left out, at most 15 % slower
  start        the container's start (its first command's extra time) at most 10 s, paid once a session
All four: "adopt" (sandbox.session_container on). Otherwise "keep_off", with the numbers.
What it cannot show: the model's behaviour in a container (a tool the image lacks), turn times with the model's own
time (commands are a small part of a turn: this rule is stricter than the plan's), other images or languages, Docker.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_common as common  # noqa: E402

TRIAL = "cpu-container-ab"
SWITCH = "sandbox.session_container"
TARGETS = ["tests/integration/trials_live/test_live_container_ab.py"]
REPETITIONS = 2
MAX_LOST, MIN_SHARE, MAX_SLOWDOWN, MAX_START_S = 0, 0.8, 0.15, 10.0


def _resolved(commands: list[dict]) -> bool:
    return any(row["step"] == "hidden" and row["code"] == 0 for row in commands)


def analyse(report: dict) -> dict:
    """The four numbers of the rule and the verdict ("adopt" / "keep_off" / "not_measured") with its reason."""
    sessions = report.get("sessions") or []
    pairs: dict[tuple[str, int], dict[str, list[dict]]] = {}
    for session in sessions:
        pairs.setdefault((session["task"], session["repetition"]), {})[session["arm"]] = session["commands"]
    complete = {key: arms for key, arms in pairs.items() if {"bubblewrap", "container"} <= set(arms)}
    if not complete:
        return {"verdict": "not_measured", "reason": "no complete pair of sessions (see the log)"}
    resolved = {arm: {task for (task, _), arms in complete.items() if _resolved(arms[arm])}
                for arm in ("bubblewrap", "container")}
    lost_tasks = sorted({task for (task, _), arms in complete.items()
                         if _resolved(arms["bubblewrap"]) and not _resolved(arms["container"])})
    container_rows = [row for arms in complete.values() for row in arms["container"]]
    inside = [row for row in container_rows if any(str(m).startswith("session-container") for m in row["mechanisms"])]
    share = len(inside) / len(container_rows) if container_rows else 0.0
    ratios, starts = [], []
    for arms in complete.values():
        bubble = sum(row["seconds"] for row in arms["bubblewrap"][1:])
        boxed = sum(row["seconds"] for row in arms["container"][1:])
        if bubble > 0:
            ratios.append(boxed / bubble)
        rest = [row["seconds"] for row in arms["container"][1:]]
        if rest:
            starts.append(max(0.0, arms["container"][0]["seconds"] - statistics.median(rest)))
    slowdown = statistics.median(ratios) - 1 if ratios else None
    start_s = statistics.median(starts) if starts else None
    numbers = {"pairs": len(complete), "resolved_bubblewrap": len(resolved["bubblewrap"]),
               "resolved_container": len(resolved["container"]), "lost": lost_tasks,
               "container_share": round(share, 3), "median_slowdown": None if slowdown is None else round(slowdown, 3),
               "median_start_s": None if start_s is None else round(start_s, 2),
               "median_bubblewrap_s": round(statistics.median(
                   sum(row["seconds"] for row in arms["bubblewrap"]) for arms in complete.values()), 2),
               "median_container_s": round(statistics.median(
                   sum(row["seconds"] for row in arms["container"]) for arms in complete.values()), 2)}
    failures = []
    if len(lost_tasks) > MAX_LOST:
        failures.append(f"tasks lost in the container: {', '.join(lost_tasks)}")
    if share < MIN_SHARE:
        failures.append(f"only {share:.0%} of the commands ran in the container (at least {MIN_SHARE:.0%})")
    if slowdown is None or slowdown > MAX_SLOWDOWN:
        failures.append(f"commands {slowdown:+.0%} slower than bubblewrap (at most +{MAX_SLOWDOWN:.0%})"
                        if slowdown is not None else "no command time to compare")
    if start_s is None or start_s > MAX_START_S:
        failures.append(f"the container's start {start_s} s (at most {MAX_START_S:g} s)")
    figure = (f"{numbers['resolved_container']}/{numbers['resolved_bubblewrap']} tasks resolved as in bubblewrap, "
              f"{share:.0%} of the commands in the container, median slowdown "
              f"{'n/a' if slowdown is None else f'{slowdown:+.0%}'} (start left out), start "
              f"{'n/a' if start_s is None else f'{start_s:.1f} s'} once a session, {len(complete)} pairs")
    if failures:
        return {**numbers, "verdict": "keep_off", "reason": "a loss: " + "; ".join(failures) + f" ({figure})"}
    return {**numbers, "verdict": "adopt", "reason": f"no loss and a gain (one container a session, isolation of "
                                                     f"the project only): {figure}"}


def verdicts(out: Path):
    def more(outcomes: dict) -> tuple[list, dict, list]:
        try:
            report = json.loads((out / "container_ab.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = {}
        found = analyse(report)
        evidence = f"{TRIAL}/container_ab.json"
        row = standins.verdict(SWITCH, TRIAL, found["verdict"], found["reason"], evidence)
        problems = [] if found["verdict"] != "not_measured" else [found["reason"]]
        return [row], {"ab": {key: value for key, value in found.items() if key not in ("reason",)}}, problems
    return more


def main(argv: list[str] | None = None) -> int:
    parser = standins.trial_parser(__doc__.split("\n\n")[0])
    parser.add_argument("--repetitions", type=int, default=REPETITIONS)
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    ok, missing = standins.image_present(standins.BENCH_IMAGE), standins.BENCH_IMAGE
    if not ok:
        common.write_facts(args.facts, "failed", {"missing": missing},
                           f"image missing: {missing} (plan_cpu_extra.py --prepare builds it; never here)")
        standins.write_verdicts(args.out, [standins.verdict(SWITCH, TRIAL, "not_measured",
                                                            f"the image {missing} is not here", "")])
        return 1
    payload = {"image": standins.BENCH_IMAGE, "report": str(args.out / "container_ab.json"),
               "repetitions": args.repetitions}
    return standins.run_trial(TRIAL, None, TARGETS, {}, args.facts, args.out, python=args.python, payload=payload,
                              more=verdicts(args.out), measured=(SWITCH,))


if __name__ == "__main__":
    sys.exit(main())
