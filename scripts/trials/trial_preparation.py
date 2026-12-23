"""
The trials' preparation (scripts/trials/run_all.py), outside the 5 hours of trial time: which steps a run needs, how
long they are expected to take, and how long they took.

  samples     the screens' sample files (screen_samples.make_all: documents, clips, the synthetic voices), in
              <work>/samples, made once per --date: the screens trials and gpu-benches read them
  yarn_gguf   the Qwen3-1.7B GGUF written from --base-model (hf_to_gguf.py, CPU): YaRN's screen and the self-calibration
  cpu_extra   agent A's step (plan_cpu_extra.prepare: the stand-in and bench container images, pulled or built): its
              own trials only

A trial names the steps it reads (trial_plan.Trial.prepares; agent A's trials need cpu_extra); a run prepares only the
union of its trials' steps. Until 2026-12-23 every run that was not only the waiting trials prepared everything: the
inf7-decode run (it reads only the --base-model folder) spent its whole 8-minute cap on 7 min of samples and the GGUF,
and measured nothing.

ESTIMATE_MIN: minutes measured on this computer (the timestamps of 2026-12-23-inf7's work folder: the samples 01:00:05
-> 01:07:07, the 1.8 GB GGUF written 01:07:15 -> 01:07:58), an image step with every image already here; a step whose
output is already there takes seconds. The run prints each step's real time and keeps it in RUN_STATE.json and
SUMMARY.md, apart from the trial time, so a scheduler sizes its cap as preparation + the trials' caps.
"""

from __future__ import annotations

import time
from typing import Callable, Iterable

SAMPLES, YARN_GGUF, CPU_EXTRA = "samples", "yarn_gguf", "cpu_extra"
STEPS = (SAMPLES, YARN_GGUF, CPU_EXTRA)                     # in the order they run
ESTIMATE_MIN = {SAMPLES: 7.0, YARN_GGUF: 1.0, CPU_EXTRA: 1.0}
RUNNER_OVERHEAD_MIN = 1.0       # the runner before the first trial: the preconditions, the plan, the locks (measured
                                # with --dry-run, a few seconds; rounded up for Ollama or podman answering slowly)


def steps_for(trials: Iterable, extra_ids: Iterable[str] = ()) -> tuple[str, ...]:
    """The preparation steps these trials need, in run order (agent A's trials: cpu_extra)."""
    extra = set(extra_ids)
    wanted = {step for trial in trials for step in getattr(trial, "prepares", ())}
    if any(trial.id in extra for trial in trials):
        wanted.add(CPU_EXTRA)
    return tuple(step for step in STEPS if step in wanted)


def estimate_min(steps: Iterable[str]) -> float:
    return round(sum(ESTIMATE_MIN.get(step, 1.0) for step in steps), 1)


def wall_min(steps: Iterable[str], trials_cap_min: float) -> float:
    """The wall time a scheduler should allow: the runner, the preparation, the trials' caps."""
    return round(RUNNER_OVERHEAD_MIN + estimate_min(steps) + trials_cap_min, 1)


def plan_line(steps: tuple[str, ...], trial_ids: Iterable[str]) -> str:
    if not steps:
        return f"Preparation: none needed by these trials ({', '.join(trial_ids)})"
    return (f"Preparation (outside the 5 hours): {', '.join(f'{step} ~{ESTIMATE_MIN.get(step, 1.0):g} min' for step in steps)}"
            f" (about {estimate_min(steps):g} min)")


def run(steps: tuple[str, ...], actions: dict[str, Callable[[], str]], log=print,
        clock: Callable[[], float] = time.monotonic) -> dict[str, dict]:
    """{step: {"why": '' done | why not, "seconds"}} for each step, run in order and timed; an action that raises is
    its why."""
    found: dict[str, dict] = {}
    for step in steps:
        started = clock()
        try:
            why = actions[step]() or ""
        except Exception as exc:                                # noqa: BLE001 - one step's failure is its why
            why = f"{type(exc).__name__}: {exc}"
        found[step] = {"why": why, "seconds": round(clock() - started, 1)}
        log(f"prepare {step}: {why or 'done'} in {found[step]['seconds'] / 60:.1f} min")
    if steps:
        log(f"Preparation took {total_s(found) / 60:.1f} min (outside the 5 hours, not trial time)")
    return found


def total_s(found: dict[str, dict]) -> float:
    return round(sum(float(row.get("seconds") or 0) for row in found.values()), 1)


def summary_line(found: dict[str, dict] | None) -> str:
    """SUMMARY.md's line ('' when the run kept no record of its preparation)."""
    if found is None:
        return ""
    if not found:
        return "Preparation: none needed by these trials."
    parts = ", ".join(f"{step} {row['seconds'] / 60:.1f} min" + (f" ({row['why']})" if row.get("why") else "")
                      for step, row in found.items())
    return f"Preparation (outside the 5 hours, before the first trial): {total_s(found) / 60:.1f} min: {parts}."
