"""
Trial cpu-switch-checks (CPU lane): three default-off switches whose effect needs no model, measured off and on in
the engine's own code (in-process, no engine started) by tests/integration/trials_live/test_live_switches.py, then
judged here. About 1 minute, capped at 5.

  interface.notify_interrupted_turns   adopt when, on, every interrupted TURN gets exactly one notice in its own chat,
                                       a cut job none, a start with nothing cut none; and off sends none
  python.drop_elsewhere                adopt when, on, the two Python-only tools leave ONLY the clearly foreign
                                       projects (JavaScript, Rust), Python / mixed / new projects keep them, it saves
                                       schema bytes; and off drops nothing
  agent.verified_results_retry_exec    adopt when, on, flaky tests (fail once, then pass) are recovered that off loses,
                                       a broken test costs exactly ONE extra run (never more), read-only tools are still
                                       refused and a coding turn is unchanged; the extra run's seconds are written

What it cannot show: how often real chats are interrupted or hit a flaky test, whether a notice is welcome on a phone,
the model's own reaction to fewer tools. Those are behaviour of real use; the rules above judge only the mechanism.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_common as common  # noqa: E402
import trial_rule  # noqa: E402

TRIAL = "cpu-switch-checks"
TARGETS = ["tests/integration/trials_live/test_live_switches.py"]
NOTIFY = "interface.notify_interrupted_turns"
DROP = "python.drop_elsewhere"
RETRY = "agent.verified_results_retry_exec"
SWITCHES = (NOTIFY, DROP, RETRY)
FOREIGN = ("javascript", "rust")
KEPT = ("python", "mixed", "new")


def judge_notify(report: dict) -> tuple[str, str]:
    off, on = report.get("off") or {}, report.get("on") or {}
    if not off or not on:
        return "not_measured", "no measurement"
    figure = (f"on: {on['notifications']} notices for {on['interrupted_turns']} interrupted turns and "
              f"{on['interrupted_jobs']} job, {on['notifications_when_nothing_was_cut']} when nothing was cut; "
              f"off: {off['notifications']}")
    good = (on["notifications"] == on["interrupted_turns"]
            and sorted(on["notified_chats"]) == sorted(on["turn_chats"])
            and on["notifications_when_nothing_was_cut"] == 0
            and off["notifications"] == 0 and off["notifications_when_nothing_was_cut"] == 0)
    return trial_rule.decide(both=good, figure=(
        "one notice per interrupted turn in its own chat, none for jobs" if good else
        "a loss: notices do not match the interrupted turns") + f" ({figure})")


def judge_drop(report: dict) -> tuple[str, str]:
    off, on = report.get("off") or {}, report.get("on") or {}
    if not off or not on or any(shape not in on for shape in (*FOREIGN, *KEPT)):
        return "not_measured", "no measurement"
    saved = sum(on[shape]["schema_bytes_saved"] for shape in FOREIGN) // len(FOREIGN)
    figure = (f"dropped on {', '.join(s for s in on if on[s]['dropped']) or 'none'}, {saved} schema bytes saved a "
              f"turn there; kept on {', '.join(KEPT)}")
    problems = [f"{shape} lost {on[shape]['dropped']}" for shape in KEPT if on[shape]["dropped"]]
    problems += [f"off dropped on {shape}" for shape, row in off.items() if row["dropped"]]
    missed = [f"{shape} kept the tools" for shape in FOREIGN if not on[shape]["dropped"]]
    return trial_rule.decide(no_loss=not problems, gain=not missed and saved > 0,
                             figure=f"{'; '.join(problems + missed) or 'nothing lost'} ({figure})")


def judge_retry(report: dict) -> tuple[str, str]:
    off, on = report.get("off") or {}, report.get("on") or {}
    if not off or not on:
        return "not_measured", "no measurement"
    extra = on["broken_runs"] - off["broken_runs"]
    per_case = extra / on["broken_cases"] if on["broken_cases"] else None
    extra_s = round(on["broken_seconds"] - off["broken_seconds"], 3)
    figure = (f"flaky tests recovered {on['flaky_recovered']}/{on['flaky_cases']} on, {off['flaky_recovered']}/"
              f"{off['flaky_cases']} off; a broken test ran {per_case:g} extra time ({extra_s:+} s on these "
              f"{on['broken_cases']} quick ones: one more run of the same command); read-only refused "
              f"{on['read_only_refused']}, coding turn unchanged {on['coding_turn_unchanged']}")
    gain = on["flaky_recovered"] > off["flaky_recovered"]
    problems = []
    if per_case != 1:
        problems.append("a broken test did not run exactly once more")
    if not (on["read_only_refused"] and off["read_only_refused"]):
        problems.append("a repeated read-only failure was not refused")
    if not (on["coding_turn_unchanged"] and off["coding_turn_unchanged"]):
        problems.append("a coding turn changed")
    what = "; ".join(problems + ([] if gain else ["no flaky test recovered"])) or \
        "the cost is one bounded extra run of a failing command"
    return trial_rule.decide(no_loss=not problems, gain=gain, figure=f"{what}: {figure}")


JUDGES = {NOTIFY: judge_notify, DROP: judge_drop, RETRY: judge_retry}


def verdicts(out: Path):
    def more(outcomes: dict) -> tuple[list, dict, list]:
        rows, numbers, problems = [], {}, []
        for switch, judge in JUDGES.items():
            path = out / f"switch_{switch}.json"
            try:
                report = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                report = {}
            kind, reason = judge(report)
            rows.append(standins.verdict(switch, TRIAL, kind, reason, f"{TRIAL}/{path.name}"))
            numbers[switch] = {"verdict": kind, "reason": reason}
            if kind == "not_measured":
                problems.append(f"{switch}: {reason}")
        return rows, {"switches": numbers}, problems
    return more


def main(argv: list[str] | None = None) -> int:
    parser = standins.trial_parser(__doc__.split("\n\n")[0])
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    args.out.mkdir(parents=True, exist_ok=True)
    payload = {"report": str(args.out / "report.json")}
    return standins.run_trial(TRIAL, None, TARGETS, {}, args.facts, args.out, python=args.python, payload=payload,
                              more=verdicts(args.out), measured=SWITCHES)


if __name__ == "__main__":
    sys.exit(main())
