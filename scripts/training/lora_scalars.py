"""
UNS-10, the worker side: the run's scalars to TensorBoard event files and / or an OFFLINE Weights & Biases run, in the
run's own folder (engine/domains/science/mlresearch/training/run_logging.py chose and checked them; plan.json
"logging": {"to": ..., "every": N}). FEAT-1 (2026-11-28): the same scalars always go to <run>/metrics/history.jsonl too,
one JSON line per write ({"step", "t", scalars...}), the live charts of the Training page (GET /api/training/runs/
{handle}/history); with "none" that file is the only sink, at the same adaptive cadence (under 0.5 % of a step).

  scalars    train/loss, train/learning_rate, train/grad_norm, train/epoch, train/tokens_per_s, train/step_time_s,
             eval/loss, system/vram_allocated_mb, system/vram_device_mb, system/<kind>_temperature_c (the heat the
             supervisor reads into run.json, at most once every TEMPERATURE_EVERY_S seconds)
  cadence    a write every `every` optimizer steps (default 1); every evaluation is written. The log measures its own
             time against the training time and widens the spacing (powers of two) so that it stays under half of
             BUDGET (1 %) of a step on any machine, narrowing again down to `every` when writes get cheap.
  safety     the libraries are imported lazily, only for the sinks chosen; one that cannot be opened or fails prints
             one line and is dropped: logging never stops a training run. W&B runs with WANDB_MODE=offline (forced,
             and mode="offline"), its config / cache / data folders inside the run folder, no console capture, no
             git or code saving, no system-stats thread.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable

BUDGET = 0.01                      # the share of a training step the logging may cost
TARGET = BUDGET / 2                # what the cadence aims at: half the budget, the rest is the margin
MAX_EVERY = 4096
TEMPERATURE_EVERY_S = 5.0
SMOOTHING = 0.2                    # exponential average of the write cost and the step time
PROJECT = "carlegid-lora"
TRAIN_KEYS = {"loss": "train/loss", "learning_rate": "train/learning_rate", "grad_norm": "train/grad_norm",
              "epoch": "train/epoch"}
EVAL_KEYS = {"eval_loss": "eval/loss"}


# --------------------------------------------------------------------------- #
# The sinks (each imports its library when it is opened)
# --------------------------------------------------------------------------- #

class TensorBoardSink:
    name = "tensorboard"

    def __init__(self, folder: Path):
        try:
            from torch.utils.tensorboard import SummaryWriter
        except ImportError:                          # torch's writer needs the tensorboard package
            from tensorboardX import SummaryWriter
        folder.mkdir(parents=True, exist_ok=True)
        self.writer = SummaryWriter(log_dir=str(folder), flush_secs=30)

    def write(self, step: int, scalars: dict[str, float]) -> None:
        for tag, value in scalars.items():
            self.writer.add_scalar(tag, value, step)

    def close(self) -> None:
        self.writer.flush()
        self.writer.close()


class HistorySink:
    """metrics/history.jsonl: one line per write, flushed at once (the page reads it while the run goes on)."""
    name = "history"

    def __init__(self, run_dir: Path):
        folder = Path(run_dir) / "metrics"
        folder.mkdir(parents=True, exist_ok=True)
        self.handle = open(folder / "history.jsonl", "a", encoding="utf-8", buffering=1)   # line-buffered

    def write(self, step: int, scalars: dict[str, float]) -> None:
        self.handle.write(json.dumps({"step": int(step), "t": round(time.time(), 2), **scalars},
                                     separators=(",", ":")) + "\n")

    def close(self) -> None:
        self.handle.close()


def offline_environment(folder: Path, environ: dict) -> None:
    """W&B never goes online and keeps every file it writes inside the run folder."""
    environ["WANDB_MODE"] = "offline"
    for name, sub in (("WANDB_DIR", ""), ("WANDB_CONFIG_DIR", ".config"), ("WANDB_CACHE_DIR", ".cache"),
                      ("WANDB_DATA_DIR", ".data")):
        environ[name] = str(folder / sub) if sub else str(folder)
    environ.setdefault("WANDB_SILENT", "true")
    environ["WANDB_DISABLE_GIT"] = "true"
    environ["WANDB_DISABLE_CODE"] = "true"


def wandb_settings(wandb: Any) -> Any:
    """Settings without the console capture and the system-stats thread, under the names of each W&B release."""
    base = {"console": "off", "disable_git": True, "save_code": False}
    for extra in ({"x_disable_stats": True}, {"_disable_stats": True}, {}):
        try:
            return wandb.Settings(**base, **extra)
        except Exception:                            # a release without that field
            continue
    return None


class WandbSink:
    name = "wandb_offline"

    def __init__(self, folder: Path, run_name: str, config: dict):
        folder.mkdir(parents=True, exist_ok=True)
        offline_environment(folder, os.environ)      # before the import: W&B reads them at import and at init
        import wandb

        self.run = wandb.init(mode="offline", dir=str(folder), project=PROJECT, name=run_name, config=config,
                              settings=wandb_settings(wandb))

    def write(self, step: int, scalars: dict[str, float]) -> None:
        self.run.log(scalars, step=step)

    def close(self) -> None:
        self.run.finish()


# --------------------------------------------------------------------------- #
# The log and its cadence
# --------------------------------------------------------------------------- #

class ScalarLog:
    def __init__(self, sinks: list, every: int = 1, clock: Callable[[], float] = time.perf_counter):
        self.sinks, self.minimum, self.every, self._clock = list(sinks), max(1, int(every)), max(1, int(every)), clock
        self.spent = self.trained = 0.0               # seconds: logging, training
        self.writes = 0
        self._cost: float | None = None
        self._step: float | None = None

    def due(self, step: int) -> bool:
        return bool(self.sinks) and step % self.every == 0

    def step_time(self, seconds: float) -> None:
        self.trained += seconds
        self._step = seconds if self._step is None else self._step + SMOOTHING * (seconds - self._step)

    def charge(self, seconds: float) -> None:
        """Time the log's hooks spent outside write() (timing, reading the scalars)."""
        self.spent += seconds

    def write(self, step: int, scalars: dict[str, float]) -> float:
        """Every sink gets the scalars; returns the seconds it took (already counted in `spent`)."""
        start = self._clock()
        for sink in list(self.sinks):
            try:
                sink.write(step, scalars)
            except Exception as exc:                 # a broken sink is dropped, the training goes on
                print(f"Training log {sink.name} stopped: {exc}", flush=True)
                self.sinks.remove(sink)
        cost = self._clock() - start
        self.spent += cost
        self.writes += 1
        self._cost = cost if self._cost is None else self._cost + SMOOTHING * (cost - self._cost)
        self._adapt()
        return cost

    def _adapt(self) -> None:
        if not self._step or self._cost is None:
            return
        wanted, every = self._cost / (TARGET * self._step), self.minimum
        while every < wanted and every < MAX_EVERY:
            every *= 2
        self.every = every

    def overhead(self) -> float:
        return self.spent / self.trained if self.trained > 0 else 0.0

    def close(self) -> None:
        for sink in self.sinks:
            try:
                sink.close()
            except Exception as exc:
                print(f"Training log {sink.name}: not closed cleanly ({exc})", flush=True)
        self.sinks = []


def open_sinks(run_dir: Path, target: str, run_name: str, config: dict) -> list:
    from engine.domains.science.mlresearch.training import run_logging

    opened = []
    for sink in run_logging.sinks(target):
        folder = run_logging.sink_folder(run_dir, sink)
        try:
            opened.append(TensorBoardSink(folder) if sink == run_logging.TENSORBOARD else
                          WandbSink(folder, run_name, config))
        except Exception as exc:                     # ImportError included: the plan said what to install
            print(f"Training log {sink} not opened: {exc}", flush=True)
    return opened


# --------------------------------------------------------------------------- #
# What is logged
# --------------------------------------------------------------------------- #

def run_config(job: dict) -> dict:
    """The W&B run's config: the plan's main numbers and the owner's overrides."""
    plan = job.get("plan") or {}
    keys = ("method", "backend", "device", "dtype", "lora_rank", "lora_alpha", "learning_rate", "batch_size",
            "grad_accum", "seq_len", "epochs", "optim")
    return {"base_model": Path(str(job.get("base_model") or "")).name, "seed": job.get("seed"),
            **{key: plan[key] for key in keys if plan.get(key) is not None}, **(job.get("hyper") or {})}


class Temperatures:
    """The supervisor's latest heat (run.json "temperatures"), read at most every TEMPERATURE_EVERY_S seconds."""

    def __init__(self, run_dir: Path, clock: Callable[[], float] = time.monotonic):
        self.path, self._clock, self._at, self.values = Path(run_dir) / "run.json", clock, None, {}

    def read(self) -> dict[str, float]:
        now = self._clock()
        if self._at is None or now - self._at >= TEMPERATURE_EVERY_S:
            self._at = now
            try:
                found = json.loads(self.path.read_text(encoding="utf-8")).get("temperatures") or {}
            except (OSError, ValueError, AttributeError):
                found = {}
            self.values = {f"system/{str(kind).lower()}_temperature_c": float(value) for kind, value in found.items()
                           if isinstance(value, (int, float))}
        return self.values


def train_scalars(logs: dict, extra: dict) -> dict[str, float]:
    found = {tag: float(logs[key]) for key, tag in TRAIN_KEYS.items() if isinstance(logs.get(key), (int, float))}
    return {**found, **extra}


def step_extras(meter: Any, seconds: float) -> dict[str, float]:
    extras = {"train/step_time_s": seconds}
    tokens = getattr(meter, "last_tokens", 0)
    if seconds > 0 and tokens:
        extras["train/tokens_per_s"] = tokens / seconds
    for tag, value in (("system/vram_allocated_mb", getattr(meter, "last_allocated", None)),
                       ("system/vram_device_mb", getattr(meter, "last_used", None))):
        if value is not None:
            extras[tag] = float(value)
    return extras


# --------------------------------------------------------------------------- #
# The Trainer callback (built on the worker's TrainerCallback class: transformers is not imported here)
# --------------------------------------------------------------------------- #

def callbacks(base: type, run_dir: Path, job: dict, meter: Any, clock: Callable[[], float] = time.perf_counter) -> list:
    """One callback that writes the scalars of the chosen steps and every evaluation: always to metrics/history.jsonl
    (the live charts, FEAT-1), and to TensorBoard / offline W&B when the run asked for them."""
    settings = job.get("logging") or {}
    target = str(settings.get("to") or "none")
    sinks = [] if target == "none" else open_sinks(Path(run_dir), target, Path(run_dir).name, run_config(job))
    try:
        sinks.insert(0, HistorySink(Path(run_dir)))
    except OSError as exc:                           # the charts are missing, the training goes on
        print(f"Training history not opened: {exc}", flush=True)
    if not sinks:
        return []
    log, heat = ScalarLog(sinks, int(settings.get("every") or 1), clock), Temperatures(run_dir)
    pending: dict[str, float] = {}

    class ScalarCallback(base):
        last = None

        def on_train_begin(self, args, state, control, **_):
            self.last = clock()

        def on_step_end(self, args, state, control, **_):
            now = clock()
            seconds, self.last = now - (self.last or now), now
            log.step_time(seconds)
            if log.due(state.global_step):
                pending.clear()
                pending.update(step_extras(meter, seconds))
                pending.update(heat.read())
            log.charge(clock() - now)                        # every hook's time counts, not only the writes

        def on_log(self, args, state, control, logs=None, **_):
            start, written = clock(), 0.0
            logs = logs or {}
            evaluated = {tag: float(logs[key]) for key, tag in EVAL_KEYS.items() if isinstance(logs.get(key), (int, float))}
            if evaluated:
                written = log.write(state.global_step, evaluated)
            elif pending and "loss" in logs:
                written = log.write(state.global_step, train_scalars(logs, pending))
                pending.clear()
            log.charge(clock() - start - written)

        def on_train_end(self, args, state, control, **_):
            print(f"Training log: {log.writes} writes, every {log.every} step(s), {log.overhead() * 100:.3f} % of "
                  f"the training time", flush=True)
            log.close()

    return [ScalarCallback()]
