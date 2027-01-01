"""
`harness_compare.py run`: the blocks of a frozen plan on a staging engine, one task per bench process, in the plan's
order, resumable, yielding to the owner's chats (harness_compare.py's docstring: the contract and the exit codes).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness_compare as hc  # noqa: E402

LIVE_ENGINE = ("https://127.0.0.1:8780", "http://127.0.0.1:8780")   # the owner's CarlEgid: only GET chat-active
WAIT_POLL_S = 15.0
WATCH_POLL_S = 5.0
RUN_REFUSED, RUN_LIVE_CHAT, RUN_TIME_CAP = 2, 3, 4
LIVE_PORTS = {8780, 8781, 8782, 8786, 8789, *range(8770, 8780)}   # the owner's CarlEgid and the forbidden ports


def _port(url: str) -> int | None:
    from urllib.parse import urlparse

    try:
        return urlparse(url).port
    except ValueError:
        return None


def _http_json(bases: tuple[str, ...], path: str, method: str = "GET", timeout: float = 10.0):
    """A local CarlEgid's JSON answer over https or plain http (its own self-signed certificate)."""
    import ssl
    import urllib.error
    import urllib.request

    context = ssl._create_unverified_context()
    for number, base in enumerate(bases):
        request = urllib.request.Request(base.rstrip("/") + path, method=method,
                                         data=b"{}" if method == "POST" else None,
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                return json.loads(response.read().decode() or "{}")
        except urllib.error.URLError as exc:
            if number == len(bases) - 1 or not isinstance(exc.reason, ssl.SSLError):
                raise
    return {}


def live_chats(bases: tuple[str, ...] = LIVE_ENGINE) -> list:
    """The conversations with a turn in progress on the owner's CarlEgid ([] = idle, or not running)."""
    try:
        return list(_http_json(bases, "/api/chat-active/all").get("conversation_ids") or [])
    except Exception:
        return []


def stop_turns(engine: str | None) -> None:
    """Ends the turn a stopped bench left running on the STAGING engine (the plan's --engine; never the owner's)."""
    if engine:
        try:
            _http_json((engine,), "/api/chat-active/all/stop", "POST")
        except Exception:
            pass


def task_attempts(rows: list[dict], plan: dict, arm: str, seed: int, task: str) -> tuple[bool, int]:
    """(done, infrastructure failures) of one unit: done = a graded or skipped row of this plan, arm and seed."""
    done, infra = False, 0
    for row in rows:
        tags = row.get("plan") if isinstance(row.get("plan"), dict) else {}
        if tags.get("id") != plan["name"] or tags.get("arm") != arm or int(tags.get("seed") or 0) != seed \
                or row.get("task") != task:
            continue
        kind = hc.classify(row)
        done = done or kind != "infra"
        infra += kind == "infra"
    return done, infra


def pending(plan: dict, rows: list[dict], split: str, retries: int) -> list[tuple[dict, str]]:
    """The (block, task) units still to run, in the plan's order; a unit with more than `retries` infrastructure
    failures is given up (the report counts it apart)."""
    steps = []
    for block in plan["blocks"]:
        for task in plan["tasks"][split]:
            done, infra = task_attempts(rows, plan, block["arm"], block["seed"], task)
            if not done and infra <= retries:
                steps.append((block, task))
    return steps


def bench_runner(args: list[str], interrupt: Callable[[], bool]) -> int | None:
    """One run_coding_bench.py process; None = stopped because `interrupt()` turned true (a live chat started)."""
    import subprocess

    process = subprocess.Popen([sys.executable, str(hc.PROJECT_DIR / "scripts" / "bench" / "run_coding_bench.py"), *args],
                               cwd=hc.PROJECT_DIR)
    while True:
        try:
            return process.wait(timeout=WATCH_POLL_S)
        except subprocess.TimeoutExpired:
            if interrupt():
                process.terminate()
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                return None


def run_plan(plan: dict, split: str, results: Path, *, runner: Callable[[list[str], Callable[[], bool]], int | None],
             active: Callable[[], list], stop: Callable[[], None], clock: Callable[[], float],
             sleep: Callable[[float], None], max_minutes: float, max_wait_s: float, retries: int, dry_run: bool,
             say: Callable[[str], None] = lambda text: print(text, flush=True)) -> int:
    """The units of a plan's split, one task per bench process, in the plan's order (the `run` command).
    Before each task: wait while the owner's CarlEgid has a chat turn (longer than max_wait_s: RUN_LIVE_CHAT); a
    chat that starts during a task stops it (the bench process, then the staging turn) and the task runs again later.
    Past max_minutes no new task starts (RUN_TIME_CAP: the same command resumes). A task whose bench run ended
    without a graded row is tried 1 + `retries` times; a bench that refuses to start (exit 2: busy GPU, no engine)
    stops the run (RUN_REFUSED). dry_run: every block's command with --list (it prints the tasks and exits: no turn,
    no GPU), nothing waited for."""
    steps = pending(plan, hc.load_rows(results), split, retries)
    units = len(plan["blocks"]) * len(plan["tasks"][split])
    say(f"Plan {plan['name']} ({split}): {len(steps)} of {units} units to run; results: {results}")
    if dry_run:
        for block in plan["blocks"]:
            tasks = [task for b, task in steps if b is block]
            if tasks:
                say(f"-- block {block['arm']} seed {block['seed']}: {len(tasks)} task(s)")
                code = runner(hc.block_args(plan, block, tasks, split) + ["--list"], lambda: False)
                if code:
                    say(f"the bench refused the block (exit {code})")
                    return RUN_REFUSED
        return 0
    started, tries = clock(), {}
    while steps:
        block, task = steps[0]
        if clock() - started >= max_minutes * 60:
            say(f"Time cap of {max_minutes:g} minutes: {len(steps)} unit(s) left; the same command resumes.")
            return RUN_TIME_CAP
        waited = clock()
        while active():
            if clock() - waited >= max_wait_s:
                say(f"A chat on the live CarlEgid lasted more than {max_wait_s:g} s: stopped; the same command resumes.")
                return RUN_LIVE_CHAT
            sleep(WAIT_POLL_S)
        key = (block["arm"], block["seed"], task)
        say(f"-> {block['arm']} seed {block['seed']} {task}")
        code = runner(hc.block_args(plan, block, [task], split), lambda: bool(active()))
        if code is None:
            say("   a chat started on the live CarlEgid: task stopped, it runs again later")
            stop()
        elif code == RUN_REFUSED:
            say("   the bench refused to start (exit 2: busy GPU or no engine): run stopped")
            return RUN_REFUSED
        else:
            tries[key] = tries.get(key, 0) + 1
        steps = [(b, t) for b, t in pending(plan, hc.load_rows(results), split, retries)
                 if tries.get((b["arm"], b["seed"], t), 0) <= retries]
    say(f"Plan {plan['name']} ({split}): every unit run.")
    return 0


def add_parser(sub, splits) -> None:
    run = sub.add_parser("run", help="run the blocks one task at a time: resumable, yields to the owner's chats")
    run.add_argument("--name", required=True)
    run.add_argument("--split", choices=splits, default="heldout")
    run.add_argument("--dry-run", action="store_true", help="every block's command with --list: no turn, no GPU")
    run.add_argument("--max-minutes", type=float, default=200.0, help="no new task after this (resume later)")
    run.add_argument("--max-wait-s", type=float, default=1800.0, help="longest wait for a live chat to end")
    run.add_argument("--retries", type=int, default=1, help="extra tries of a task that left no graded row")
    run.add_argument("--live", default=",".join(LIVE_ENGINE), help="the owner's CarlEgid (read: chat-active only)")


def command(parser, args, plan: dict) -> int:
    if args.split == "heldout" and not plan.get("frozen") and not args.dry_run:
        parser.error("the plan is not frozen: freeze it first (the held-out rows would be 'peeked')")
    if not plan["tasks"][args.split]:
        parser.error(f"no {args.split} task in the plan")
    live_bases = tuple(b.strip() for b in args.live.split(",") if b.strip())
    engine = plan["bench"].get("engine")
    if not engine or not plan["bench"].get("results_dir") or _port(engine) in LIVE_PORTS:
        parser.error("run needs a plan made with --engine (a staging copy, never the owner's CarlEgid) and "
                     "--results-dir (outside the live data folder)")
    return run_plan(plan, args.split, hc.results_path(plan), runner=bench_runner,
                    active=lambda: live_chats(live_bases), stop=lambda: stop_turns(engine), clock=time.monotonic,
                    sleep=time.sleep, max_minutes=args.max_minutes, max_wait_s=args.max_wait_s,
                    retries=max(0, args.retries), dry_run=args.dry_run)
