"""
All the trials left, in the owner's fixed order (2026-12-10), in ONE command, within a hard 5 hours of trial time.

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --dry-run --base-model DIR
    ~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --base-model DIR \
        [--training-python PY] [--resume] [--rerun TRIAL] [--date YYYY-MM-DD]

The plan, its caps and what each trial checks: scripts/trials/trial_plan.py (`--dry-run` prints it with the estimate,
what is skipped and why, what is pending for later and the preconditions). The owner launches it; an agent only runs
--dry-run and the tests (tests/tooling/test_trials_runner.py, with fakes).

How it runs:
  - the GPU trials one at a time; before each, a wait while the GPU is busy (a chat on the live CarlEgid, ComfyUI);
    while one runs and you chat, it pauses (supervise.py) and resumes when the GPU is free; paused time is not
    trial time;
  - the CPU trials (session container, Docker smoke) beside the GPU lane, from PC-7.5 on, never beside a trial that
    measures times;
  - each trial has its own cap and is stopped cleanly when it is reached; the whole run stops at 5 hours of trial
    time, whatever happens (a --resume continues the same 5 hours);
  - every trial writes data/trials/<date>/<trial>.json and .txt as it ends (with "reduced" where it was shortened),
    its log beside them; at the end SUMMARY.md;
  - the trials that need an engine use their own staging copy (scripts/dev/staging.py, ports 8783-8785, an EMPTY
    data folder: the owner's chats and data are never read), stopped at the end; the shared locks, when given, are
    taken gpu.lock first, then staging.lock.
Never: the source repositories, ports 8770-8779, a model download, a push.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import signal
import subprocess
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import supervise  # noqa: E402
import trial_plan as plan  # noqa: E402
import trial_summary as summary  # noqa: E402

ROOT = plan.ROOT
TOTAL_CAP_H = 5.0
STAGING_TOOL = ROOT / "scripts" / "dev" / "staging.py"
STAGING_ROOT = Path.home() / "CarlEgid_staging"           # staging.DEFAULT_ROOT: a folder with no hidden part
# PC-2.4 live needs the pre-warm on; PC-8 A's scenario D a model name the engine calls remote and never calls: an
# endpoint on a loopback port where nothing listens, the staging copy's only remote endpoint (no list is read)
STAGING_SETS = ("residency.prewarm_on_open=true", "remote_models.enabled=true",
                "remote_models.endpoints={trial-remote: {base_url: 'http://127.0.0.1:9/v1', models: [never-called], "
                "list_models: false}}")


def default_training_python() -> str:
    candidate = Path.home() / "miniforge3" / "bin" / "python"
    return str(candidate) if candidate.exists() else ""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1].strip())
    parser.add_argument("--dry-run", action="store_true", help="print the plan, the estimate and the preconditions")
    parser.add_argument("--resume", action="store_true", help="skip the trials already passed or failed in the folder")
    parser.add_argument("--rerun", action="append", default=[], metavar="TRIAL", help="with --resume: run it again")
    parser.add_argument("--date", default=date.today().isoformat(), help="the results folder data/trials/<date>")
    parser.add_argument("--base-model", default="", help="the local Qwen3-1.7B Hugging Face folder (never downloaded)")
    parser.add_argument("--training-python", default=default_training_python(),
                        help="the Python with torch / transformers / peft / bitsandbytes (bench_pc51)")
    parser.add_argument("--model", default="qwen3.5:9b", help="the coding model of the coding trials")
    parser.add_argument("--editor-model", default="qwen3.5:4b",
                        help="PC-2.4 live: a model the live CarlEgid is not keeping loaded")
    parser.add_argument("--gpu-lock", default="", help="the shared GPU lock file (taken first; env CARLEGID_GPU_LOCK)")
    parser.add_argument("--staging-lock", default="", help="the shared staging lock (env CARLEGID_STAGING_LOCK)")
    parser.add_argument("--total-cap-h", type=float, default=TOTAL_CAP_H, help="never more than 5")
    parser.add_argument("--only", action="append", default=[], metavar="TRIAL",
                        help="only these trials (an optional one, such as inf7-decode, runs only this way)")
    return parser


# --------------------------------------------------------------------------- #
# The dry run
# --------------------------------------------------------------------------- #

def render_plan(trials: list, checks: dict, ctx: plan.Ctx, cap_h: float) -> str:
    times = plan.estimate(tuple(trials))
    lines = [f"Trials: {len(trials)}, results in {ctx.out}", "", "GPU lane, one at a time, in this order:"]
    for number, trial in enumerate(trials, 1):
        if trial.lane != plan.GPU:
            continue
        lines.append(_trial_line(number, trial, checks, ctx))
    lines += ["", "CPU lane, beside the GPU lane from PC-7.5 on (it does not lengthen the total):"]
    for number, trial in enumerate(trials, 1):
        if trial.lane == plan.CPU:
            lines.append(_trial_line(number, trial, checks, ctx))
    lines += ["", f"Estimated: about {times['expected_min'] / 60:.1f} h expected, at most {times['max_min'] / 60:.1f} h"
              f" (every GPU trial to its cap, staging setup included); the CPU lane {times['cpu_expected_min']} min "
              f"expected, {times['cpu_max_min']} min at most, beside it. Hard stop: {cap_h:g} h of trial time "
              "(paused time, while you use the GPU, is not counted).", "", "Skipped, and why:"]
    lines += [f"  - {name}: {why}" for name, why in plan.SKIPPED_BY_OWNER]
    lines += [f"  - {trial.item} {trial.id}: {reason}" for trial in trials
              if (reason := plan.skip_reason(trial, checks, ctx))]
    lines += ["", "Pending, later:"] + [f"  - {name}: {why}" for name, why in plan.PENDING_LATER]
    lines += ["", "Preconditions:"] + [f"  [{'ok' if row['ok'] else 'MISSING'}] {row['detail']}"
                                       for row in checks.values()]
    lines += ["", summary.NOT_CLAIMS]
    return "\n".join(lines)


def _trial_line(number: int, trial, checks: dict, ctx: plan.Ctx) -> str:
    skip = plan.skip_reason(trial, checks, ctx)
    text = (f"  {number:>2}. {trial.item:<16} {trial.id:<20} cap {trial.cap_min:>3g} min, ~{trial.estimate_min:g} min"
            f"  pause: {trial.pause if trial.lane == plan.GPU else 'none (CPU only)'}\n      checks: {trial.checks}")
    if trial.reduced:
        text += f"\n      REDUCED: {trial.reduced}"
    if skip:
        text += f"\n      WILL BE SKIPPED: {skip}"
    return text


# --------------------------------------------------------------------------- #
# Locks and the staging engine
# --------------------------------------------------------------------------- #

def take_lock(path: str, log) -> object | None:
    if not path:
        return None
    handle = Path(path).expanduser().open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log(f"waiting for {path}")
        fcntl.flock(handle, fcntl.LOCK_EX)
    return handle


class Staging:
    """The trials' own staging copy (an empty data folder, its own ports), started once, stopped at the end."""

    def __init__(self, ctx: plan.Ctx, name: str, log_path: Path, run=subprocess.run):
        self.ctx, self.name, self.log_path, self.run = ctx, name, log_path, run
        self.started = False

    def _tool(self, *args: str, timeout: float = 600) -> subprocess.CompletedProcess:
        command = [self.ctx.python, str(STAGING_TOOL), *args, "--root", str(STAGING_ROOT), "--name", self.name]
        with self.log_path.open("a", encoding="utf-8") as log:
            log.write(f"$ {' '.join(command)}\n")
            log.flush()
            return self.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, cwd=str(ROOT))

    def start(self) -> str:
        """'' when it runs (ctx.engine and ctx.staging_env set), else why not."""
        empty = STAGING_ROOT / f"{self.name}-empty-data"
        empty.mkdir(parents=True, exist_ok=True)
        sets = [part for item in STAGING_SETS + (f"ollama.default_model={self.ctx.model}",) for part in ("--set", item)]
        try:
            done = self._tool("start", "--no-interface", "--source-data", str(empty), *sets)
        except (OSError, subprocess.SubprocessError) as exc:
            return str(exc)
        if done.returncode != 0:
            return f"staging.py start exited {done.returncode} (see {self.log_path.name})"
        stage = STAGING_ROOT / self.name
        sys.path.insert(0, str(STAGING_TOOL.parent))
        import staging
        marker = json.loads((stage / staging.MARKER).read_text(encoding="utf-8"))
        self.ctx.staging_env = staging.environment(stage, marker)
        self.ctx.engine = self.ctx.staging_env["CARLEGID_ENGINE_URL"]
        self.started = True
        return ""

    def stop(self) -> None:
        if self.started:
            try:
                self._tool("stop", timeout=120)
            except (OSError, subprocess.SubprocessError):
                pass
            self.started = False


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

class Runner:
    def __init__(self, ctx: plan.Ctx, trials: list, checks: dict, budget: supervise.Budget,
                 sup: supervise.Supervisor, staging=None, cpu_sup: supervise.Supervisor | None = None,
                 results: dict | None = None, rerun: tuple = (), parallel: bool = True, log=print):
        self.ctx, self.trials, self.checks, self.budget, self.sup = ctx, trials, checks, budget, sup
        self.cpu_sup = cpu_sup or sup
        self.staging, self.results, self.rerun = staging, dict(results or {}), set(rerun)
        self.parallel, self.log = parallel, log
        self.rows: dict[str, dict] = {}
        self.cpu_thread: threading.Thread | None = None
        self.budget_spent = False
        self.interrupted = False

    def _base(self, trial) -> dict:
        return {"trial": trial.id, "item": trial.item, "title": trial.title, "lane": trial.lane,
                "cap_min": trial.cap_min, "reduced": trial.reduced, "checks": trial.checks}

    def _record(self, trial, **fields) -> dict:
        row = {**self._base(trial), **fields, "ended": datetime.now().isoformat(timespec="seconds")}
        summary.write_result(self.ctx.out, row)
        self.rows[trial.id] = row
        self.log(summary.short_text(row))
        return row

    def _skip(self, trial, reason: str) -> dict:
        return self._record(trial, status="skipped", reason=reason, active_s=0.0, paused_s=0.0, pauses=[])

    def run_trial(self, trial, sup: supervise.Supervisor) -> dict:
        if trial.id in self.results and summary.done(self.results, trial.id) and trial.id not in self.rerun:
            self.rows[trial.id] = self.results[trial.id]
            self.log(f"{trial.id}: already {self.results[trial.id]['status']} in this folder (--resume)")
            return self.results[trial.id]
        if self.interrupted:
            return self._skip(trial, "the run was interrupted (Ctrl+C)")
        if self.budget.left() <= 0:
            self.budget_spent = True
            return self._skip(trial, "the 5-hour cap of trial time was reached before it")
        if trial.own_staging and self.staging is not None and self.staging.started:
            self.staging.stop()                                   # it starts its own copy on the same ports
            self.log(f"{trial.id}: the trials' staging engine stopped (the trial starts its own)")
        if trial.staging and self.staging is not None and not self.staging.started and not self.ctx.staging_error:
            self.ctx.staging_error = self.staging.start() or ""   # once, before the first trial that needs it
        reason = plan.skip_reason(trial, self.checks, self.ctx)
        if reason:
            return self._skip(trial, reason)
        gpu = trial.lane == plan.GPU
        if gpu and sup.wait_free() < 0:
            return self._record(trial, status="stopped", reason="the GPU stayed busy too long before it",
                                active_s=0.0, paused_s=0.0, pauses=[])
        started = datetime.now().isoformat(timespec="seconds")
        cap_s = trial.cap_min * 60                         # the run's budget is checked beside it (supervise.py)
        log_path = self.ctx.out / f"{trial.id}.log"
        outcome = sup.run(trial.command(self.ctx), self.ctx.env(trial.staging), ROOT, log_path, cap_s,
                          trial.pause, self.ctx.engine, gpu)
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
        found = plan.COLLECTORS[trial.collect](trial, self.ctx, outcome.exit_code, log_text)
        status, reason = found["status"], ""
        if outcome.stopped:
            status = "stopped"
            reason = {"cap": f"its cap of {trial.cap_min:g} min was reached",
                      "budget": "the 5-hour cap of trial time was reached",
                      "pause": "the GPU stayed busy too long",
                      "interrupted": "the run was interrupted"}[outcome.stopped]
            self.budget_spent = self.budget_spent or outcome.stopped == "budget"
        contended = (f"{outcome.yielded} staging turn(s) were stopped for your chat: the work in flight counts as "
                     f"contended; run it again with --resume --rerun {trial.id}") if outcome.yielded else ""
        return self._record(trial, status=status, reason=reason, started=started, **outcome.as_dict(),
                            numbers=found["numbers"], text=found["text"], contended=contended,
                            log=log_path.name)

    def _cpu_lane(self) -> None:
        for trial in [trial for trial in self.trials if trial.lane == plan.CPU]:
            self.run_trial(trial, self.cpu_sup)

    def _open_cpu_lane(self) -> None:
        if self.cpu_thread is not None:
            return
        if self.parallel:
            self.cpu_thread = threading.Thread(target=self._cpu_lane, name="trials-cpu-lane", daemon=True)
            self.cpu_thread.start()
        else:
            self.cpu_thread = threading.Thread()          # the tests: the CPU lane in place, before the next trial
            self._cpu_lane()

    def _join_cpu_lane(self) -> None:
        if self.cpu_thread is not None and self.cpu_thread.is_alive():
            self.log("waiting for the CPU lane to end before a trial that measures times")
            self.cpu_thread.join()

    def run(self) -> list[dict]:
        gpu = [trial for trial in self.trials if trial.lane == plan.GPU]
        try:
            for trial in gpu:
                if trial.opens_cpu_lane:
                    self._open_cpu_lane()
                if trial.quiet:
                    self._join_cpu_lane()
                self.run_trial(trial, self.sup)
            self._open_cpu_lane()
            self._join_cpu_lane()
        except KeyboardInterrupt:
            self.interrupted = True
            self.log("interrupted: the trials left are recorded as skipped")
            for sup in (self.sup, self.cpu_sup):
                sup.abort.set()
            if self.cpu_thread is not None and self.cpu_thread.is_alive():
                self.cpu_thread.join(timeout=supervise.GRACE_S * 3)
            for trial in self.trials:
                if trial.id not in self.rows:
                    self._skip(trial, "the run was interrupted (Ctrl+C)")
        finally:
            if self.staging is not None:
                self.staging.stop()
        rows = [self.rows.get(trial.id) or self._skip(trial, "not reached") for trial in self.trials]
        summary.write_summary(self.ctx.out, rows, plan.SKIPPED_BY_OWNER, plan.PENDING_LATER, self.budget.used(),
                              self.budget.paused_s, self.budget_spent)
        return rows


def _interrupt(signum, frame):
    raise KeyboardInterrupt                                # SIGTERM ends the run like Ctrl+C: children stopped


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    import os

    if args.total_cap_h > TOTAL_CAP_H or args.total_cap_h <= 0:
        raise SystemExit(f"--total-cap-h: at most {TOTAL_CAP_H:g} hours (the owner's rule)")
    out = ROOT / "data" / "trials" / args.date
    ctx = plan.Ctx(out=out, work=STAGING_ROOT / "trials_work" / args.date, training_python=args.training_python,
                   base_model=str(Path(args.base_model).expanduser()) if args.base_model else "", model=args.model,
                   editor_model=args.editor_model, engine="(staging, 8783)" if args.dry_run else "")
    trials = [trial for trial in plan.PLAN + plan.OPTIONAL                   # an optional trial: only by --only
              if trial.id in args.only or (not args.only and trial in plan.PLAN)]
    checks = plan.preconditions(ctx, STAGING_ROOT)
    print(render_plan(trials, checks, ctx, args.total_cap_h), flush=True)
    if args.dry_run:
        return 0
    results = summary.load_results(out) if args.resume else {}
    if out.exists() and not args.resume and summary.load_results(out):
        raise SystemExit(f"{out} already holds results: add --resume (or choose another --date)")
    out.mkdir(parents=True, exist_ok=True)
    locks = [take_lock(args.gpu_lock or os.environ.get("CARLEGID_GPU_LOCK", ""), print),
             take_lock(args.staging_lock or os.environ.get("CARLEGID_STAGING_LOCK", ""), print)]
    budget = supervise.Budget(args.total_cap_h * 3600, spent_s=summary.spent_s(results))
    sup = supervise.Supervisor(budget)
    signal.signal(signal.SIGTERM, _interrupt)
    runner = Runner(ctx, trials, checks, budget, sup, staging=Staging(ctx, f"trials-{args.date}",
                                                                      out / "staging.log"),
                    results=results, rerun=tuple(args.rerun))
    started = time.monotonic()
    rows = runner.run()
    for handle in reversed([lock for lock in locks if lock is not None]):
        handle.close()                                     # staging.lock first, then gpu.lock
    print(f"\nDone in {(time.monotonic() - started) / 60:.0f} min of wall time: {out / 'SUMMARY.md'}")
    return 0 if all(row["status"] in ("passed", "skipped") for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
