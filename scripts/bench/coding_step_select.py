"""
Which recorded steps the replay can use (coding_step_replay.py), per setting, and the seeded choice among them.

  D agent.decode_diet             a step that edited a file with thinking off, under the plan's num_ctx, whose request
                                  holds the editing tip, whose edit re-sent at least `min_resent` tokens, and whose file
                                  can be checked: the recorded edit has on the rebuilt text its recorded outcome
  T agent.think_budget_carry      a call the thinking budget stopped
  C agent.cut_call_note           an answer cut at the output limit inside a call the server kept back
  P agent.agentless_require_proof a turn in which the safe mode sampled patches (its `safe_mode` event)

choose() deals the steps by task, in rounds: every task gives one step before any gives a second, so a run that stops
at its time limit has lost the same share of every task. The choice depends on the seed and the traces only; the plan
keeps its digest, and a run whose choice differs does not start.
"""

from __future__ import annotations

import hashlib
import random
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import coding_step_arms as arms  # noqa: E402
from coding_step_traces import Call, Turn, edit_text, project_at  # noqa: E402
from engine.coding.assist import decode_diet  # noqa: E402

SETTINGS = {"D": "agent.decode_diet", "P": "agent.agentless_require_proof", "T": "agent.think_budget_carry",
            "C": "agent.cut_call_note"}


@dataclass
class Step:
    setting: str
    turn: Turn
    call: Call | None = None
    resent: int = 0                 # D: tokens the recorded edit wrote twice
    note: str = ""                  # P: what the safe mode did

    @property
    def task(self) -> str:
        return self.turn.task

    @property
    def id(self) -> str:
        return f"{self.setting}:{self.turn.key}#{self.call.index if self.call else 'turn'}"


def resent_tokens(call: Call) -> int:
    return sum(decode_diet.call_cost(item.get("name"), item.get("arguments") or {}).excess_tokens for item in call.calls)


def checkable(turn: Turn, call: Call) -> bool:
    """The recorded edit does on the rebuilt file what the trace says it did."""
    ok = call.tool_ok()[0]
    first = call.calls[0]
    done = edit_text(project_at(turn, call.index), turn.task, first["name"], first.get("arguments") or {})
    return ok is not None and ok == (done is not None)


def eligible(turns: list[Turn], model: str, num_ctx: int, min_resent: int = 0) -> dict[str, list[Step]]:
    """Every usable step per setting, in trace order."""
    found: dict[str, list[Step]] = {name: [] for name in SETTINGS}
    for turn in turns:
        for event in turn.before + [item for call in turn.calls for item in call.events]:
            if event.get("kind") == "safe_mode":
                found["P"].append(Step("P", turn, note=str(event.get("text") or "")))
        for call in turn.calls:
            record = call.record
            if record.get("kind") != "step" or record.get("model") != model \
                    or call.options.get("num_ctx") != num_ctx:
                continue
            if record.get("error") == "think_budget":
                found["T"].append(Step("T", turn, call))
            if arms.hidden_cut(record, model):
                found["C"].append(Step("C", turn, call))
            if record.get("think") is False and record.get("eval_count") and call.calls \
                    and call.calls[0].get("name") in decode_diet.EDIT_TOOLS:
                resent = resent_tokens(call)
                if resent >= min_resent and checkable(turn, call) and arms.diet_messages(call.messages, model):
                    found["D"].append(Step("D", turn, call, resent))
    return found


def counts(steps: list[Step]) -> dict:
    per: dict[str, int] = defaultdict(int)
    for step in steps:
        per[step.task] += 1
    return {"steps": len(steps), "tasks": len(per), "nights": len({step.turn.night for step in steps}),
            "per_task": dict(sorted(per.items()))}


def choose(steps: list[Step], per_task: int, seed: int) -> list[Step]:
    """At most `per_task` steps of each task, in rounds over the tasks; inside a task nights not yet used come first."""
    rng, by_task = random.Random(f"{seed}"), defaultdict(list)
    for step in sorted(steps, key=lambda item: item.id):
        by_task[step.task].append(step)
    chosen: dict[str, list[Step]] = {}
    for task in sorted(by_task):
        pool = by_task[task]
        rng.shuffle(pool)
        picked: list[Step] = []
        while pool and len(picked) < per_task:
            used = [item.turn.night for item in picked]
            best = min(pool, key=lambda item: used.count(item.turn.night))      # the first of the least used nights
            pool.remove(best)
            picked.append(best)
        chosen[task] = picked
    order = sorted(chosen)
    rng.shuffle(order)
    return [chosen[task][turn] for turn in range(per_task) for task in order if turn < len(chosen[task])]


def digest(steps: list[Step]) -> str:
    """The fingerprint of a choice: the steps, their order and the requests they hold."""
    text = "\n".join(f"{step.id} {step.call.record.get('messages_hash') if step.call else ''}" for step in steps)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


__all__ = ["SETTINGS", "Step", "checkable", "choose", "counts", "digest", "eligible", "resent_tokens"]
