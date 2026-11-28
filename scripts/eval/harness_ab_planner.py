"""
The budget planner of the harness A/B: how long one task takes on each arm (the calibration formula, then the
measured times), how many tasks fit the remaining wall clock with every arm on the SAME tasks, and the order that
keeps a run cut short valid and the model loads few.

Calibration formula (seconds of one task of an arm; P = prefill tok/s, G = generation tok/s of the arm's model,
measured by the calibration; size = the task's prior minutes / REFERENCE_MINUTES):

    T(arm, task) = first_prompt / P + size * steps * (new_prompt / P + output / G + tool_s)

with the per-kind priors of PRIORS (CarlEgid's coding turn carries a large cold first prompt; a harness a small
one; CarlEgid's lean harness profile, arm L, sits between: a short method and 18 tools). As soon as an arm has finished tasks, its estimate moves to the measured seconds per size unit, shrunk
towards the formula with PRIOR_WEIGHT pseudo-tasks.

Order: the tasks are cut into blocks of k; inside a block the arms sharing loaded weights run back to back (each
arm over the block's tasks, same adapter next to each other: a warm prompt cache); each block starts with the
weights the previous one ended on (a snake), so a block boundary never reloads a model, and the arms of a group are
mirrored every other block. A run that is
stopped by the deadline loses at most the last block: every earlier block holds every arm on the same tasks.
Each run also costs GRADE_S (workspace + hidden tests). The block size minimises switches x switch cost + the
expected loss at the cutoff (half a block of every arm):

    k* = sqrt(2 * S * N / T)     S = seconds of one model switch, N = tasks, T = seconds of one task on every arm
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from harness_ab_arms import BIG_RESIDENCY, ENGINE, HARNESS, SMALL_RESIDENCY, Arm

REFERENCE_MINUTES = 4.0
PRIOR_WEIGHT = 1.0                       # pseudo-tasks of the formula in a measured mean
CAP_FACTOR, MIN_CAP_S, MAX_CAP_S = 2.5, 180.0, 1800.0
RESERVE_S = 300.0                        # kept free at the end: the last grading, the report
GRADE_S = 15.0                           # one workspace prepared + graded (hidden tests; mutants take longer)
OPTIONAL_KEEP_SHARE = 0.75               # an optional arm joins only if the tasks stay >= this share of without it


@dataclass(frozen=True)
class Speeds:
    """What the calibration measured for one set of loaded weights."""
    load_s: float                        # cold start: loading the weights (a model switch costs this)
    prefill_tps: float
    decode_tps: float


@dataclass(frozen=True)
class Prior:
    """A typical task of an arm kind, in tokens and steps (replaced by measurements as they come)."""
    first_prompt: int                    # the first request's prompt (system prompt + tool schemas), read cold
    new_prompt: int                      # new prompt tokens of each later step (the rest is in the prompt cache)
    output: int                          # tokens generated per step
    steps: int
    tool_s: float                        # seconds per step outside the model (tools, tests)


LEAN_PRIOR = "lean"                      # the prior of an ENGINE arm with the lean harness profile (Arm.profile)
PRIORS = {ENGINE: Prior(16000, 900, 220, 10, 3.0), HARNESS: Prior(3000, 900, 220, 10, 2.0),
          LEAN_PRIOR: Prior(8000, 900, 220, 9, 3.0)}


def formula_seconds(prior: Prior, speeds: Speeds, size: float = 1.0) -> float:
    prefill, decode = max(speeds.prefill_tps, 0.1), max(speeds.decode_tps, 0.1)
    return prior.first_prompt / prefill + size * prior.steps * (prior.new_prompt / prefill + prior.output / decode
                                                                + prior.tool_s)


def size_of(minutes: float) -> float:
    return max(0.25, float(minutes) / REFERENCE_MINUTES)


class Estimator:
    """Seconds per (arm, task): the formula until the arm has measured runs, then their mean per size unit."""

    def __init__(self, speeds: dict[str, Speeds], priors: dict[str, Prior] | None = None):
        self.speeds, self.priors = speeds, priors or PRIORS
        self.observed: dict[str, list[tuple[float, float]]] = {}

    def record(self, arm: Arm, seconds: float, minutes: float) -> None:
        self.observed.setdefault(arm.name, []).append((float(seconds), size_of(minutes)))

    def prior(self, arm: Arm) -> Prior:
        """The arm's prior: its harness profile's when one is given (and known), else its kind's."""
        return self.priors.get(arm.profile) if arm.profile in self.priors else self.priors[arm.kind]

    def formula(self, arm: Arm, minutes: float) -> float:
        return formula_seconds(self.prior(arm), self.speeds[arm.residency], size_of(minutes))

    def seconds(self, arm: Arm, minutes: float) -> float:
        prior = self.formula(arm, minutes)
        seen = self.observed.get(arm.name) or []
        if not seen:
            return prior
        per_size = sum(s for s, _ in seen) / sum(z for _, z in seen)
        return (len(seen) * per_size * size_of(minutes) + PRIOR_WEIGHT * prior) / (len(seen) + PRIOR_WEIGHT)


def cap_seconds(estimate: float) -> float:
    """The time cap of one run: CAP_FACTOR x its estimate, within [MIN_CAP_S, MAX_CAP_S]."""
    return min(MAX_CAP_S, max(MIN_CAP_S, CAP_FACTOR * estimate))


# --------------------------------------------------------------------------- #
# The order of the runs
# --------------------------------------------------------------------------- #

def block_size(switch_s: float, tasks: int, per_task_s: float) -> int:
    if tasks <= 0:
        return 0
    if switch_s <= 0 or per_task_s <= 0:
        return 1
    return max(1, min(tasks, round(math.sqrt(2 * switch_s * tasks / per_task_s))))


def _groups(arms: list[Arm]) -> list[list[Arm]]:
    """Arms by loaded weights (first appearance order), each group's arms ordered by adapter (stable)."""
    order: list[str] = []
    for arm in arms:
        if arm.residency not in order:
            order.append(arm.residency)
    adapters: dict[str, int] = {}
    for arm in arms:
        adapters.setdefault(arm.adapter, len(adapters))
    return [sorted((a for a in arms if a.residency == name), key=lambda a: adapters[a.adapter]) for name in order]


def schedule(task_keys: list[str], arms: list[Arm], k: int, loaded: str = "", flip_start: int = 0) -> list[tuple[str, str]]:
    """
    (task, arm name) runs in blocks of k tasks: each block starts with the weights already loaded (loaded, then
    whatever the previous block ended on), so a block boundary never reloads a model; the arms inside a weight
    group are mirrored every other block (order effects fall on every arm alike).
    """
    runs: list[tuple[str, str]] = []
    groups, current = _groups(arms), loaded
    for index, block in enumerate(blocks_of(task_keys, k)):
        ordered = sorted(groups, key=lambda group: group[0].residency != current)      # stable: loaded first
        flip = (index + flip_start) % 2 == 1
        for group in ordered:
            for arm in (list(reversed(group)) if flip else group):
                runs += [(task, arm.name) for task in block]
        current = ordered[-1][0].residency
    return runs


def blocks_of(task_keys: list[str], k: int) -> list[list[str]]:
    return [task_keys[i:i + max(1, k)] for i in range(0, len(task_keys), max(1, k))]


def switches(runs: list[tuple[str, str]], arms: dict[str, Arm], loaded: str = "") -> int:
    """Model loads of a schedule: every change of the weight group (the first load counts unless already loaded)."""
    count, current = 0, loaded
    for _, name in runs:
        if arms[name].residency != current:
            count, current = count + 1, arms[name].residency
    return count


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

@dataclass
class Plan:
    arms: list[str]
    tasks: list[str]
    block_size: int
    runs: list[tuple[str, str]]
    estimate_s: float
    switch_s: float
    switches: int
    dropped_arms: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"arms": self.arms, "tasks": self.tasks, "block_size": self.block_size, "runs": len(self.runs),
                "estimate_s": round(self.estimate_s), "switch_s": round(self.switch_s), "switches": self.switches,
                "dropped_arms": self.dropped_arms}


def _cost(task_keys: list[str], minutes: dict[str, float], arms: list[Arm], estimator: Estimator,
          switch_s: float, loaded: str) -> tuple[float, int, list[tuple[str, str]], int]:
    """(seconds, block size, runs, switches) of running these tasks on these arms."""
    per_task = sum(estimator.seconds(arm, minutes[t]) for t in task_keys for arm in arms) / max(1, len(task_keys))
    k = block_size(switch_s if len({a.residency for a in arms}) > 1 else 0.0, len(task_keys), per_task)
    runs = schedule(task_keys, arms, k, loaded)
    by_name = {arm.name: arm for arm in arms}
    loads = switches(runs, by_name, loaded)
    work = sum(estimator.seconds(by_name[a], minutes[t]) + GRADE_S for t, a in runs)
    return work + loads * switch_s, k, runs, loads


def fit(ordered: list[str], minutes: dict[str, float], arms: list[Arm], estimator: Estimator, available_s: float,
        switch_s: float, loaded: str = "") -> int:
    """The most tasks (a prefix of the balanced order) whose runs on every arm fit available_s."""
    for n in range(len(ordered), 0, -1):
        if _cost(ordered[:n], minutes, arms, estimator, switch_s, loaded)[0] <= available_s:
            return n
    return 0


def make_plan(ordered: list[str], minutes: dict[str, float], arms: list[Arm], estimator: Estimator,
              available_s: float, switch_s: float, *, min_tasks: int = 1, loaded: str = "",
              reserve_s: float = RESERVE_S) -> Plan:
    """
    The required arms always; each optional arm (in the given order) only if the tasks that still fit stay at least
    min_tasks (one per category) and OPTIONAL_KEEP_SHARE of the tasks without it. Then the largest balanced prefix.
    """
    budget = max(0.0, available_s - reserve_s)
    chosen = [arm for arm in arms if arm.required]
    dropped: dict[str, str] = {}
    fitted = fit(ordered, minutes, chosen, estimator, budget, switch_s, loaded) if chosen else 0
    for arm in (a for a in arms if not a.required):
        with_it = fit(ordered, minutes, chosen + [arm], estimator, budget, switch_s, loaded)
        needed = max(min_tasks, math.ceil(OPTIONAL_KEEP_SHARE * fitted), 1)
        if with_it >= needed:
            chosen, fitted = chosen + [arm], with_it
        else:
            dropped[arm.name] = (f"budget: with it {with_it} task(s) fit, an optional arm needs {needed} "
                                 f"(one per category and {OPTIONAL_KEEP_SHARE:.0%} of the {fitted} without it)")
    chosen = [arm for arm in arms if arm in chosen]                       # the caller's order
    tasks = ordered[:fitted]
    seconds, k, runs, loads = _cost(tasks, minutes, chosen, estimator, switch_s, loaded) if tasks else (0.0, 0, [], 0)
    return Plan([a.name for a in chosen], tasks, k, runs, seconds, switch_s, loads, dropped)


def scenario_table(tasks_ordered: list[str], minutes: dict[str, float], arms: list[Arm], budget_s: float,
                   calibration_s: float, scenarios: list[tuple[float, float, float]], today: Speeds,
                   min_tasks: int = 1) -> list[dict]:
    """Planned tasks per arm for hypothetical 27B speeds (decode tok/s, prefill tok/s, load s): the report's table."""
    rows = []
    for decode, prefill, load in scenarios:
        speeds = {BIG_RESIDENCY: Speeds(load, prefill, decode), SMALL_RESIDENCY: today}
        plan = make_plan(tasks_ordered, minutes, arms, Estimator(speeds), budget_s - calibration_s,
                         max(load, today.load_s), min_tasks=min_tasks)
        rows.append({"decode_tps": decode, "prefill_tps": prefill, "load_s": load, "tasks": len(plan.tasks),
                     "arms": plan.arms, "dropped": plan.dropped_arms, "block_size": plan.block_size,
                     "estimate_min": round(plan.estimate_s / 60)})
    return rows
