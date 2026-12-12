"""
All the trials left, in their fixed order (owner 2026-12-10/11), in ONE command, within a hard 5 hours of trial time.

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --dry-run --base-model DIR
    ~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --prepare --base-model DIR
    ~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --base-model DIR \
        [--training-python PY] [--resume] [--rerun TRIAL] [--date YYYY-MM-DD]

The plan, its caps, what each trial checks and the switches it judges: scripts/trials/trial_plan.py, plus agent A's
trials (scripts/trials/plan_cpu_extra.py, when present: its CPU trials, and its GPU trial on the shared staging
engine, whose extra settings it gives). `--dry-run` prints it all with the estimate, what is
skipped and why, what is pending for later and the preconditions. The owner launches it; an agent only runs --dry-run
and the tests (tests/tooling/test_trials_runner.py, test_trials_screens.py, with fakes).

How it runs:
  - first, outside the 5 hours, the preparation (also alone with --prepare): the screens' sample files (CPU, nothing
    downloaded), agent A's prepare step (its container images), the models checked (a missing one is never pulled);
  - the GPU trials one at a time; before each, a wait while the GPU is busy (a chat on the live CarlEgid, ComfyUI);
    while one runs and you chat, it pauses (supervise.py) and resumes when the GPU is free; paused time is not
    trial time;
  - the CPU trials beside the GPU lane, from PC-5.4 on, never beside a trial that measures times;
  - each trial has its own cap and is stopped cleanly when it is reached; the whole run stops at 5 hours of trial
    time, whatever happens (a --resume continues the same 5 hours);
  - every trial writes data/trials/<date>/<trial>.json and .txt as it ends (with "reduced" where it was shortened),
    its log beside them, and one verdict line per switch it judges in switch_verdicts.jsonl (adopt / keep_off /
    not_measured: a skipped or stopped trial's switches are not_measured with why); at the end SUMMARY.md with the
    switches in plain words, then scripts/trials/adopt.py <folder> (a dry run by default: what would be switched
    on; only its --apply writes, and only the owner adds it); agent A's cleanup removes any container a trial left;
  - the trials that need an engine use staging copies (scripts/dev/staging.py, ports 8783-8785, an EMPTY data
    folder: the owner's chats and data are never read), stopped at the end; the shared locks, when given, are
    taken gpu.lock first, then staging.lock.
Never: the source repositories, ports 8770-8779, a model download, a push.
"""

from __future__ import annotations

import argparse
import fcntl
import importlib
import inspect
import json
import signal
import subprocess
import sys
import textwrap
import threading
import time
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import supervise  # noqa: E402
import trial_collect as collect  # noqa: E402
import trial_plan as plan  # noqa: E402
import trial_summary as summary  # noqa: E402
import verdicts as vd  # noqa: E402

ROOT = plan.ROOT
TOTAL_CAP_H = 5.0
STAGING_TOOL = ROOT / "scripts" / "dev" / "staging.py"
STAGING_ROOT = Path.home() / "CarlEgid_staging"           # staging.DEFAULT_ROOT: a folder with no hidden part
ADOPT = HERE / "adopt.py"                                 # agent A's: switches on what the verdicts adopt
NO_TIME = "no time left in the 5 h"                       # an "if time remains" trial the hard stop leaves out
CPU_EXTRA = "plan_cpu_extra"                              # agent A's CPU trials and their prepare step
OLLAMA = "http://127.0.0.1:11434"


def _ollama(path: str, body: dict | None = None, base: str = OLLAMA, timeout: float = 60) -> dict:
    import urllib.request

    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read() or b"{}")


def free_ollama_gpu(log=print, call=_ollama) -> list[str]:
    """Before a GPU trial: every model Ollama holds is unloaded (keep_alive 0), whoever loaded it; nothing is stopped
    and the next request of its program loads it again. Live 2026-12-12: another application's qwen3.5:4b (4.5 GB)
    stayed in the card, and the guided training (2.3 GB usable of 8) and Z-Image (0.8 GB free) were not measured.
    The names unloaded ([] = none, or Ollama not reachable)."""
    try:
        loaded = [str(m.get("name") or m.get("model") or "") for m in call("/api/ps").get("models") or []]
    except (OSError, ValueError):
        return []
    done = []
    for name in [n for n in loaded if n]:
        try:
            call("/api/generate", {"model": name, "keep_alive": 0})
            done.append(name)
        except (OSError, ValueError) as exc:
            log(f"could not unload {name} from Ollama: {exc}")
    if done:
        log(f"Ollama models unloaded before the GPU trial: {', '.join(done)}")
    return done
# PC-2.4 live needs the pre-warm on; PC-8 A's scenario D a model name the engine calls remote and never calls: an
# endpoint on a loopback port where nothing listens, the staging copy's only remote endpoint (no list is read)
STAGING_SETS = ("residency.external_wait_s=0",                # never waits for another program (trial_staging.BENCH_SETS)
                "residency.prewarm_on_open=true", "remote_models.enabled=true",
                "remote_models.endpoints={trial-remote: {base_url: 'http://127.0.0.1:9/v1', models: [never-called], "
                "list_models: false}}")


def default_training_python() -> str:
    candidate = Path.home() / "miniforge3" / "bin" / "python"
    return str(candidate) if candidate.exists() else ""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1].strip())
    parser.add_argument("--dry-run", action="store_true", help="print the plan, the estimate and the preconditions")
    parser.add_argument("--prepare", action="store_true",
                        help="only the preparation (samples, agent A's images, the models checked), then stop")
    parser.add_argument("--resume", action="store_true", help="skip the trials already passed or failed in the folder")
    parser.add_argument("--rerun", action="append", default=[], metavar="TRIAL", help="with --resume: run it again")
    parser.add_argument("--date", default=date.today().isoformat(), help="the results folder data/trials/<date>")
    parser.add_argument("--base-model", default="", help="the local Qwen3-1.7B Hugging Face folder (never downloaded)")
    parser.add_argument("--training-python", default=default_training_python(),
                        help="the Python with torch / transformers / peft / bitsandbytes (bench_pc51)")
    parser.add_argument("--model", default="qwen3.5:9b", help="the coding model of the coding trials")
    parser.add_argument("--editor-model", default="qwen3.5:4b",
                        help="PC-2.4 live and the chat / media / engine screens: a model the live CarlEgid is not "
                             "keeping loaded")
    parser.add_argument("--samples", default="", help="the screens' sample folder (default: in the work folder)")
    parser.add_argument("--gpu-lock", default="", help="the shared GPU lock file (taken first; env CARLEGID_GPU_LOCK)")
    parser.add_argument("--staging-lock", default="", help="the shared staging lock (env CARLEGID_STAGING_LOCK)")
    parser.add_argument("--total-cap-h", type=float, default=TOTAL_CAP_H, help="never more than 5")
    parser.add_argument("--only", action="append", default=[], metavar="TRIAL", help="only these trials")
    return parser


# --------------------------------------------------------------------------- #
# Agent A's CPU trials (a guarded import: absent, the plan says so and goes on)
# --------------------------------------------------------------------------- #

def _offered(module, name: str) -> tuple:
    found = getattr(module, name, ())
    return tuple(found() if callable(found) else found)


def load_cpu_extra(import_module=importlib.import_module) -> tuple[tuple, tuple, object | None, str]:
    """(its CPU trials, its GPU trials, the module, a note for the plan). The module offers cpu_trials() and
    gpu_trials() (trial_plan.Trial specs, each on its lane); and preconditions() -> {need: {"ok", "detail"}},
    SKIP_TEXT, STAGING_SETS (the shared staging engine's extra settings), prepare(), cleanup(), estimate()."""
    try:
        module = import_module(CPU_EXTRA)
    except ImportError as exc:
        return (), (), None, (f"scripts/trials/{CPU_EXTRA}.py is not here ({exc}): agent A's trials are not in this "
                              "plan")
    offered = _offered(module, "cpu_trials") + _offered(module, "gpu_trials")
    cpu = tuple(item for item in offered if item.lane == plan.CPU)
    gpu = tuple(item for item in offered if item.lane == plan.GPU)
    return cpu, gpu, module, f"{len(cpu)} CPU and {len(gpu)} GPU trial(s) from {CPU_EXTRA}.py"


def with_extra(base: tuple, cpu: tuple, gpu: tuple) -> tuple:
    """The plan with agent A's trials in it: its CPU trials at the end of the CPU lane; a GPU trial on the shared
    staging engine right after the last one there (the shared copy is started once and stays contiguous), any other
    GPU trial at the end of the GPU lane, before the "if time remains" block."""
    order = list(base)
    for trial in gpu:
        shared = [index for index, item in enumerate(order) if item.staging and not item.own_staging]
        if trial.staging and not trial.own_staging and shared:
            order.insert(shared[-1] + 1, trial)
        else:
            gpu_rows = [index for index, item in enumerate(order) if item.lane == plan.GPU]
            later = [index for index in gpu_rows if getattr(order[index], "if_time", False)]
            order.insert(later[0] if later else (gpu_rows[-1] + 1 if gpu_rows else len(order)), trial)
    return tuple(order) + tuple(cpu)


def staging_sets(module) -> tuple[str, ...]:
    """The shared staging engine's settings: the plan's and agent A's (its GPU trial runs on that engine)."""
    return STAGING_SETS + tuple(getattr(module, "STAGING_SETS", ()) or ()) if module is not None else STAGING_SETS


def cleanup_extra(module, log=print) -> list[str]:
    """Agent A's cleanup (the containers labelled carlegid.trial=1 a trial left), at the end and on an abort."""
    function = getattr(module, "cleanup", None) if module is not None else None
    if not callable(function):
        return []
    try:
        removed = list(function() or [])
    except Exception as exc:                                    # noqa: BLE001 - the run's end is not stopped by it
        log(f"{CPU_EXTRA}.cleanup failed: {exc}")
        return []
    if removed:
        log(f"containers left by a trial, removed: {', '.join(removed)}")
    return removed


def _call(function, **offered):
    """Call A's function with the keyword arguments it declares (ctx, log, ...)."""
    wanted = inspect.signature(function).parameters
    if any(item.kind == item.VAR_KEYWORD for item in wanted.values()):
        return function(**offered)
    return function(**{name: value for name, value in offered.items() if name in wanted})


def extra_preconditions(module, ctx: plan.Ctx) -> dict[str, dict]:
    function = getattr(module, "preconditions", None) if module is not None else None
    if not callable(function):
        return {}
    try:
        return dict(_call(function, ctx=ctx) or {})
    except Exception as exc:                                    # noqa: BLE001 - a broken check is reported, not fatal
        return {"cpu_extra": {"ok": False, "detail": f"{CPU_EXTRA}.preconditions failed: {exc}"}}


# --------------------------------------------------------------------------- #
# The preparation (outside the 5 hours)
# --------------------------------------------------------------------------- #

def make_yarn_gguf(ctx: plan.Ctx, log=print, run=subprocess.run, find=None) -> str:
    """'' when the Qwen3-1.7B GGUF is there (written now from --base-model, or before), else why not. Our own writer
    (hf_to_gguf.py: no llama.cpp checkout here has convert_hf_to_gguf.py) with a Python that has the gguf package;
    the Hugging Face folder is only read, nothing is downloaded or installed."""
    out = ctx.yarn_gguf()
    if out.is_file():
        return ""
    if not ctx.base_model or not (Path(ctx.base_model) / "config.json").is_file():
        return "no Qwen3-1.7B Hugging Face folder (--base-model) to convert"
    import hf_to_gguf
    python = (find or hf_to_gguf.find_python)()
    if not python:
        return ("no Python here has gguf, safetensors, torch and numpy (checked this one, ~/miniforge3 and its "
                "environments); nothing is installed")
    log(f"writing {out} from {ctx.base_model} with {python} (a few minutes, CPU)")
    try:
        done = run([python, str(HERE / "hf_to_gguf.py"), "--model", ctx.base_model, "--out", str(out)],
                   cwd=str(ROOT), capture_output=True, text=True, timeout=1800)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"hf_to_gguf.py: {exc}"
    if done.returncode != 0 or not out.is_file():
        return f"hf_to_gguf.py exited {done.returncode}: {(done.stderr or done.stdout or '')[-300:]}"
    return ""


def prepare(ctx: plan.Ctx, module, log=print, make_samples=None, make_gguf=None) -> dict[str, str]:
    """{step: '' done | why not}: the samples (CPU, nothing downloaded), the Qwen3-1.7B GGUF (written from
    --base-model), agent A's prepare step (its container images, pulled), never a model (the preconditions say which
    is missing)."""
    if make_samples is None:
        import screen_samples
        make_samples = screen_samples.make_all
    found: dict[str, str] = {}
    try:
        made = make_samples(ctx.sample_dir(), ctx.python)
        missing = {name: why for name, why in made.items() if why}
        for name, why in missing.items():
            log(f"sample {name}: not made ({why}); its screens will be not_measured")
        found["samples"] = "" if not missing else f"{len(missing)} of {len(made)} not made"
    except Exception as exc:                                    # noqa: BLE001
        found["samples"] = f"{type(exc).__name__}: {exc}"
    try:
        found["yarn_gguf"] = (make_gguf or make_yarn_gguf)(ctx, log)
    except Exception as exc:                                    # noqa: BLE001
        found["yarn_gguf"] = f"{type(exc).__name__}: {exc}"
    function = getattr(module, "prepare", None) if module is not None else None
    if callable(function):
        try:
            found[CPU_EXTRA] = _failures(_call(function, ctx=ctx, log=log))
        except Exception as exc:                                # noqa: BLE001
            found[CPU_EXTRA] = f"{type(exc).__name__}: {exc}"
    else:
        found[CPU_EXTRA] = "absent: nothing to pull"
    for step, why in found.items():
        log(f"prepare {step}: {why or 'done'}")
    return found


def _failures(result) -> str:
    """'' when A's prepare step went well, else what failed: {image: {"error": ...}} or {image: "why"}."""
    if not result or result is True:
        return ""
    if not isinstance(result, dict):
        return str(result)
    errors = {name: (value.get("error") if isinstance(value, dict) else value) for name, value in result.items()}
    return "; ".join(f"{name}: {why}" for name, why in errors.items() if why)


# --------------------------------------------------------------------------- #
# The dry run
# --------------------------------------------------------------------------- #

def render_plan(trials: list, checks: dict, ctx: plan.Ctx, cap_h: float, extra_note: str = "") -> str:
    times = plan.estimate(tuple(trials))
    judged = {switch for trial in trials for switch in trial.switches}
    lines = [f"Trials: {len(trials)}, results in {ctx.out}", "", "GPU lane, one at a time, in this order:"]
    for number, trial in enumerate(trials, 1):
        if trial.lane != plan.GPU:
            continue
        if trial.opens_cpu_lane:
            lines.append("  -- the CPU lane starts beside the next trial --")
        if trial.if_time and not any(t.if_time for t in trials[:number - 1]):
            lines += ["  -- if time remains: after both lanes, in this order; each runs only when the trial time "
                      "left is at least its cap, else its switches are not_measured 'no time left in the 5 h' --"]
        lines.append(_trial_line(number, trial, checks, ctx))
    lines += ["", "CPU lane, beside the GPU lane (it does not lengthen the total; it ends before a trial that "
              "measures times):"]
    for number, trial in enumerate(trials, 1):
        if trial.lane == plan.CPU:
            lines.append(_trial_line(number, trial, checks, ctx))
    if extra_note:
        lines.append(f"  ({extra_note})")
    lines += ["", f"Total: the GPU lane about {times['expected_min']} min ({times['expected_min'] / 60:.1f} h) "
              f"expected, {times['max_min']} min ({times['max_min'] / 60:.2f} h) at most (every GPU trial to its "
              f"cap, staging setup {plan.STAGING_SETUP_MIN} min included); the CPU lane {times['cpu_expected_min']} "
              f"min expected, {times['cpu_max_min']} min at most, beside it (its window before the next trial that "
              f"measures times: about {times['cpu_window_min']} min; longer, that trial waits for it). Hard stop: "
              f"{cap_h:g} h of trial time (paused time, while you use the GPU, is not counted).",
              f"If time remains: {sum(1 for t in trials if t.if_time)} trial(s), about "
              f"{times['if_time_expected_min']} min expected, {times['if_time_max_min']} min at most; with them the "
              f"run takes about {times['expected_min'] + times['if_time_expected_min']} min expected "
              f"({(times['expected_min'] + times['if_time_expected_min']) / 60:.1f} h), never past the hard stop.",
              f"Switches judged: {len(judged)} by {sum(1 for t in trials if t.switches)} trials, one verdict line "
              f"each in {vd.FILE}; at the end adopt.py (its default dry run) shows what would be switched on "
              f"({'present' if ADOPT.is_file() else 'not here yet: agent A writes it'}).",
              "", "Skipped, and why:"]
    lines += [f"  - {name}: {why}" for name, why in plan.SKIPPED_BY_OWNER]
    lines += [f"  - {trial.item} {trial.id}: {reason}" for trial in trials
              if (reason := plan.skip_reason(trial, checks, ctx))]
    lines += ["", "Pending, later:"] + ([f"  - {name}: {why}" for name, why in plan.PENDING_LATER] or ["  - none"])
    lines += ["", "Preconditions:"] + [f"  [{'ok' if row['ok'] else 'MISSING'}] {row['detail']}"
                                       for row in checks.values()]
    lines += ["", summary.NOT_CLAIMS]
    return "\n".join(lines)


def _trial_line(number: int, trial, checks: dict, ctx: plan.Ctx) -> str:
    skip = plan.skip_reason(trial, checks, ctx)
    text = (f"  {number:>2}. {trial.item:<16} {trial.id:<20} cap {trial.cap_min:>3g} min, ~{trial.estimate_min:g} min"
            f"  pause: {trial.pause if trial.lane == plan.GPU else 'none (CPU only)'}"
            + (", own staging copies" if trial.own_staging else ", shared staging" if trial.staging else "")
            + ("  [measures times: quiet]" if trial.quiet else "") + f"\n      checks: {trial.checks}")
    if trial.reduced:
        text += f"\n      REDUCED: {trial.reduced}"
    if getattr(trial, "cannot_show", ""):
        text += f"\n      cannot show: {trial.cannot_show}"
    if trial.switches:
        text += "\n" + textwrap.fill(f"judges {len(trial.switches)} switch(es): {', '.join(trial.switches)}",
                                     width=118, initial_indent="      ", subsequent_indent="        ")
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
    """The trials' shared staging copy (an empty data folder, its own ports), started once, stopped at the end."""

    def __init__(self, ctx: plan.Ctx, name: str, log_path: Path, run=subprocess.run, sets: tuple = STAGING_SETS):
        self.ctx, self.name, self.log_path, self.run, self.sets = ctx, name, log_path, run, tuple(sets)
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
        sets = [part for item in self.sets + (f"ollama.default_model={self.ctx.model}",) for part in ("--set", item)]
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
                 results: dict | None = None, rerun: tuple = (), parallel: bool = True, log=print,
                 free_gpu=None):
        self.ctx, self.trials, self.checks, self.budget, self.sup = ctx, trials, checks, budget, sup
        self.cpu_sup = cpu_sup or sup
        self.staging, self.results, self.rerun = staging, dict(results or {}), set(rerun)
        self.parallel, self.log = parallel, log
        self.free_gpu = free_gpu                                  # free_ollama_gpu in a real run; None in the tests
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
        self._verdicts(trial, row)
        self.log(summary.short_text(row))
        return row

    def _verdicts(self, trial, row: dict) -> None:
        """One line per switch the trial judges (its own verdicts, else not_measured with why)."""
        if not getattr(trial, "switches", ()):
            return
        try:
            rows = collect.trial_verdicts(trial, self.ctx, row["status"], row.get("reason", ""))
            vd.replace_trial(self.ctx.out, trial.id, rows)
        except (OSError, ValueError, KeyError) as exc:
            self.log(f"{trial.id}: its verdicts were not written ({exc})")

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
            self.ctx.staging_error = self.staging.start() or ""   # before the first trial that needs it
        reason = plan.skip_reason(trial, self.checks, self.ctx)
        if reason:
            return self._skip(trial, reason)
        gpu = trial.lane == plan.GPU
        if gpu and self.free_gpu:
            self.free_gpu(self.log)
        if gpu and sup.wait_free() < 0:
            return self._record(trial, status="stopped", reason="the GPU stayed busy too long before it",
                                active_s=0.0, paused_s=0.0, pauses=[])
        started = datetime.now().isoformat(timespec="seconds")
        cap_s = trial.cap_min * 60                         # the run's budget is checked beside it (supervise.py)
        log_path = self.ctx.out / f"{trial.id}.log"
        outcome = sup.run(trial.command(self.ctx), self.ctx.env(trial.staging), ROOT, log_path, cap_s,
                          trial.pause, self.ctx.engine, gpu)
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
        found = collect.COLLECTORS[trial.collect](trial, self.ctx, outcome.exit_code, log_text)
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

    def _if_time(self, trial) -> dict:
        """A trial of the "if time remains" block: run only when the trial time left is at least its cap."""
        left = self.budget.left()
        done = trial.id in self.results and summary.done(self.results, trial.id) and trial.id not in self.rerun
        if not done and left < trial.cap_min * 60:
            return self._skip(trial, f"{NO_TIME} ({left / 60:.0f} min left, its cap is {trial.cap_min:g} min)")
        return self.run_trial(trial, self.sup)

    def run(self) -> list[dict]:
        gpu = [trial for trial in self.trials if trial.lane == plan.GPU and not getattr(trial, "if_time", False)]
        later = [trial for trial in self.trials if getattr(trial, "if_time", False)]
        try:
            for trial in gpu:
                if trial.opens_cpu_lane:
                    self._open_cpu_lane()
                if trial.quiet:
                    self._join_cpu_lane()
                self.run_trial(trial, self.sup)
            self._open_cpu_lane()
            self._join_cpu_lane()
            for trial in later:                            # after both lanes: the CPU is quiet, times hold
                self._if_time(trial)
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
        path = summary.write_summary(self.ctx.out, rows, plan.SKIPPED_BY_OWNER, plan.PENDING_LATER,
                                     self.budget.used(), self.budget.paused_s, self.budget_spent)
        words = vd.plain_words(vd.read_all(self.ctx.out))
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write("\n## Switches\n\n" + "\n".join(f"- {line}" for line in words) + "\n")
        for line in words:
            self.log(line)
        return rows


def adopt_dry_run(out: Path, python: str, run=subprocess.run, log=print) -> int | None:
    """The last step: adopt.py on the run folder, which is a dry run unless --apply is given (it has no --dry-run
    flag): what would be switched on. None when agent A's script is not here."""
    if not ADOPT.is_file():
        log(f"scripts/trials/adopt.py is not here yet (agent A's): when it is, `python scripts/trials/adopt.py {out}` "
            "shows what would be switched on")
        return None
    log(f"\n$ adopt.py {out}   (a dry run: nothing is changed; the owner adds --apply)")
    return run([python, str(ADOPT), str(out)], cwd=str(ROOT)).returncode


def _interrupt(signum, frame):
    raise KeyboardInterrupt                                # SIGTERM ends the run like Ctrl+C: children stopped


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    import os

    if args.total_cap_h > TOTAL_CAP_H or args.total_cap_h <= 0:
        raise SystemExit(f"--total-cap-h: at most {TOTAL_CAP_H:g} hours (the owner's rule)")
    out = ROOT / "data" / "trials" / args.date
    work = STAGING_ROOT / "trials_work" / args.date
    ctx = plan.Ctx(out=out, work=work, training_python=args.training_python,
                   base_model=str(Path(args.base_model).expanduser()) if args.base_model else "", model=args.model,
                   editor_model=args.editor_model, engine="(staging, 8783)" if args.dry_run else "", date=args.date,
                   samples=Path(args.samples).expanduser() if args.samples else None)
    extra_cpu, extra_gpu, extra, extra_note = load_cpu_extra()
    ctx.skip_text = dict(getattr(extra, "SKIP_TEXT", {}) or {})
    everything = with_extra(plan.PLAN, extra_cpu, extra_gpu) + plan.OPTIONAL
    trials = [trial for trial in everything                  # an optional trial: only by --only
              if trial.id in args.only or (not args.only and trial not in plan.OPTIONAL)]
    if not args.dry_run and not args.prepare:
        if out.exists() and not args.resume and summary.load_results(out):
            raise SystemExit(f"{out} already holds results: add --resume (or choose another --date)")
    if not args.dry_run:
        print("Preparation (outside the 5 hours):", flush=True)
        prepare(ctx, extra)
    checks = {**plan.preconditions(ctx, STAGING_ROOT), **extra_preconditions(extra, ctx)}
    ctx.vision_ok = bool(checks.get("vision_model", {}).get("ok"))
    if args.prepare:
        print("\nPreconditions (a missing model is never pulled: `ollama pull` needs the owner's OK):")
        print("\n".join(f"  [{'ok' if row['ok'] else 'MISSING'}] {row['detail']}" for row in checks.values()))
        return 0
    print(render_plan(trials, checks, ctx, args.total_cap_h, extra_note), flush=True)
    if args.dry_run:
        return 0
    results = summary.load_results(out) if args.resume else {}
    out.mkdir(parents=True, exist_ok=True)
    locks = [take_lock(args.gpu_lock or os.environ.get("CARLEGID_GPU_LOCK", ""), print),
             take_lock(args.staging_lock or os.environ.get("CARLEGID_STAGING_LOCK", ""), print)]
    budget = supervise.Budget(args.total_cap_h * 3600, spent_s=summary.spent_s(results))
    sup = supervise.Supervisor(budget)
    signal.signal(signal.SIGTERM, _interrupt)
    runner = Runner(ctx, trials, checks, budget, sup, results=results, rerun=tuple(args.rerun),
                    staging=Staging(ctx, f"trials-{args.date}", out / "staging.log", sets=staging_sets(extra)),
                    free_gpu=free_ollama_gpu)
    started = time.monotonic()
    try:
        rows = runner.run()
    finally:
        cleanup_extra(extra)                               # at the end, and on an abort (Ctrl+C, SIGTERM)
    for handle in reversed([lock for lock in locks if lock is not None]):
        handle.close()                                     # staging.lock first, then gpu.lock
    print(f"\nDone in {(time.monotonic() - started) / 60:.0f} min of wall time: {out / 'SUMMARY.md'}")
    adopt_dry_run(out, ctx.python)
    return 0 if all(row["status"] in ("passed", "skipped") for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
