"""
RSN-M2, the method-ranker pilot (TODO_LIST 1.0b; docs/research/2026-12-19-coding-method-ranker.md §3), under its
pre-registered plan eval/plans/rsn-m2-pilot.yaml: 12 development problems (eval/reasoning/pilot/) x 4 arms (D the
RSN-2 hint, N silence, A the next admissible method, G a length-matched generic cue; reasoning_pilot_arms.py) x 3
seeds = 144 runs at the hard profile, the same per-run cap for every arm, interleaved, graded by the hidden tests.

    python scripts/eval/reasoning_pilot.py --dry-run [--json]       the plan, the cap, the run order and the EXACT
                                                                     worst-case duration; nothing starts
    python scripts/eval/reasoning_pilot.py --live --out DIR [--checkpoint FILE] [--facts FILE] [--max-hours H]
                                                                     GPU: ONLY after the owner's second yes
    python scripts/eval/reasoning_pilot.py --report --out DIR        the analysis of the runs kept in DIR (no run)

How it runs (--live): each run is one child process with its own isolated engine (scripts/ci/lab_engine.py: a
temporary data folder, never the owner's data) and the lab's task runner with the cap (scripts/eval/lab_tasks.py
run_task: at the cap the work is kept as it was, the turn stopped, later writes put back). The child is killed at
frozen.run_limit_s, so no run lasts longer: that is what makes the worst case exact. Before each run it waits while
the owner pauses the trials or chats on CarlEgid (reasoning_exposure.wait_if_paused). Every run is kept as
DIR/runs/<seed>-<case>-<arm>.json the moment it ends; started again with the same DIR it goes on from the runs kept
(a session of at most --max-hours, default frozen.session_h, starts no run it could not finish in time; each session
first runs one discarded warm-up so no arm pays the model load). Kept runs of another plan digest or model are
refused. At the end of a session: DIR/report.json and report.txt (reasoning_pilot_report.py; "incomplete" until all
144 ran) and DIR/rsn-data/rows.v1.jsonl + manifest.v1.json (RSN-DATA rows of the D, N and A runs, the existing
builder). The facts file (the trials runner) says how far it got.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "ci", ROOT / "scripts" / "eval", ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import reasoning_pilot_plan as pp  # noqa: E402

RESULT_FORMAT = 1
OVERRIDES = {"reasoning.problem_structure": True, "reasoning.method_hints": True, "reasoning.exposure_counters": True}


# --------------------------------------------------------------------------- #
# Kept runs
# --------------------------------------------------------------------------- #

def run_path(out: Path, run: dict) -> Path:
    return out / "runs" / f"{run['seed']}-{run['case']}-{run['arm']}.json"


def kept(out: Path, digest: str, model: str) -> dict[tuple[str, int, str], dict]:
    """The runs already kept in out, by (case, seed, arm); SystemExit when one was run under another plan or model."""
    found = {}
    for path in sorted((out / "runs").glob("*.json")) if (out / "runs").is_dir() else []:
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("plan") != digest or result.get("model") != model:
            raise SystemExit(f"{path}: kept under plan {result.get('plan')} / model {result.get('model')}, not "
                             f"{digest} / {model}: use another --out (a changed plan is a new plan, never a mix)")
        found[(result["case"], int(result["seed"]), result["arm"])] = result
    return found


def keep(out: Path, run: dict, result: dict) -> None:
    path = run_path(out, run)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(json.dumps(result, default=str), encoding="utf-8")
    part.replace(path)                                      # a kill never leaves half a run


def summary(child: dict, run: dict, case: dict, context: dict) -> dict[str, Any]:
    """The kept form of one run: the outcome, the hint the slot held, the arm's record and the RSN-DATA record."""
    record = child.get("record") if isinstance(child.get("record"), dict) else None
    exposure = (record or {}).get("exposure") or {}
    if record is not None:
        record = {**record, "source": "pilot", "arm": run["arm"], "family": case["family"], "repository": case["id"]}
    return {"format": RESULT_FORMAT, **context, "case": run["case"], "family": case["family"], "seed": run["seed"],
            "arm": run["arm"], "block": run.get("block", 0), "passed": bool(child.get("passed")),
            "seconds": float(child.get("seconds") or 0), "capped": bool(child.get("capped")),
            "killed": bool(child.get("killed")), "error": str(child.get("error") or "")[:300],
            "tokens": int((record or {}).get("tokens") or 0),
            "hint": {"sent": bool(exposure.get("hint_sent")), "key": str(exposure.get("chosen") or ""),
                     "tokens": int(exposure.get("hint_tokens") or 0), "delivered": exposure.get("hint_delivered")},
            "pilot": exposure.get("ranker") or {}, "record": record}


# --------------------------------------------------------------------------- #
# One run: the child
# --------------------------------------------------------------------------- #

def pilot_case(case: dict, model: str) -> dict:
    """The case at the hard profile (RSN-M1's hard_case) on the plan's model."""
    from reasoning_exposure import hard_case

    found = hard_case(case)
    found["source"]["model"] = model
    return found


def _child(args) -> int:
    """One run in this process (an isolated engine); its result as the last JSON line."""
    import lab_tasks
    import reasoning_pilot_arms as arms
    from lab_engine import isolated_engine

    from engine.agents.chat.runner import ChatRunner

    case = next(c for c in pp.problems() if c["id"] == args.case)
    arms.install(args.arm)
    with isolated_engine(offline=not args.live, overrides=OVERRIDES) as services:
        result = asyncio.run(lab_tasks.run_task(services, ChatRunner(services), pilot_case(case, args.model),
                                                args.seed, live=args.live, cap_s=args.cap))
    print(json.dumps(result, default=str))
    return 0


def child_command(run: dict, model: str, cap_s: float, live: bool = True) -> list[str]:
    return [sys.executable, str(Path(__file__).resolve()), "--child", "--case", run["case"], "--arm", run["arm"],
            "--seed", str(run["seed"]), "--model", model, "--cap", f"{cap_s:g}", *(["--live"] if live else [])]


def run_child(command: list[str], limit_s: float) -> dict:
    """The child's result; a child killed at the hard limit or crashed is a failed run (never a missing one)."""
    started = time.monotonic()
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=limit_s, cwd=ROOT)
    except subprocess.TimeoutExpired:
        return {"passed": False, "killed": True, "seconds": round(time.monotonic() - started, 2),
                "error": f"killed at the run's hard limit ({limit_s:g} s)"}
    lines = done.stdout.strip().splitlines()
    if done.returncode != 0 or not lines:
        return {"passed": False, "seconds": round(time.monotonic() - started, 2),
                "error": f"the run's process failed: {done.stderr.strip()[-300:]}"}
    return json.loads(lines[-1])


# --------------------------------------------------------------------------- #
# A session
# --------------------------------------------------------------------------- #

def session(plan: dict, cases: list[dict], runs: list[dict], out: Path, context: dict, session_s: float,
            busy: Callable[[], str] | None = None, child: Callable[[list[str], float], dict] = run_child,
            now: Callable[[], float] = time.monotonic, log: Callable[[str], None] = print) -> dict[str, int]:
    """The runs not kept yet, in the plan's order, within session_s (module docstring): {"ran", "left"}."""
    from reasoning_exposure import wait_if_paused

    frozen = plan["frozen"]
    cap, limit, model = float(frozen["budget_s"]), float(frozen["run_limit_s"]), str(frozen["model"])
    by_id = {c["id"]: c for c in cases}
    done = kept(out, context["plan"], model)
    todo = [run for run in runs if (run["case"], run["seed"], run["arm"]) not in done]
    started, ran = now(), 0
    if todo:
        warm = {"case": todo[0]["case"], "seed": pp.WARM_UP_SEED, "arm": pp.WARM_UP_ARM}
        wait_if_paused(busy, log=log)
        log(f"warm-up ({warm['case']}, arm {warm['arm']}, seed {warm['seed']}): discarded")
        child(child_command(warm, model, cap), limit)
    for run in todo:
        if now() - started + limit > session_s:
            log(f"session limit: {len(todo) - ran} run(s) left for the next session (same --out)")
            break
        wait_if_paused(busy, log=log)
        log(f"{run['seed']} {run['case']} {run['arm']}: running")
        result = summary(child(child_command(run, model, cap), limit), run, by_id[run["case"]], context)
        keep(out, run, result)
        ran += 1
    return {"ran": ran, "left": len(todo) - ran}


def finish(plan: dict, cases: list[dict], out: Path) -> dict:
    """The report and the RSN-DATA rows of every run kept in out."""
    import reasoning_pilot_report as report_module

    from engine.agents.reasoning import learning_data

    runs = list(kept(out, pp.plan_digest(plan), str(plan["frozen"]["model"])).values())
    report = report_module.analyse(runs, cases, plan)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    (out / "report.txt").write_text(report_module.text(report) + "\n", encoding="utf-8")
    try:
        rows, manifest = report_module.learning_rows(runs)
    except learning_data.LeakError as exc:                # never written: an unseen or held-out id got in
        report["rsn_data"] = {"refused": str(exc)}
        return report
    data = out / "rsn-data"
    data.mkdir(parents=True, exist_ok=True)
    version = learning_data.DATA_VERSION
    (data / f"rows.v{version}.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows),
                                                 encoding="utf-8")
    (data / f"manifest.v{version}.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    report["rsn_data"] = {"rows": manifest["rows"], "informative": manifest["informative"]}
    return report


# --------------------------------------------------------------------------- #
# The dry run
# --------------------------------------------------------------------------- #

def dry_run(plan: dict, cases: list[dict], runs: list[dict], session_h: float) -> dict[str, Any]:
    frozen = plan["frozen"]
    worst = pp.worst_case({**plan, "frozen": {**frozen, "session_h": session_h}}, len(runs))
    return {"plan": plan["id"], "digest": pp.plan_digest(plan), "model": frozen["model"],
            "model_digest": frozen["digests"]["model"], "seeds": frozen["seeds"], "arms": list(pp.ARMS),
            "problems": [{"id": c["id"], "family": c["family"], "contrast": c["contrast"],
                          "expected": c["expected"] or ["silence"], "title": c["title"]} for c in cases],
            "runs": len(runs), "first_runs": runs[:8], "worst_case": worst}


def dry_text(found: dict) -> str:
    worst = found["worst_case"]
    lines = [f"Plan {found['plan']} (digest {found['digest']}), model {found['model']} ({found['model_digest']}), "
             f"seeds {', '.join(map(str, found['seeds']))}, arms {' '.join(found['arms'])}",
             f"{len(found['problems'])} problems:"]
    lines += [f"  {p['family']:<20} {p['id']:<38} {'contrast ' if p['contrast'] else ''}fits: "
              f"{', '.join(p['expected'])}" for p in found["problems"]]
    lines.append("order (first 8): " + "; ".join(f"{r['seed']} {r['case'].removeprefix('task-rsn-')} {r['arm']}"
                                                  for r in found["first_runs"]))
    lines.append(f"{worst['runs']} runs, cap {worst['cap_s']:g} s per run for every arm ({pp.clock(worst['caps_s'])} "
                 f"of caps), each run killed at {worst['run_limit_s']:g} s at the latest")
    lines.append(f"WORST CASE: {pp.clock(worst['one_session_s'])} in one session ({worst['runs']} runs + 1 warm-up, "
                 f"x {worst['run_limit_s']:g} s); in sessions of {worst['session_h']:g} h: {worst['sessions']} "
                 f"sessions of at most {worst['runs_per_session']} runs + 1 warm-up, "
                 f"{pp.clock(worst['in_sessions_s'])} in all; one seed block "
                 f"{pp.clock(worst['per_seed_block_s'])} at most. The owner's pauses are not counted.")
    lines.append("Nothing ran: --live only after the owner's second yes (GPU).")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def frozen_facts(plan: dict) -> dict[str, str]:
    """The live run's frozen facts: the plan's digest, this commit, the model and its Ollama digest (checked), a digest
    of the settings the isolated engines start from (never their content); a session on another commit or settings
    is allowed and shown in the report's provenance."""
    from bench_identity import model_digests

    from engine.core.settings.config_files import DEFAULT_CONFIG_PATH, load_raw_config

    model = str(plan["frozen"]["model"])
    raw = load_raw_config(Path(DEFAULT_CONFIG_PATH))
    base = (raw.get("ollama") or {}).get("base_url") or "http://127.0.0.1:11434"
    digest = str(model_digests(base, [model]).get(model) or "")[:12]
    if digest != plan["frozen"]["digests"]["model"]:
        raise SystemExit(f"refused: {model} has digest {digest or 'unknown'} in Ollama, the plan froze "
                         f"{plan['frozen']['digests']['model']} (a new plan, never an edit)")
    commit = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, cwd=ROOT)
    settings = hashlib.sha256(json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest()[:12]
    return {"plan": pp.plan_digest(plan), "model": model, "model_digest": digest, "commit": commit.stdout.strip(),
            "settings": settings}


def write_facts(path: Path, report: dict, progress: dict) -> None:
    numbers = {"graded": report["graded"], "planned": report["planned"], "ran_this_session": progress.get("ran", 0),
               "left": progress.get("left", 0), "decision": report["decision"]}
    numbers.update({f"net_{arm}_vs_N": (report["vs_silence"][arm] or {}).get("net") for arm in ("D", "A", "G")})
    text = (f"RSN-M2 pilot: {report['graded']} of {report['planned']} runs graded ({progress.get('ran', 0)} this "
            f"session, {progress.get('left', 0)} left: run again with the same --out); decision {report['decision']}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": "passed", "numbers": numbers, "text": text}, indent=1), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="the plan, the cap and the worst case; nothing starts")
    parser.add_argument("--live", action="store_true", help="the real model on the GPU (the owner's second yes)")
    parser.add_argument("--report", action="store_true", help="the analysis of the runs kept in --out")
    parser.add_argument("--out", type=Path, default=None, help="where every run is kept (run again to go on)")
    parser.add_argument("--checkpoint", type=Path, default=None, help="the trials runner's checkpoint (recorded)")
    parser.add_argument("--facts", type=Path, default=None, help="the trials runner's facts file")
    parser.add_argument("--max-hours", type=float, default=None, help="this session's limit (default: the plan's)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--case", default="", help=argparse.SUPPRESS)
    parser.add_argument("--arm", default="", help=argparse.SUPPRESS)
    parser.add_argument("--seed", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--model", default="", help=argparse.SUPPRESS)
    parser.add_argument("--cap", type=float, default=0.0, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        return _child(args)
    plan, cases = pp.load_plan(), pp.problems()
    runs = pp.order(cases, list(plan["frozen"]["seeds"]))
    session_h = float(args.max_hours or plan["frozen"]["session_h"])
    if args.report:
        if args.out is None:
            parser.error("--report needs --out")
        report = finish(plan, cases, args.out)
        print(json.dumps(report, indent=1, default=str) if args.json else (args.out / "report.txt").read_text())
        return 0
    if args.dry_run or not args.live:
        found = dry_run(plan, cases, runs, session_h)
        print(json.dumps(found, indent=1) if args.json else dry_text(found))
        return 0
    if args.out is None:
        parser.error("--live needs --out (every run is kept there)")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    context = frozen_facts(plan)
    if args.checkpoint and not args.checkpoint.is_file():
        args.checkpoint.parent.mkdir(parents=True, exist_ok=True)
        args.checkpoint.write_text(json.dumps({"out": str(args.out), **context}), encoding="utf-8")
    progress = session(plan, cases, runs, args.out, context, session_h * 3600)
    report = finish(plan, cases, args.out)
    if args.facts:
        write_facts(args.facts, report, progress)
    print((args.out / "report.txt").read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
