"""
One unattended idle run of the evaluation lab (LAB-1, engine/agents/lab/idle.py, docs/LAB.md), behind the switch
lab.idle_runs, OFF by default: while it is off this script exits at once and starts nothing.

When on, a timer may call it often during the night (e.g. every 15 minutes): it starts only inside lab.idle_window,
with tonight's budget left (lab.idle_max_minutes, the runs recorded in <data>/lab/<user>/idle.jsonl), nobody
chatting on the live CarlEgid (scripts/bench/live_chat_guard.py), no owner's pause of the trials
(scripts/trials/owner_pause.py, through the guard) and a computer not busy. It then runs, as child processes, the
release gate (scripts/ci/check_lab_gate.py --save: no model) and the pinned cases on their model (--live --save),
watching every POLL_S seconds: a chat that starts, the owner's pause or the end of the budget stops the child AT ONCE.

    python scripts/eval/lab_idle.py [--user ID] [--gate-only] [--dry-run]

--dry-run says whether a run would start now and why, and starts nothing. Exit 0 always (a refusal is not an error).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "bench"))
sys.path.insert(0, str(ROOT / "scripts" / "trials"))
import live_chat_guard as guard  # noqa: E402
import owner_pause  # noqa: E402

GATE = ROOT / "scripts" / "ci" / "check_lab_gate.py"
TRIALS = ROOT / "data" / "trials"
STOP_WAIT_S = 10


def _trials_state() -> str:
    """PAUSED while the owner paused the trials, BUSY while a trials run is alive (its GPU), "" otherwise."""
    from engine.agents.lab import idle

    run = owner_pause.latest_run(TRIALS)
    if run is None:
        return ""
    if owner_pause.read_control(run):
        return idle.PAUSED
    return idle.BUSY if owner_pause.runner_alive(owner_pause.read_state(run)) else ""


def _busy() -> str:
    """Why the idle run must give way now ("" = nobody): a chat on the live CarlEgid, the owner's pause, the trials."""
    from engine.agents.lab import idle

    chats = guard.live_chats()
    if guard.OWNER_PAUSE in chats:
        return idle.PAUSED
    return idle.CHAT if chats else _trials_state()


def _stop(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=STOP_WAIT_S)
    except subprocess.TimeoutExpired:
        process.kill()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--user", default=None)
    parser.add_argument("--gate-only", action="store_true", help="only the release gate (no model)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    from engine.agents.lab import idle
    from engine.agents.lab.lab_files import LabFiles
    from engine.core.ids import utc_now_iso
    from engine.core.settings import get_settings

    settings = get_settings()
    files = LabFiles(settings.paths.data_dir, args.user)
    policy = idle.IdlePolicy.of(settings)
    chats = guard.live_chats() if policy.enabled else []         # off: nothing is even asked
    paused = policy.enabled and (guard.OWNER_PAUSE in chats or bool(_trials_state()))
    decision = idle.decide(policy, datetime.now(), files.idle_runs(), chats=chats, paused=paused,
                           load=os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0, cpus=os.cpu_count() or 1)
    if not decision["ok"] or args.dry_run:
        print(f"Idle run {'possible' if decision['ok'] else 'not started'}: {decision['reason'] or 'ready'}"
              f" (budget left {decision['budget_s']} s)")
        return 0
    budget = decision["budget_s"]
    steps = [["--save"]] + ([] if args.gate_only else [["--live", "--save"]])
    for step in steps:
        started_at, started = utc_now_iso(), time.monotonic()
        command = [sys.executable, str(GATE), *step, *(["--user", args.user] if args.user else [])]
        process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        outcome = idle.supervise(process.poll, lambda: _stop(process), _busy, budget)
        files.add_idle_run({"format": 1, "night": decision["night"], "started_at": started_at, "step": " ".join(step),
                            **outcome})
        budget -= time.monotonic() - started
        print(f"Idle step {' '.join(step)}: {outcome['outcome']} after {outcome['seconds']} s")
        if outcome["outcome"] != idle.DONE or budget < idle.MIN_BUDGET_S:
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
