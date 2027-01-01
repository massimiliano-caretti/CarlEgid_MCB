"""
Fold-over designs of coding_vs_openhands.py (split out by size): several settings measured in ONE run, each task run
twice, once with a configuration and once with its complement (every setting the other way round).

A plan's `design`:

    design:
      kind: fold_over
      factors: {D: {key: agent.decode_diet, on_value: '"auto"', off_value: '"off"', metric: generated_tokens}}
      blocks:                                   # per block its tasks and its two arms (frozen.carlegid_arms)
        - {arms: [carlegid_off, carlegid_dptc], tasks: [t1, t2, t3, t4]}

What problems() demands, so that the analysis (coding_vs_openhands_effects.py) means what it says:
  - the two arms of a block are complementary in every factor: a task's difference then holds no overall level of the
    task and no interaction of two settings (both cancel); it holds the main effects and the three-way interactions;
  - the factors' signs over the blocks are orthogonal columns: each main effect is estimated clear of the others;
  - the blocks are the same even size: inside a block the first half of the tasks runs arms[0] first and the second
    half arms[1] first (steps(): arms[0] on the first half, arms[1] on all, arms[0] on the second half).
Why the order is balanced INSIDE each block and not between blocks: with as many settings as blocks the sign columns
span every pattern over the blocks, so "which arm of the block goes first" always coincides, wholly or in part, with
some setting. Inside a block it coincides with none; the price is one more restart of the staging copy per block.

balanced_blocks() deals the tasks to the blocks before any run: seeded, one task of each kind per block, the past
results spread as evenly as possible. The plan keeps its inputs (design.assignment), so a test deals them again.
Pure: no import of the harness, nothing started.
"""

from __future__ import annotations

import itertools
import random

KIND = "fold_over"
METRICS = {"resolved": "higher", "generated_tokens": "lower", "seconds": "lower", "false_done": "lower"}
THRESHOLDS = ("max_resolved_loss", "max_false_done_rise", "min_pairs")


def of(plan: dict) -> dict | None:
    """The plan's design (None: every arm runs every task, as in every other plan)."""
    return plan.get("design") or None


def steps(block: dict) -> list[tuple[str, list[str]]]:
    """[(arm, its tasks)] in the order they run: arms[0] on the first half, arms[1] on all, arms[0] on the second."""
    (first, second), tasks = block["arms"], list(block["tasks"])
    half = len(tasks) // 2
    return [(first, tasks[:half]), (second, tasks), (first, tasks[half:])]


def assigned(plan: dict) -> dict[str, list[str]]:
    """The tasks each arm runs, in the plan's order."""
    return {arm: list(block["tasks"]) for block in plan["design"]["blocks"] for arm in block["arms"]}


def arm_plan(plan: dict, arm: str) -> dict:
    """The plan as one arm sees it: its task order holds only the tasks it runs (the arm's recorded identity)."""
    if not of(plan):
        return plan
    return {**plan, "stopping": {**plan["stopping"], "task_order": assigned(plan)[arm]}}


def per_arm(plan: dict, function, rows: dict, done: list[str]) -> dict:
    """function(rows, tasks) (one entry per arm: totals, descriptive) over the tasks each arm was asked: with a design
    a task an arm never had is not "not measured". Without a design, function(rows, done) as before."""
    if not of(plan):
        return function(rows, done)
    found: dict = {}
    for arm, tasks in assigned(plan).items():
        found.update(function({arm: rows.get(arm, {})}, tasks))
    return found


def per_task(plan: dict, function, rows: dict, done: list[str]) -> dict:
    """function(rows, tasks) (one entry per task) with each task's own two arms only."""
    if not of(plan):
        return function(rows, done)
    found: dict = {}
    for block in plan["design"]["blocks"]:
        found.update(function({arm: rows.get(arm, {}) for arm in block["arms"]}, list(block["tasks"])))
    return found


def signs(plan: dict) -> dict[str, list[int]]:
    """factor -> per block +1 (on) or -1 (off) in the block's FIRST arm (the second is its complement)."""
    sets = plan["frozen"]["carlegid_arms"]
    return {name: [_sign(factor, sets[block["arms"][0]]) for block in plan["design"]["blocks"]]
            for name, factor in plan["design"]["factors"].items()}


def _sign(factor: dict, items: list[str]) -> int:
    """+1 / -1 as the arm's settings turn the factor on / off; 0 when they name neither."""
    key = factor["key"]
    return 1 if f"{key}={factor['on_value']}" in items else -1 if f"{key}={factor['off_value']}" in items else 0


def problems(plan: dict) -> list[str]:
    """What is wrong with the plan's design ([] = none, or valid)."""
    design = of(plan)
    if design is None:
        return [] if plan["analysis"]["test"] != "factorial" else ["analysis.test factorial needs a design"]
    factors, blocks = design.get("factors"), design.get("blocks")
    if design.get("kind") != KIND or not isinstance(factors, dict) or not factors or not isinstance(blocks, list) \
            or not all(isinstance(f, dict) and all(isinstance(f.get(k), str) for k in ("key", "on_value", "off_value"))
                       and f.get("metric") in METRICS for f in factors.values()) \
            or not all(isinstance(b, dict) and isinstance(b.get("arms"), list) and len(b["arms"]) == 2
                       and isinstance(b.get("tasks"), list) and b["tasks"] for b in blocks):
        return [f"design: {{kind: {KIND}, factors: {{name: {{key, on_value, off_value, metric: one of "
                f"{tuple(METRICS)}}}}}, blocks: [{{arms: [two], tasks}}]}}"]
    found, arms = [], [arm for block in blocks for arm in block["arms"]]
    order, sets = [task for block in blocks for task in block["tasks"]], plan["frozen"].get("carlegid_arms") or {}
    if sorted(arms) != sorted(plan["conditions"]) or set(arms) != set(sets):
        return ["design: every condition is an arm of exactly one block, with its frozen.carlegid_arms entry"]
    sizes = {len(block["tasks"]) for block in blocks}
    if len(sizes) != 1 or sizes.pop() % 2:
        found.append("design: every block the same even number of tasks (half of them run each arm first)")
    if len(set(order)) != len(order) or plan["stopping"]["task_order"] != order or plan["sample"]["n"] != len(order):
        found.append("design: the blocks' tasks, in order, are stopping.task_order, each once (sample.n of them)")
    ends = [sum(len(block["tasks"]) for block in blocks[:index + 1]) for index in range(len(blocks))]
    if plan["stopping"]["looks"] != ends[-1:] or plan["stopping"].get("blocks") != ends:
        found.append(f"design: stopping.looks {ends[-1:]} (one look, at the end) and stopping.blocks {ends}")
    if plan.get("reuse_arms"):
        found.append("design: no reused arm (every pair runs in one night)")
    if plan["analysis"]["test"] != "factorial" or not all(name in plan["thresholds"] for name in THRESHOLDS):
        found.append(f"design: analysis.test factorial and the thresholds {THRESHOLDS}")
    for block in blocks:
        for name, factor in factors.items():
            pair = [_sign(factor, sets[arm]) for arm in block["arms"]]
            if sorted(pair) != [-1, 1]:
                found.append(f"design: {name} ({factor['key']}) is not on in one of {block['arms']}, off in the other")
    if not found:
        columns = signs(plan)
        found += [f"design: {a} and {b} are not orthogonal over the blocks: their effects cannot be told apart"
                  for a, b in itertools.combinations(columns, 2)
                  if sum(x * y for x, y in zip(columns[a], columns[b]))]
    return found


def refusal(plan: dict, *, max_tasks=None, smoke="", reuse=(), live=()) -> str:
    """'' or why an option does not go with a design (a part of it no longer separates the settings)."""
    if of(plan):
        for name, given in (("--max-tasks", max_tasks), ("--smoke", smoke), ("--reuse", reuse), ("--live", live)):
            if given:
                return (f"{name}: plan {plan['id']} is a {KIND} design: only the whole of it separates its settings (a "
                        "stopped run continues with --resume)")
    return ""


def balanced_blocks(kinds: dict[str, list[str]], past: dict[str, list[float]], seed: int) -> list[list[str]]:
    """
    The tasks dealt to blocks: each kind holds as many tasks as there are blocks and gives one to each. `past`: per
    task its numbers in earlier runs; of every way to deal the tasks, those with the smallest spread between blocks
    are kept (each number scaled by its spread over the tasks), and the seed picks one of them, the order of the
    blocks and the order inside each block (which half runs arms[0] first).
    """
    groups, draw = list(kinds.values()), random.Random(seed)
    if len({len(group) for group in groups}) != 1:
        raise ValueError("every kind holds one task per block")
    columns = list(zip(*(past[task] for group in groups for task in group)))
    scale = [max(sum((x - sum(c) / len(c)) ** 2 for x in c) / len(c), 1e-9) for c in columns]
    best, kept = float("inf"), []
    for rest in itertools.product(*(itertools.permutations(group) for group in groups[1:])):
        blocks = list(zip(groups[0], *rest))
        spread = 0.0
        for index, size in enumerate(scale):
            sums = [sum(past[task][index] for task in block) for block in blocks]
            spread += sum((x - sum(sums) / len(sums)) ** 2 for x in sums) / size
        spread = round(spread, 6)
        if spread < best:
            best, kept = spread, []
        if spread == best:
            kept.append(blocks)
    blocks = [list(block) for block in draw.choice(kept)]
    draw.shuffle(blocks)
    for block in blocks:
        draw.shuffle(block)
    return blocks
