"""
The plan side of coding_vs_openhands.py (split out by size): the harness's fixed facts, what a plan's fields say (its
arms, blocks, settings, context, suite, extra models, reused arms) and how long a run can take (--dry-run).

Several CarlEgid arms in one run (frozen.carlegid_arms): each arm named carlegid_<name> in the conditions gets the
plan's frozen.carlegid_sets plus its own settings; the staging copy is started again with an arm's settings when the
arm before it had others (RESTAGE_S each, counted in the length). The lean arm (carlegid_lean) keeps the plan's settings
and is asked per turn, as before.
Blocks (stopping.blocks, optional): the arms' order alternates per block; without it the blocks are the looks. A run
stops only at a look, so a plan with one look and two blocks alternates the arms and never stops early.
Designs (design, coding_vs_openhands_design.py): each block names its own two arms and tasks; plan_steps() is the one
place that says which arm runs which tasks, in what order, for every plan.
A plan's own limit (stopping.max_minutes, optional; default the owner's 5 h): --dry-run judges the length against it, a
plan whose very longest run passes it is refused, and a run starts no step that could end after it.
Reused arms (reuse_arms, coding_vs_openhands_reuse.py): not run, so not counted in the length.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import coding_vs_openhands_design as designs  # noqa: E402
import openhands_runs as oh  # noqa: E402
from coding_bench_tasks import load_tasks  # noqa: E402
from coding_vs_openhands_rows import ARMS  # noqa: E402

LEAN_ARM = "carlegid_lean"                # G2.1: CarlEgid with the lean coding mode on for every turn
MINIMAL_ARM = "minimal_loop"              # BENCH-HONEST: the same model through scripts/bench/minimal_loop.py
OLLAMA_URL = "http://127.0.0.1:11434"     # the Ollama every arm uses (the proxy forwards OpenHands' calls to it)
MODEL = "qwen3.5:9b"
# ollama.keep_alive: staging's 2m (scripts/dev/staging.py) unloads the embedding model during a 5-minute task, and the
# next task then loses 10-20 s before its first step; real use has 30m. Part of a CarlEgid arm's identity: one recorded
# before 2026-12-25 (2m) is never reused.
def staging_sets(model: str = MODEL) -> tuple[str, ...]:
    """The staging copy's settings of every CarlEgid arm: one model for the whole turn."""
    return ('agent.escalation="off"', f'router.agent_model="{model}"', f'router.conversation_model="{model}"',
            f'agent.specialists.coder.model="{model}"', f'ollama.title_model="{model}"', 'ollama.keep_alive="10m"')


STAGING_SETS = staging_sets()
IMAGE = "ghcr.io/openhands/agent-canvas:1.46.0"
TOOL_NAME = "openhands-1.46.0"
OPENHANDS_ENV = ("VITE_ENABLE_BROWSER_TOOLS=false",)      # the container's settings beside its session key
CONTEXT_CHOICES = (8192, 16384, 32768, 65536)   # the staging engine's context choices (memory_planner CONTEXT_CHOICES)
DEFAULT_NUM_CTX = 32768                 # the proxy's starting context when the plan names none
START_S = 240.0                         # staging copy, proxy and container (ca0-trials4: about 4 minutes)
RESTAGE_S = 60.0                        # the staging copy stopped and started with another arm's settings (5 s seen)
CARLEGID_GRACE_S = 120.0                # coding_bench_turns.STOP_GRACE_S: the stream may end this long after a stop
OWNER_LIMIT_S = 5 * 3600.0              # the owner's limit for all trials together (2026-12-10)
ARM_NAME = re.compile(r"^carlegid_[a-z0-9_]+$")


# --------------------------------------------------------------------------- #
# The plan's arms and blocks
# --------------------------------------------------------------------------- #

def plan_arms(plan: dict) -> tuple[str, ...]:
    """The plan's conditions, in its order (ca0-* plans: carlegid, openhands)."""
    return tuple(plan.get("conditions") or ARMS)


def primary_pair(plan: dict) -> tuple[str, str]:
    """(arm, baseline): the first condition that is not the baseline, against the baseline."""
    arms = plan_arms(plan)
    baseline = plan.get("baseline") or arms[-1]
    return next(arm for arm in arms if arm != baseline), baseline


def arm_order(index: int, arms: tuple[str, ...] = ARMS) -> tuple[str, ...]:
    """The plan's first arm first in blocks 1, 3...; the order reversed in blocks 2, 4..."""
    return arms if index % 2 == 0 else arms[::-1]


def block_sizes(plan: dict) -> list[int]:
    """Where each block ends: stopping.blocks when the plan names them, else its looks."""
    stopping = plan["stopping"]
    sizes = stopping.get("blocks") or stopping["looks"]
    if sizes != sorted(set(sizes)) or not all(isinstance(size, int) and size > 0 for size in sizes) or \
            sizes[-1] != stopping["looks"][-1] or not set(stopping["looks"]) <= set(sizes):
        raise ValueError(f"stopping.blocks {sizes!r}: increasing, holding every look, the last the whole sample")
    return list(sizes)


def first_tasks(plan: dict, count: int | None) -> dict:
    """The plan cut to the first `count` tasks of its order (--max-tasks): its looks (and blocks) up to there, the last
    at `count`; the result records runs_planned as the plan's n, so a cut run is never reported complete."""
    order = plan["stopping"]["task_order"]
    if not count or count >= len(order):
        return plan
    if designs.of(plan):
        raise ValueError(designs.refusal(plan, max_tasks=count))
    cut = {**plan["stopping"], "task_order": order[:count],
           "looks": sorted({look for look in plan["stopping"]["looks"] if look < count} | {count})}
    if plan["stopping"].get("blocks"):
        cut["blocks"] = sorted({size for size in plan["stopping"]["blocks"] if size < count} | {count})
    return {**plan, "stopping": cut}


def blocks(plan: dict) -> list[list[str]]:
    order, start, found = plan["stopping"]["task_order"], 0, []
    for size in block_sizes(plan):
        found.append(order[start:size])
        start = size
    return found


def plan_steps(plan: dict, arms: tuple[str, ...], plan_blocks: list[list[str]] | None = None) \
        -> list[list[tuple[str, list[str]]]]:
    """Per block, the (arm, its tasks) to run, in order: every arm on the block's tasks, the order alternating, or
    the design's own steps."""
    if designs.of(plan):
        return [designs.steps(block) for block in plan["design"]["blocks"]]
    return [[(arm, block) for arm in arm_order(index, arms)]
            for index, block in enumerate(blocks(plan) if plan_blocks is None else plan_blocks)]


def plan_limit_s(plan: dict) -> float:
    """stopping.max_minutes in seconds, else the owner's limit for all trials together."""
    minutes = plan["stopping"].get("max_minutes")
    if minutes is None:
        return OWNER_LIMIT_S
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not 0 < minutes * 60 <= OWNER_LIMIT_S:
        raise ValueError(f"stopping.max_minutes {minutes!r}: minutes, at most the owner's {OWNER_LIMIT_S / 60:.0f}")
    return minutes * 60.0


# --------------------------------------------------------------------------- #
# The plan's frozen facts
# --------------------------------------------------------------------------- #

def plan_num_ctx(plan: dict) -> int | None:
    """frozen.num_ctx: the context both arms start from (None: CarlEgid's own choice, the proxy's 32,768)."""
    value = (plan.get("frozen") or {}).get("num_ctx")
    if value is None:
        return None
    if value not in CONTEXT_CHOICES:
        raise ValueError(f"frozen.num_ctx {value!r}: one of {CONTEXT_CHOICES} (the engine's context choices)")
    return int(value)


SET_ITEM = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)+=\S.*$")


def _checked_sets(items, where: str) -> tuple[str, ...]:
    if not isinstance(items, list) or not all(isinstance(item, str) and SET_ITEM.match(item) for item in items):
        raise ValueError(f"{where} {items!r}: a list of 'dotted.key=VALUE'")
    return tuple(items)


def plan_sets(plan: dict) -> tuple[str, ...]:
    """frozen.carlegid_sets: the staging copy's extra settings ("dotted.key=VALUE"); () when the plan names none."""
    items = _checked_sets((plan.get("frozen") or {}).get("carlegid_sets") or [], "frozen.carlegid_sets")
    keys = [item.partition("=")[0] for item in (*STAGING_SETS, *items)]
    if len(keys) != len(set(keys)):
        raise ValueError("frozen.carlegid_sets: a key the bench already sets, or one given twice")
    return items


def plan_arm_sets(plan: dict) -> dict[str, tuple[str, ...]]:
    """Every CarlEgid arm of the plan -> the staging copy's extra settings it runs with: frozen.carlegid_sets, plus
    the arm's own frozen.carlegid_arms entry for an arm carlegid_<name> (not the lean arm, asked per turn)."""
    base, own = plan_sets(plan), (plan.get("frozen") or {}).get("carlegid_arms") or {}
    arms = [arm for arm in plan_arms(plan) if arm.startswith("carlegid")]
    if not isinstance(own, dict) or not all(isinstance(name, str) and ARM_NAME.match(name) and name != LEAN_ARM
                                            for name in own):
        raise ValueError(f"frozen.carlegid_arms {own!r}: carlegid_<name> -> a list of 'dotted.key=VALUE'")
    if set(own) != {arm for arm in arms if arm not in ("carlegid", LEAN_ARM)}:
        raise ValueError(f"frozen.carlegid_arms names {sorted(own)}: one entry for each carlegid_<name> condition "
                         f"({sorted(arm for arm in arms if arm not in ('carlegid', LEAN_ARM))})")
    found = {}
    for arm in arms:
        extra = _checked_sets(own[arm], f"frozen.carlegid_arms.{arm}") if arm in own else ()
        keys = [item.partition("=")[0] for item in (*STAGING_SETS, *base, *extra)]
        if arm in own and (not extra or len(keys) != len(set(keys))):
            raise ValueError(f"frozen.carlegid_arms.{arm}: no setting, a key the bench or carlegid_sets already "
                             "sets, or one given twice")
        found[arm] = (*base, *extra)
    return found


PLAN_SUITES = ("v2", "unseen", "unseen_tw8")


def plan_suite(plan: dict) -> str:
    """The suite of the plan's tasks: v2 unless the plan names another (unseen: the frozen held-out set; unseen_tw8:
    the frozen held-out test-writing set)."""
    suite = plan.get("suite") or "v2"
    if suite not in PLAN_SUITES:
        raise ValueError(f"suite {suite!r}: one of {PLAN_SUITES}")
    return suite


def plan_extra_models(plan: dict) -> dict[str, str]:
    """frozen.extra_models: the other models CarlEgid's arm may call (name -> 12-character Ollama digest), checked at
    the start like the main model's and recorded with the result; {} when the plan names none."""
    items = (plan.get("frozen") or {}).get("extra_models") or {}
    if not isinstance(items, dict) or not all(isinstance(k, str) and k and isinstance(v, str) and
                                              re.fullmatch(r"[0-9a-f]{12}", v) for k, v in items.items()):
        raise ValueError(f"frozen.extra_models {items!r}: model name -> 12-character digest")
    if MODEL in items:
        raise ValueError("frozen.extra_models: the main model is frozen.digests.model")
    return dict(items)


PLAN_ID = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")


def plan_reuse(plan: dict) -> dict[str, str]:
    """reuse_arms: arm -> the plan whose recorded run gives that arm's rows (the run's record is named at launch,
    --reuse ARM=RECORD); {} when the plan reuses nothing."""
    items = plan.get("reuse_arms") or {}
    if not isinstance(items, dict) or not all(arm in plan_arms(plan) and isinstance(source, str) and
                                              PLAN_ID.match(source) for arm, source in items.items()):
        raise ValueError(f"reuse_arms {items!r}: one of the plan's conditions -> a plan id")
    if len(items) >= len(plan_arms(plan)):
        raise ValueError("reuse_arms: at least one arm runs")
    return dict(items)


# --------------------------------------------------------------------------- #
# The plan's length (--dry-run)
# --------------------------------------------------------------------------- #

def restarts(plan: dict, arms: tuple[str, ...]) -> list[int]:
    """Per block, how often the staging copy is started again with another CarlEgid arm's settings (the arms in the
    order they run; the first CarlEgid arm's settings are the copy's at the start)."""
    sets, current, found = plan_arm_sets(plan), None, []
    for steps in plan_steps(plan, arms):
        count = 0
        for arm, _tasks in steps:
            if arm in sets:
                count += current is not None and sets[arm] != current
                current = sets[arm]
        found.append(count)
    return found


def task_grace_s(arm: str) -> float:
    """How long a task of the arm may go on past its cap: OpenHands' pause wait, CarlEgid's stop grace (the minimal
    loop's overrun, at most its last test run, minimal_loop.TEST_TIMEOUT_S 120 s, or 30 s of a call, fits it too)."""
    return oh.PAUSE_WAIT_S if arm == "openhands" else CARLEGID_GRACE_S


def step_longest_s(arm: str, caps: list[float]) -> float:
    """The longest one arm takes on tasks with these caps (every task to its cap, then its grace)."""
    return sum(caps) + len(caps) * task_grace_s(arm)


def estimate(plan: dict, budget_s: float | None = None, reused=None) -> dict:
    """The blocks, the cap of each task and the longest the run can take (every task on every arm that runs to its
    cap). `reused`: the arms whose rows come from another run (default: the plan's reuse_arms), not counted.

    Each CarlEgid arm (lean or full) adds its stream's stop grace per task, the OpenHands arm its pause wait."""
    budget = budget_s or plan["frozen"].get("budget_s")
    tasks = {task.id: task for task in load_tasks(plan_suite(plan), plan["stopping"]["task_order"])}
    arms = plan_arms(plan)
    reused = tuple(plan_reuse(plan) if reused is None else reused)
    live = tuple(arm for arm in arms if arm not in reused)
    cap = {name: float(budget or task.time_budget_s) for name, task in tasks.items()}
    looks, total, again, end, steps = [], START_S, restarts(plan, live), 0, plan_steps(plan, live)
    for index, block in enumerate(blocks(plan)):
        caps = [cap[task] for task in block]
        longest = again[index] * RESTAGE_S + sum(step_longest_s(arm, [cap[task] for task in chosen])
                                                 for arm, chosen in steps[index])
        total, end = total + longest, end + len(block)
        looks.append({"look": index + 1, "tasks": block, "cap_s": sorted(set(caps)), "longest_s": round(longest),
                      "cumulative_s": round(total), "is_look": end in plan["stopping"]["looks"]})
    return {"plan": plan["id"], "tasks": len(plan["stopping"]["task_order"]), "budget_s": budget, "arms": list(arms),
            "num_ctx": plan_num_ctx(plan), "carlegid_sets": list(plan_sets(plan)), "start_s": START_S, "looks": looks,
            "longest_s": round(total), "extra_models": plan_extra_models(plan), "live_arms": list(live),
            "reused": {arm: (plan_reuse(plan).get(arm) or "another run") for arm in reused},
            "carlegid_arms": {arm: list(sets) for arm, sets in plan_arm_sets(plan).items() if arm in live},
            "restarts": sum(again), "limit_s": plan_limit_s(plan), "steps": steps if designs.of(plan) else None,
            "caps_only_s": round(sum(cap[task] for block in steps for _arm, chosen in block for task in chosen))}


def fitting_tasks(plan: dict, reused=None, limit_s: float = OWNER_LIMIT_S) -> int:
    """The most tasks of the plan's order whose very longest run fits the limit (0: not even one)."""
    order = plan["stopping"]["task_order"]
    return max((count for count in range(1, len(order) + 1)
                if estimate(first_tasks(plan, count), reused=reused)["longest_s"] <= limit_s), default=0)


def format_estimate(found: dict) -> str:
    def hours(seconds: float) -> str:
        return f"{seconds / 3600:.1f} h ({seconds / 60:.0f} min)"
    cap = f"{found['budget_s']:g} s" if found["budget_s"] else "the task's own budget"
    arms = found.get("arms") or list(ARMS)
    lines = [f"plan {found['plan']}: {found['tasks']} tasks, {len(arms)} arms ({', '.join(arms)}), cap {cap} per "
             "task and arm, num_ctx "
             f"{found['num_ctx'] or 'not fixed (CarlEgid its own, the proxy 32768)'}"]
    if found.get("carlegid_sets"):
        lines.append(f"  CarlEgid's staging copy also sets: {', '.join(found['carlegid_sets'])}")
    if len({tuple(sets) for sets in (found.get("carlegid_arms") or {}).values()}) > 1:   # frozen.carlegid_arms
        base = len(found.get("carlegid_sets") or [])
        for arm, sets in found["carlegid_arms"].items():
            lines.append(f"  arm {arm}: {', '.join(sets[base:]) or 'those only'}")
        lines.append(f"  the staging copy is started again {found['restarts']} times with another arm's settings "
                     f"({RESTAGE_S:.0f} s each, counted)")
    for arm, source in (found.get("reused") or {}).items():
        lines.append(f"  arm {arm}: NOT RUN, its rows reused from a recorded run of {source} (--reuse {arm}=RECORD; "
                     "every frozen identity checked, refused on any difference; not paired in time)")
    if found.get("extra_models"):
        lines.append("  CarlEgid's arm may also call: " + ", ".join(f"{name} ({digest}, checked at the start)"
                                                               for name, digest in found["extra_models"].items()))
    blocked = not all(look.get("is_look", True) for look in found["looks"])     # stopping.blocks: blocks, not looks
    for look in found["looks"]:
        stop = "" if not blocked else " (a look)" if look.get("is_look") else " (not a look: the run does not stop here)"
        lines.append(f"  {'block' if blocked else 'look'} {look['look']}: {len(look['tasks'])} tasks ({', '.join(look['tasks'])}); at most "
                     f"{hours(look['longest_s'])}, {hours(look['cumulative_s'])} from the start{stop}")
        for arm, tasks in (found["steps"][look["look"] - 1] if found.get("steps") else ()):       # a design's own order
            lines.append(f"    {arm}: {', '.join(tasks)}")
    each = "its two arms" if found.get("steps") else "every arm"
    lines.append(f"longest run: {hours(found['longest_s'])} = {found['start_s']:.0f} s to start + every task on {each} "
                 f"to its cap ({hours(found['caps_only_s'])}) + the stop grace of each (CarlEgid's stream "
                 f"{CARLEGID_GRACE_S:.0f} s, OpenHands' pause {oh.PAUSE_WAIT_S:.0f} s); tasks that end before the cap, "
                 "and a stop at an earlier look, make it shorter")
    limit = found.get("limit_s", OWNER_LIMIT_S)
    caps_fit = found["caps_only_s"] + found["start_s"] <= limit
    whole = " (a design runs whole: no --max-tasks)" if found.get("steps") else \
        " (--max-tasks N runs the first N tasks only)"
    lines.append(f"the owner's {limit / 3600:g} h limit: the caps alone {'fit' if caps_fit else 'DO NOT fit'}; "
                 f"the very longest run {'fits' if found['longest_s'] <= limit else 'DOES NOT fit'}{whole}")
    if found["longest_s"] > limit and found.get("fitting_tasks") is not None:
        lines.append(f"  what fits: the first {found['fitting_tasks']} tasks (--max-tasks {found['fitting_tasks']})")
    return "\n".join(lines)
