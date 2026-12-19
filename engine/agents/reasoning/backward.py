"""
Backward planning and dependency decomposition (RSN-5, switch reasoning.backward_planning, OFF).

From the problem's structure (RSN-1) a precondition graph is worked backwards from the goal to what already exists:

  depends_on [a, b]   a needs b
  precedes   [a, b]   b needs a
  flows_to   [a, b]   b needs a, and a PRODUCES data that b reads

The goal is the objective's subject (objective_of) when it names an entity of the graph, else the graph's single
sink. Walking back from it, a node with no precondition is given (it exists: an input, a fact, a quantity); every
other reached node is produced. The forward order is in waves (a wave needs only earlier waves). The goal's direct
preconditions are its sub-problems; two of them are INDEPENDENT only when the data they produce (the produced nodes
of their branches) do not meet: sharing a given input is fine, sharing a produced value is not. A cycle (feeds_back,
or relations that loop) gives no plan and is recorded.

Joined to the existing planner: as_project_plan() writes the same order in the project planner's own task format
(engine/agents/projects/plan.py: id, title, role, needs) and checks it with that planner's parse_plan (the workflow
engine's validation: unknown needs, cycles); the projects' same-file ordering (projects/ordering.py) keeps applying
to files. On a hard turn, apply() offers the order to the single hint slot (source "plan", below method and rule).
Deterministic, no model call, microseconds.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

PLAN_VERSION = 1
MAX_NODES = 24                                   # representation.LIMITS["entities"]
MAX_WAVES_SHOWN = 4
_TASK_ID = re.compile(r"[^a-z0-9_-]+")


@dataclass
class BackwardPlan:
    goal: str = ""
    needs: dict[str, list[str]] = field(default_factory=dict)        # node -> its preconditions (reached part only)
    given: list[str] = field(default_factory=list)                   # reached nodes with no precondition
    produced: list[str] = field(default_factory=list)                # reached nodes that must be made (goal included)
    waves: list[list[str]] = field(default_factory=list)             # forward order, given first
    subproblems: dict[str, list[str]] = field(default_factory=dict)  # goal's precondition -> produced data of its branch
    independent: list[list[str]] = field(default_factory=list)       # groups of sub-problems sharing no produced data
    problem: str = ""                                                 # why there is no plan ("" = a plan)

    def ok(self) -> bool:
        return not self.problem and len(self.produced) > 1

    def record(self) -> dict[str, Any]:
        return {"version": PLAN_VERSION, "goal": self.goal, "given": self.given, "produced": self.produced,
                "waves": self.waves, "independent": self.independent, "problem": self.problem}


def _edges(structure: Any) -> tuple[dict[str, set[str]], list[str]]:
    needs: dict[str, set[str]] = {}
    loops: list[str] = []
    for relation in getattr(structure, "relations", None) or []:
        kind, between = relation.get("kind"), [str(name) for name in relation.get("between") or []]
        if kind == "feeds_back":
            loops.append("-".join(between))
        if kind not in ("depends_on", "precedes", "flows_to") or len(between) != 2 or between[0] == between[1]:
            continue
        later, earlier = (between[0], between[1]) if kind == "depends_on" else (between[1], between[0])
        needs.setdefault(later, set()).add(earlier)
        needs.setdefault(earlier, set())
    return needs, loops


def _goal(structure: Any, needs: dict[str, set[str]]) -> str:
    target = " ".join(str(getattr(structure, "objective_of", "") or "").lower().split())
    if target:
        exact = [node for node in needs if node.lower() == target]
        inside = [node for node in needs if re.search(rf"\b{re.escape(node.lower())}\b", target)
                  or target in node.lower()]
        if exact or len(inside) == 1:
            return (exact or inside)[0]
    used = {need for preconditions in needs.values() for need in preconditions}
    sinks = [node for node in needs if node not in used and needs[node]]
    return sinks[0] if len(sinks) == 1 else ""


def _reach(needs: dict[str, set[str]], start: str) -> set[str]:
    found, pending = set(), [start]
    while pending:
        node = pending.pop()
        if node not in found:
            found.add(node)
            pending += sorted(needs.get(node, ()))
    return found


def _waves(needs: dict[str, set[str]], nodes: set[str]) -> list[list[str]] | None:
    """Forward levels (Kahn); None on a cycle."""
    left, done, waves = set(nodes), set(), []
    while left:
        wave = sorted(node for node in left if needs.get(node, set()) & nodes <= done)
        if not wave:
            return None
        waves.append(wave)
        done |= set(wave)
        left -= set(wave)
    return waves


def plan(structure: Any) -> BackwardPlan:
    """The backward plan of a structure (BackwardPlan.problem says why there is none)."""
    needs, loops = _edges(structure)
    found = BackwardPlan()
    if not needs:
        found.problem = "no precondition relations"
        return found
    if len(needs) > MAX_NODES:
        found.problem = f"more than {MAX_NODES} nodes"
        return found
    found.goal = _goal(structure, needs)
    if not found.goal:
        found.problem = "no single goal (objective_of names no node and the graph has several sinks)"
        return found
    reached = _reach(needs, found.goal)
    found.needs = {node: sorted(needs.get(node, set())) for node in sorted(reached)}
    waves = _waves(needs, reached)
    if waves is None or any(any(part in reached for part in loop.split("-")) for loop in loops):
        found.problem = "a cycle among the preconditions (feedback: plan it as an iteration, not an order)"
        return found
    found.waves = waves
    found.given = [node for node in waves[0] if not found.needs[node]]
    found.produced = [node for wave in waves for node in wave if found.needs[node]]
    produced = set(found.produced)
    for part in found.needs[found.goal]:
        found.subproblems[part] = sorted(_reach(needs, part) & produced)
    found.independent = _groups(found.subproblems)
    return found


def _groups(subproblems: dict[str, list[str]]) -> list[list[str]]:
    """Sub-problems joined when their produced data meet (transitively); the groups are independent of each other."""
    groups: list[tuple[set[str], set[str]]] = []
    for part, data in subproblems.items():
        names, produced = {part}, set(data)
        for group in [group for group in groups if group[1] & produced]:
            groups.remove(group)
            names |= group[0]
            produced |= group[1]
        groups.append((names, produced))
    return sorted((sorted(names) for names, _produced in groups), key=lambda names: names[0])


def hint_text(found: BackwardPlan) -> str:
    steps = [", ".join(wave) for wave in found.waves[1:]]
    shown = steps[:MAX_WAVES_SHOWN] + (["..."] if len(steps) > MAX_WAVES_SHOWN else [])
    head = f"Worked back from {found.goal}: from {', '.join(found.given) or 'what exists'}, then " + " -> ".join(shown)
    if len(found.independent) > 1:
        return head + "; independent (no shared produced data): " + " | ".join("+".join(g) for g in found.independent)
    if len(found.subproblems) > 1:
        return head + "; its parts share produced data: do them in this order"
    return head


def _task_id(node: str, taken: set[str]) -> str:
    base = _TASK_ID.sub("-", node.lower()).strip("-_") or "step"
    base = base if base[0].isalpha() else f"s-{base}"
    task_id, index = base[:40], 2
    while task_id in taken:
        task_id, index = f"{base[:36]}-{index}", index + 1
    taken.add(task_id)
    return task_id


def as_project_plan(found: BackwardPlan, role: str = "implementer") -> list[dict]:
    """The produced nodes as the project planner's tasks (plan.py format), checked by its parse_plan."""
    from engine.agents.projects import plan as project_plan

    if not found.ok():
        return []
    taken: set[str] = set()
    ids = {node: _task_id(node, taken) for node in found.produced}
    tasks = [{"id": ids[node], "title": f"Produce {node}"[:project_plan.MAX_TITLE], "role": role,
              "needs": [ids[need] for need in found.needs[node] if need in ids]} for node in found.produced]
    project_plan.parse_plan(tasks)                    # PlanError when the planner would refuse it
    return tasks


def apply(contract: Any, structure: Any, exposure: Any) -> BackwardPlan:
    """Plan, record, and offer the order to the single hint slot (source "plan")."""
    from engine.agents.reasoning import slot

    found = plan(structure)
    exposure.plan = found.record()
    if found.ok():
        slot.place(contract, exposure, slot.PLAN, f"plan@{PLAN_VERSION}:{found.goal}", hint_text(found))
    return found
