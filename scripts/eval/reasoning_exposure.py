"""
RSN-M1's targeted diagnostic (engine/agents/reasoning/counters.py): can the method hint fire in a real prompt, and
when a hard coding turn fails, which of the four failure kinds is it? The lab's task cases run at their own normal
effort, where complex_task_of() is false: the reasoning layer is bypassed there by design (the first table says so,
case by case). Here every case runs the HARD PROFILE (deep effort) in BOTH arms, so the only difference is the hint:

  silent   reasoning.problem_structure on, method_hints off: the structure is asked, no hint is offered
  hinted   the same, plus reasoning.method_hints (and the items named with --items: simulation, rule_induction,
           backward_planning, subtask_memory, assistant_model)

Each case runs the same seeds in both arms (each arm in its own isolated engine, as scripts/eval/lab_ab.py); a pair
(case, seed) gives the exact "decision changed" (the first file-changing action differs, or the hinted idea shows only
in the hinted run), and the failure kinds: no_structure, no_method, bad_choice (the hint reached the prompt, was taken
up, and the run failed), hint_ignored (it reached the prompt and was not taken up). Rescues (hinted passed, silent
not) and losses (the reverse) are reported per case. This is a DIAGNOSTIC, not the primary comparison (RSN-M2 keeps
the natural task mix); unseen cases are refused.

    python scripts/eval/reasoning_exposure.py --dry-run [--cases ID ...]     the plan, nothing runs
    python scripts/eval/reasoning_exposure.py --live [--cases ID ...]        GPU: the owner's go (the lab's 3 seeds)
    python scripts/eval/reasoning_exposure.py --live --assistant qwen3.5-0.8b --out DIR \
        [--assistant-threads 4] [--assistant-timeout 6]
                                     RSN-10's pair: the small helper's hint alone (reasoning.assistant_model, method
                                     hints off in both arms) against silence; its CPU-only llama-server
                                     (scripts/eval/small_helper.py) runs for the time of the arms, on
                                     --assistant-threads CPU threads; --assistant-timeout is the hinted arm's
                                     reasoning.assistant_timeout_s (the question's limit; the global default in
                                     config/settings.yaml is not changed). The report records both and the time the
                                     helper added to the hinted turns

With --out every (arm, case) is one child whose records are kept in DIR/<arm>/<case>.json: a run started again with
the same --out goes on from the cases already done (after a stop, a kill or the trials' pause --free-gpu). Before each
case it waits while the owner pauses the trials (scripts/trials/pause.py) or chats on CarlEgid (the trials' rule); the
case in progress ends first.

Offline it is tested with a fake model (tests/unit/agents/reasoning/test_exposure_counters.py); never run it live
without the owner's word.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "ci", ROOT / "scripts" / "eval"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

HARD_EFFORT = "deep"
BASE = {"reasoning.problem_structure": True, "reasoning.exposure_counters": True}
ITEMS = ("simulation", "rule_induction", "backward_planning", "subtask_memory", "assistant_model")
WRITES = ("edit_file", "write_file", "create_file", "replace_symbol", "apply_patch", "run_python", "multi_edit")
ARM_TIMEOUT_S = 8 * 3600
CASE_TIMEOUT_S = 3 * 3600
DEFAULT_CASES = 6
RUN_MIN_ESTIMATE = 3.0                    # minutes per seeded run (a guess for the dry run, not a measure)
PAUSE_POLL_S = 15.0


def arms(items: tuple[str, ...] = (), assistant_url: str = "", assistant_timeout_s: float = 0.0) -> dict[str, dict]:
    """silent and hinted; with assistant_url (RSN-10's pair) the hinted arm is the helper's hint alone: method hints
    off in both arms, reasoning.assistant_model on with the helper's loopback server, and with assistant_timeout_s > 0
    its reasoning.assistant_timeout_s (0 = the settings' own)."""
    silent = {**BASE, "reasoning.method_hints": False}
    hinted = {**BASE, "reasoning.method_hints": True, **{f"reasoning.{item}": True for item in items}}
    if assistant_url:
        hinted = {**silent, **{f"reasoning.{item}": True for item in items}, "reasoning.assistant_model": True,
                  "reasoning.assistant_url": assistant_url}
        if assistant_timeout_s and assistant_timeout_s > 0:
            hinted["reasoning.assistant_timeout_s"] = float(assistant_timeout_s)
    return {"silent": silent, "hinted": hinted}


# --------------------------------------------------------------------------- #
# Activation and bypass
# --------------------------------------------------------------------------- #

def hard_case(case: dict) -> dict:
    """The case with the hard profile: deep effort (complex_task_of is true), everything else unchanged."""
    found = copy.deepcopy(case)
    source = found.setdefault("source", {})
    source["options"] = {**(source.get("options") or {}), "effort": HARD_EFFORT}
    return found


def activation(case: dict) -> dict[str, bool]:
    """Whether the difficulty gate marks the case hard at its own effort (natural) and with the hard profile."""
    from engine.agents.strategy.turn_classification import complex_task_of

    effort = str(((case.get("source") or {}).get("options") or {}).get("effort") or "normal")
    return {"natural": complex_task_of(effort == "fast", effort in ("deep", "heavy"), None),
            "hard": complex_task_of(False, HARD_EFFORT in ("deep", "heavy"), None)}


# --------------------------------------------------------------------------- #
# Pairs and the report
# --------------------------------------------------------------------------- #

def first_write(actions: list[str]) -> str:
    """The first file-changing action (tool and its first argument line): the decision the hint may change."""
    for action in actions:
        name = action.split(" ", 1)[0]
        if name in WRITES:
            return action[:200]
    return ""


def changed(silent: dict, hinted: dict) -> bool | None:
    """The pair's exact answer: None when no hint reached the hinted prompt; else whether the decision moved."""
    from engine.agents.reasoning import counters

    exposure = hinted.get("exposure") or {}
    if not exposure.get("hint_sent") or exposure.get("hint_delivered") is False:
        return None
    taken = counters.uptake(exposure, hinted.get("actions") or [])
    silent_taken = counters.uptake(exposure, silent.get("actions") or [])
    return first_write(hinted.get("actions") or []) != first_write(silent.get("actions") or []) \
        or bool(taken and not silent_taken)


def helper_time(records: list[dict]) -> dict[str, Any]:
    """RSN-10: what the small helper cost the hinted turns, from each record's exposure.assistant (its outcome and
    milliseconds on the turn path, a timeout included): asked, per outcome, total / mean / max ms."""
    asked = [(record.get("exposure") or {}).get("assistant") or {} for record in records]
    asked = [found for found in asked if found.get("outcome") and found.get("outcome") != "not_asked"]
    times = [float(found.get("ms") or 0.0) for found in asked]
    outcomes: dict[str, int] = {}
    for found in asked:
        outcomes[found["outcome"]] = outcomes.get(found["outcome"], 0) + 1
    timeouts = sum(1 for found in asked if str(found.get("reason") or "").startswith("timeout"))
    return {"asked": len(asked), "outcomes": outcomes, "timeouts": timeouts, "ms_total": round(sum(times), 1),
            "ms_mean": round(sum(times) / len(times), 1) if times else 0.0, "ms_max": round(max(times), 1)
            if times else 0.0}


def diagnose(cases: list[dict], seeds: int, run_arm: Callable[[str, dict, list[dict], int], dict]) -> dict[str, Any]:
    """run_arm(name, overrides, hard cases, seeds) -> {case id: [record per seed]} (records as sources.run_record)."""
    from engine.agents.reasoning import counters

    refused = [c["id"] for c in cases if c.get("set") == "unseen"]
    if refused:
        raise ValueError(f"{len(refused)} unseen case(s): the diagnostic never runs the unseen set")
    hard = [hard_case(c) for c in cases]
    results = {name: run_arm(name, overrides, hard, seeds) for name, overrides in arms().items()}
    report: dict[str, Any] = {"cases": [], "silent": {}, "hinted": {}, "rescues": 0, "losses": 0, "pairs": 0}
    rows: dict[str, list[dict]] = {"silent": [], "hinted": []}
    for case in cases:
        gate = activation(case)
        silent_runs = results["silent"].get(case["id"]) or []
        hinted_runs = results["hinted"].get(case["id"]) or []
        line = {"id": case["id"], "natural_hard": gate["natural"], "hard": gate["hard"], "pairs": []}
        for silent, hinted in zip(silent_runs, hinted_runs):
            moved = changed(silent, hinted)
            for name, record, exact in (("silent", silent, None), ("hinted", hinted, moved)):
                rows[name].append(counters.row(True, gate["hard"], True, record.get("exposure") or None,
                                               record.get("verified"), record.get("actions") or [], exact))
            pair = {"seed": hinted.get("seed"), "silent": bool(silent.get("verified")),
                    "hinted": bool(hinted.get("verified")), "decision_changed": moved,
                    "failure_kind": rows["hinted"][-1].get("exposure", {}).get("failure_kind", "")}
            report["rescues"] += pair["hinted"] and not pair["silent"]
            report["losses"] += pair["silent"] and not pair["hinted"]
            report["pairs"] += 1
            line["pairs"].append(pair)
        report["cases"].append(line)
    report["silent"], report["hinted"] = counters.tally(rows["silent"]), counters.tally(rows["hinted"])
    report["helper_time"] = helper_time([record for runs in results["hinted"].values() for record in runs])
    return report


def text(report: dict) -> str:
    lines = ["case                                    natural  hard  pairs (seed: silent/hinted, changed, kind)"]
    for case in report["cases"]:
        pairs = "; ".join(f"{p['seed']}: {int(p['silent'])}/{int(p['hinted'])} {p['decision_changed']} "
                          f"{p['failure_kind'] or '-'}" for p in case["pairs"])
        lines.append(f"{case['id'][:39]:<39} {'hard' if case['natural_hard'] else 'bypass':>7} "
                     f"{'hard' if case['hard'] else 'bypass':>5}  {pairs}")
    for arm in ("silent", "hinted"):
        lines.append(f"{arm}: " + ", ".join(f"{k} {v}" for k, v in sorted(report[arm].items()) if v))
    lines.append(f"pairs {report['pairs']}, rescues {report['rescues']}, losses {report['losses']}")
    helper, spent = report.get("helper") or {}, report.get("helper_time") or {}
    if helper:
        lines.append(f"helper {helper.get('name')}: {helper.get('threads')} CPU threads, timeout "
                     f"{helper.get('timeout_s'):g} s; asked {spent.get('asked', 0)} times ("
                     + (", ".join(f"{k} {v}" for k, v in sorted((spent.get('outcomes') or {}).items())) or "none")
                     + f"; {spent.get('timeouts', 0)} timed out), added {spent.get('ms_total', 0.0) / 1000:.1f} s in "
                     f"all, {spent.get('ms_mean', 0.0):.0f} ms on average, {spent.get('ms_max', 0.0):.0f} ms at most")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The live arms (GPU: the owner's go)
# --------------------------------------------------------------------------- #

def _child(args) -> int:
    """One arm in this process: the hard cases on an isolated engine with the arm's switches; records as JSON."""
    import functools

    import lab_tasks
    from lab_engine import isolated_engine

    from engine.agents.chat.runner import ChatRunner
    from engine.agents.lab import ab, task_cases

    overrides = arms(tuple(args.items), args.assistant_url, args.assistant_timeout)[args.arm]
    wanted = set(args.cases)
    cases = [hard_case(c) for c in task_cases.load() if c["id"] in wanted]
    with isolated_engine(offline=False, overrides=overrides) as services:
        results = asyncio.run(ab.run_arm(services, ChatRunner(services), cases, seed=args.seed,
                                         task_run=functools.partial(lab_tasks.run_task, live=True)))
    print(json.dumps({cid: r.get("records") or [] for cid, r in results.items()}, default=str))
    return 0


def _child_command(args, name: str, case_ids: list[str]) -> list[str]:
    command = [sys.executable, str(Path(__file__).resolve()), "--child", name, "--seed", str(args.seed),
               "--cases", *case_ids, "--items", *args.items]
    command += ["--assistant-url", args.assistant_url] if args.assistant_url else []
    timeout_s = float(getattr(args, "assistant_timeout", 0.0) or 0.0)
    return command + (["--assistant-timeout", f"{timeout_s:g}"] if args.assistant_url and timeout_s > 0 else [])


def _run_child(command: list[str], name: str, timeout_s: float) -> dict:
    done = subprocess.run(command, capture_output=True, text=True, timeout=timeout_s, cwd=ROOT)
    if done.returncode != 0:
        raise RuntimeError(f"the {name} arm failed: {done.stderr.strip()[-800:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def wait_if_paused(busy: Callable[[], str] | None = None, sleep=time.sleep, log=print) -> float:
    """Before a case: wait while the owner pauses the trials or chats on CarlEgid (the trials' rule). Seconds waited."""
    if busy is None:
        sys.path.insert(0, str(ROOT / "scripts" / "trials"))
        from supervise import gpu_busy_reason as busy
    waited, said = 0.0, ""
    while True:
        try:
            reason = busy()
        except Exception:                                  # noqa: BLE001 - a check that fails never blocks the run
            reason = ""
        if not reason:
            return waited
        if reason != said:
            log(f"waiting before the next case: {reason}")
            said = reason
        sleep(PAUSE_POLL_S)
        waited += PAUSE_POLL_S


def kept_arm(args, out: Path, busy: Callable[[], str] | None = None, run_child=_run_child,
             log=print) -> Callable[[str, dict, list[dict], int], dict]:
    """One child per (arm, case), its records kept in out/<arm>/<case>.json; a case already kept is not run again."""
    def run(name: str, _overrides: dict, cases: list[dict], _seeds: int) -> dict:
        found = {}
        for case in cases:
            path = out / name / f"{case['id']}.json"
            if path.is_file():
                found[case["id"]] = json.loads(path.read_text(encoding="utf-8"))
                continue
            wait_if_paused(busy, log=log)
            log(f"{name} {case['id']}: running")
            records = run_child(_child_command(args, name, [case["id"]]), name, CASE_TIMEOUT_S).get(case["id"]) or []
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".part")
            temporary.write_text(json.dumps(records, default=str), encoding="utf-8")
            temporary.replace(path)                         # a kill never leaves half a case
            found[case["id"]] = records
        return found
    return run


def live_arm(args) -> Callable[[str, dict, list[dict], int], dict]:
    def run(name: str, _overrides: dict, cases: list[dict], _seeds: int) -> dict:
        return _run_child(_child_command(args, name, [c["id"] for c in cases]), name, ARM_TIMEOUT_S)
    return run


def fresh_or_resume(out: Path, checkpoint: Path) -> bool:
    """The trials runner's checkpoint (it removes the file for a fresh run): absent, the kept cases are cleared and
    the file written; present, they are kept. True when resuming."""
    if checkpoint.is_file():
        return True
    for arm in arms():
        for path in (out / arm).glob("*.json"):
            path.unlink()
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_text(json.dumps({"out": str(out), "started": time.strftime("%Y-%m-%dT%H:%M:%S")}),
                          encoding="utf-8")
    return False


def settings_timeout() -> float:
    """reasoning.assistant_timeout_s as the engine reads it (config/settings.yaml with the local overrides)."""
    try:
        from engine.core.settings.config_files import DEFAULT_CONFIG_PATH, load_raw_config

        raw = load_raw_config(Path(DEFAULT_CONFIG_PATH))
        return float(((raw.get("reasoning") or {}).get("assistant_timeout_s")) or 3.0)
    except Exception:                                      # noqa: BLE001 - the report still says the default
        return 3.0


def write_facts(path: Path, report: dict, assistant: str) -> None:
    rescues, losses, pairs = report["rescues"], report["losses"], report["pairs"]
    helper, spent = report.get("helper") or {}, report.get("helper_time") or {}
    numbers = {"pairs": pairs, "rescues": rescues, "losses": losses}
    text = (f"{'RSN-10 helper ' + assistant if assistant else 'RSN-M1 diagnostic'}: {pairs} pairs, rescues {rescues}, "
            f"losses {losses} (a diagnostic: no switch decided here)")
    if helper:
        numbers.update(helper_threads=helper.get("threads"), helper_timeout_s=helper.get("timeout_s"),
                       helper_asked=spent.get("asked", 0), helper_timeouts=spent.get("timeouts", 0),
                       helper_ms_total=spent.get("ms_total", 0.0), helper_ms_mean=spent.get("ms_mean", 0.0))
        text += (f"; helper on {helper.get('threads')} CPU threads, timeout {helper.get('timeout_s'):g} s, asked "
                 f"{spent.get('asked', 0)} times, {spent.get('timeouts', 0)} timed out, added "
                 f"{spent.get('ms_total', 0.0) / 1000:.1f} s ({spent.get('ms_mean', 0.0):.0f} ms on average)")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": "passed", "numbers": numbers, "text": text}, indent=1), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cases", nargs="*", default=None, help="task case ids (default: development cases)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--items", nargs="*", default=[], choices=ITEMS, help="more reasoning switches, hinted arm")
    parser.add_argument("--dry-run", action="store_true", help="the plan only")
    parser.add_argument("--live", action="store_true", help="the real model on the GPU (the owner's go)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--assistant", default="", help="RSN-10: the small helper (scripts/eval/small_helper.py "
                                                         "HELPERS name or a GGUF path); '' = not used (OFF)")
    parser.add_argument("--assistant-threads", type=int, default=2, help="the helper server's CPU threads (capped at "
                                                                          "half the cores)")
    parser.add_argument("--assistant-timeout", type=float, default=0.0,
                        help="the hinted arm's reasoning.assistant_timeout_s in seconds (0 = the settings' own, 3.0)")
    parser.add_argument("--out", type=Path, default=None, help="keep each (arm, case) here; run again to resume")
    parser.add_argument("--facts", type=Path, default=None, help="the trials runner's facts file")
    parser.add_argument("--checkpoint", type=Path, default=None, help="with --out: absent = a fresh run (the cases "
                                                                       "kept in --out are cleared), present = resume")
    parser.add_argument("--assistant-url", default="", help=argparse.SUPPRESS)
    parser.add_argument("--child", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        args.arm = args.child
        return _child(args)
    from engine.agents.lab import task_cases

    args.seeds = task_cases.RUNS                          # the lab's seeded runs per case and arm
    every = task_cases.load()
    cases = [c for c in every if c["id"] in args.cases] if args.cases else \
        [c for c in every if c.get("set") == "development"][:DEFAULT_CASES]
    if args.assistant_timeout < 0:
        parser.error("--assistant-timeout: seconds, 0 or more")
    helper, helper_config = None, {}
    if args.assistant:
        import small_helper

        from engine.agents.reasoning import assistant as assistant_client

        helper = small_helper.helper_path(args.assistant)
        args.assistant_url = f"http://127.0.0.1:{small_helper.HELPER_PORT}"
        helper_config = {"name": args.assistant, "path": str(helper),
                         "threads": assistant_client.threads_for(args.assistant_threads),
                         "threads_requested": args.assistant_threads,
                         "timeout_s": args.assistant_timeout or settings_timeout()}
    runs = len(cases) * args.seeds * 2
    plan = {"cases": [c["id"] for c in cases], "seeds": args.seeds,
            "arms": arms(tuple(args.items), args.assistant_url, args.assistant_timeout),
            "runs": runs, "activation": {c["id"]: activation(c) for c in cases},
            "helper": str(helper or ""), "helper_config": helper_config,
            "expected_min": round(runs * RUN_MIN_ESTIMATE)}
    if args.dry_run or not args.live:
        print(json.dumps(plan, indent=1) if args.json else
              f"{plan['runs']} runs: {len(cases)} cases x {args.seeds} seeds x 2 arms (hard profile, effort "
              f"{HARD_EFFORT}); natural profile hard on {sum(a['natural'] for a in plan['activation'].values())} of "
              f"{len(cases)} (bypass on the rest)"
              + (f"; hinted arm = the small helper {helper.name} alone, its CPU-only server on "
                 f"{args.assistant_url}, {helper_config['threads']} CPU threads, timeout "
                 f"{helper_config['timeout_s']:g} s" if helper else "")
              + f"; about {plan['expected_min']} min at {RUN_MIN_ESTIMATE:g} min a run (a guess). "
                "Nothing ran: --live needs the owner's go (GPU).")
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))   # a stop runs the cleanups (the helper's server)
    if args.out and args.checkpoint:
        fresh_or_resume(args.out, args.checkpoint)
    run_arm = kept_arm(args, args.out) if args.out else live_arm(args)
    if helper is not None:
        import small_helper

        log_dir = args.out or Path(".")
        log_dir.mkdir(parents=True, exist_ok=True)
        with small_helper.helper_server(helper, threads=args.assistant_threads,
                                        log_path=log_dir / "helper-server.log"):
            report = diagnose(cases, args.seeds, run_arm)
    else:
        report = diagnose(cases, args.seeds, run_arm)
    if helper_config:
        report["helper"] = helper_config
    if args.out:
        (args.out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        (args.out / "report.txt").write_text(text(report) + "\n", encoding="utf-8")
    if args.facts:
        write_facts(args.facts, report, args.assistant)
    print(json.dumps(report, indent=1) if args.json else text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
