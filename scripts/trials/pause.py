"""
Pause the trials whenever you want, for as long as you want, without losing a result (owner 2026-12-18).

    python scripts/trials/pause.py pause               # the GPU trial in progress waits (as for your chat), its
                                                       # memory stays on the card; no new trial starts
    python scripts/trials/pause.py pause --free-gpu    # the GPU trial in progress is stopped now and recorded
                                                       # "paused"; the staging copies, the trials' processes
                                                       # (llama-server included) and their models in Ollama are
                                                       # stopped or unloaded: the card is yours
    python scripts/trials/pause.py resume              # the run goes on (a stopped trial runs again: from its start,
                                                       # or from its checkpoint for the screens)
    python scripts/trials/pause.py status              # running or paused (since when, how), the trials in progress,
                                                       # done and left, the trial time used

It acts on the latest run of data/trials/ (the one whose runner is alive, else the last one written), or on --out
DIR. Every command is safe at any moment and twice in a row. The paused time counts neither in a trial's cap nor in
the 5 hours, and has no limit. If the runner was stopped or the computer restarted, the same run_all.py command with
--resume continues: the trials done are kept, the interrupted one runs again (a pause still in place holds it until
`resume`). Nothing here uses the GPU; --notify also shows the answer as a desktop notification (the launchers in
scripts/trials/desktop/).
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import owner_pause as op  # noqa: E402
import trial_summary as summary  # noqa: E402

ROOT = HERE.parents[1]
TRIALS = ROOT / "data" / "trials"
STAGING_TOOL = ROOT / "scripts" / "dev" / "staging.py"
STAGING_ROOT = Path.home() / "CarlEgid_staging"
WAIT_S = 180.0                    # --free-gpu: how long to wait for the runner to say the GPU is free


def find_run(out: str = "", root: Path = TRIALS) -> Path | None:
    return Path(out).expanduser().resolve() if out else op.latest_run(root)


def _minutes(seconds) -> str:
    return f"{float(seconds or 0) / 60:.1f} min"


def status_text(out: Path, state: dict | None = None, alive: bool | None = None) -> str:
    state = op.read_state(out) if state is None else state
    alive = op.runner_alive(state) if alive is None else alive
    pause = op.read_control(out)
    lines = [f"Run {out.name} ({out})"]
    if pause:
        if pause["mode"] != op.FREE_GPU:
            how = "the trial in progress holds its place"
        elif state.get("freed") == pause["id"]:
            how = f"the GPU was freed at {state.get('freed_at')}"
        else:
            how = "the GPU is being freed" if alive else "the GPU is freed when the run is continued"
        lines.append(f"PAUSED by you since {pause['since']} ({pause['mode']}: {how}). Resume: python "
                     "scripts/trials/pause.py resume")
    if alive:
        lines.append(f"Runner: alive (PID {state.get('pid')}), {state.get('state', '?')}")
    elif state.get("state") == "finished":
        lines.append("Runner: finished (SUMMARY.md is written)")
    else:
        lines.append("Runner: not running. The same run_all.py command with --resume continues this run (the trials "
                     "done are kept)" + (" and waits for your resume" if pause else ""))
    current = state.get("current") or {}
    if alive and current:
        lines.append("In progress: " + "; ".join(f"{lane.upper()} {item.get('trial')} since {item.get('started')}"
                                                  for lane, item in current.items() if isinstance(item, dict)))
    rows = summary.load_results(out)
    done = {key: row["status"] for key, row in rows.items() if row.get("status") != "paused"}
    by_status = {status: sum(1 for value in done.values() if value == status) for status in summary.STATUSES}
    paused = [key for key, row in rows.items() if row.get("status") == "paused"]
    left = state.get("left")
    lines.append(f"Trials: {len(done)} done ({', '.join(f'{n} {s}' for s, n in by_status.items() if n) or 'none'})"
                 + (f", {len(left)} left" if isinstance(left, list) else "")
                 + (f"; paused by you, to run again: {', '.join(paused)}" if paused else ""))
    budget = state.get("budget") or {}
    if budget:
        lines.append(f"Trial time used: {_minutes(budget.get('used_s'))} of {_minutes(budget.get('cap_s'))} "
                     f"(paused {_minutes(budget.get('paused_s'))}, of which {_minutes(budget.get('owner_paused_s'))} "
                     f"by you; not counted)")
    return "\n".join(lines)


def stop_shared_staging(name: str, python: str = sys.executable, run=subprocess.run) -> None:
    """The run's shared staging copy (when the runner is not alive to stop it)."""
    if name and (STAGING_ROOT / name).is_dir():
        run([python, str(STAGING_TOOL), "stop", "--root", str(STAGING_ROOT), "--name", name], cwd=str(ROOT),
            capture_output=True, timeout=180)


def wait_freed(out: Path, pause_id: str, wait_s: float, sleep=time.sleep, clock=time.monotonic) -> bool:
    """True once the runner wrote that it freed the GPU for this pause."""
    deadline = clock() + wait_s
    while clock() < deadline:
        state = op.read_state(out)
        if state.get("freed") == pause_id:
            return True
        if not op.runner_alive(state):
            return False
        sleep(1.0)
    return False


def gpu_memory() -> str:
    """What the card holds now (nvidia-smi, read only), '' when there is none."""
    if not shutil.which("nvidia-smi"):
        return ""
    try:
        found = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, timeout=20).stdout.split(",")
        return f"GPU memory in use: {int(found[0])} of {int(found[1])} MB"
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return ""


def do_pause(out: Path, free: bool, wait_s: float, log=print, free_now=None, waiter=wait_freed) -> int:
    data, message = op.request_pause(out, free_gpu=free)
    state = op.read_state(out)
    alive = op.runner_alive(state)
    log(f"Run {out.name}: {message}.")
    if not alive:
        log("The runner is not running: this pause holds the run when it is continued with --resume.")
    if data["mode"] != op.FREE_GPU:
        if alive:
            log("The GPU trial in progress waits within about a second (its memory stays on the card; "
                "--free-gpu frees it). The CPU trial in progress, if any, ends normally; no new trial starts.")
        return 0
    if alive:
        log(f"The trial in progress is being stopped and the GPU freed (up to {wait_s:.0f} s)...")
        if waiter(out, data["id"], wait_s):
            report = op.read_state(out).get("freed_report") or {}
            log(f"GPU freed: Ollama models unloaded: {', '.join(report.get('ollama_unloaded') or []) or 'none'}; "
                f"trial processes stopped: {len(report.get('processes') or {})}.")
        else:
            log("The runner has not confirmed yet: look again with `pause.py status` in a minute.")
    else:
        report = (free_now or (lambda: op.free_gpu(out, state.get("models") or (), lambda: stop_shared_staging(
            str(state.get("staging") or "")), log=log)))()
        log(f"Freed here (the runner is not running): {len(report.get('processes') or {})} trial process(es).")
    memory = gpu_memory()
    if memory:
        log(memory)
    return 0


def do_resume(out: Path, log=print) -> int:
    if op.release(out):
        alive = op.runner_alive(op.read_state(out))
        log(f"Run {out.name}: resumed." + (" The runner goes on within about a second." if alive else
                                           " The runner is not running: continue it with run_all.py ... --resume."))
    else:
        log(f"Run {out.name}: it was not paused (nothing to resume).")
    return 0


def notify(text: str, title: str = "Prove CarlEgid") -> None:
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "--app-name=CarlEgid", title, text[:900]], check=False, timeout=10)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("command", choices=("pause", "resume", "status"))
    parser.add_argument("--free-gpu", action="store_true", help="pause: stop the GPU trial now and free the card")
    parser.add_argument("--out", default="", help="the run folder (default: the latest of data/trials/)")
    parser.add_argument("--wait-s", type=float, default=WAIT_S, help="--free-gpu: wait for the runner's answer")
    parser.add_argument("--no-wait", action="store_true", help="--free-gpu: do not wait for the runner's answer")
    parser.add_argument("--json", action="store_true", help="status: the state file as JSON")
    parser.add_argument("--notify", action="store_true", help="also show the answer as a desktop notification")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    lines: list[str] = []

    def log(text: str) -> None:
        print(text, flush=True)
        lines.append(text)

    out = find_run(args.out)
    if out is None:
        log(f"No trials run in {TRIALS}: start one with scripts/trials/run_all.py, or give --out DIR.")
        code = 1
    elif args.command == "pause":
        code = do_pause(out, args.free_gpu, 0.0 if args.no_wait else args.wait_s, log)
    elif args.command == "resume":
        code = do_resume(out, log)
    elif args.json:
        log(json.dumps({"state": op.read_state(out), "pause": op.read_control(out)}, indent=1, default=str))
        code = 0
    else:
        log(status_text(out))
        code = 0
    if args.notify:
        notify("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
