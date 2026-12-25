"""
Tree search over agent trajectories for hard coding tasks (SWE-Search / LATS style), opt-in.

agent.tree_search: off (default) | on, or the per-turn option `tree_search` of the chat request. When on, a coding turn
that would run best-of-N (agents/best_of_n.py trigger: deep / heavy effort; never a failed turn below deep) runs a
tree search instead:

  nodes      agent states after a few steps: the changes relative to the state before the turn (a worktree snapshot,
             rebuilt in a fresh copy when the node is expanded) + a short transcript summary (the agent's report).
             The root is the state before the turn; node 1 is the turn itself (its changes, scored like any node).
  expansion  continue from a node for agent.tree_search_steps steps in an isolated copy (worktrees.py), with a
             different approach hint, temperature and seed; the root expands into fresh attempts
  value      cheap verifier signals of the node (tests of the project, the reproduction test, lint of the changed
             files, diff size: arena.score_attempt) plus, optionally, the model's 1-10 rating (tree_search_llm_value)
  selection  UCT from the root (children unvisited first, then mean value + exploration); a node is expanded while it
             has fewer than BRANCHING children and is not at MAX_DEPTH; a node that passes every verifier signal
             ("solved") stops the search
  budget     nodes (agent.tree_search_max_nodes, 0 = adaptive: fewer without a GPU, from the measured cost of a step)
             and time (agent.tree_search_max_s); expansions run one after another (one GPU); the adaptive strategy
             budget (agents/strategy_budget.py) may reduce or skip them from the measured speed and the time left
  result     the hybrid verifier picks the best node (arena_runner.verify_and_pick: scores, critic, pairwise judge);
             switching the project from the turn's changes to it asks permission exactly like the Arena / best-of-N
             winner, and the Arena card (kind "tree_search") lets the user apply any other node.

The search state lives in the arena record (record.tree) so the card and later turns can see it. Never raises at the
end of a turn: a failure leaves the turn's changes as they are.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.coding.strategies.arena import (
    STATUS_APPLIED, STATUS_FAILED, TREE_SEARCH, ArenaRecord, AttemptResult, arena_store, score_attempt,
)
from engine.coding.workspace.worktrees import FileChange
from engine.core.i18n import msg
from engine.core.service_views import ChatWorkspace, PermissionsSandbox

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

MODE_OFF, MODE_ON = "off", "on"
ROOT = 0
BRANCHING = 2                      # children of a node before the search descends below it
MAX_DEPTH = 3                      # node 1 / fresh attempts are depth 1; continuations go to depth MAX_DEPTH
EXPLORATION = 1.2                  # UCT exploration constant (values are in 0..1)
DEFAULT_STEPS = 8
DEFAULT_MAX_S = 2400.0
NODES_GPU, NODES_CPU = 6, 3        # adaptive budget: expansions with / without a GPU (heavy effort: +2)
MAX_NODES = 12
MIN_EXPANSION_S = 45.0             # an expansion never costs less than this in the estimate
SCORING_OVERHEAD_S = 20.0          # tests + lint of a node
SUMMARY_CHARS = 900                # report of one ancestor in the continuation note
TURN_HINT = "the turn's own changes"
CONTINUE_NOTE = """

## Continue a partial attempt
The working copy already contains the changes of an earlier partial attempt at this task (not applied to the real
project). Review them first (git diff or read the changed files), keep what is right, fix what is wrong and finish
the task. Verification of that state: {facts}.
What the earlier attempt reported:
{summary}"""


def mode_of(settings: Any, override: bool | None = None) -> str:
    """off | on: the per-turn option wins over agent.tree_search."""
    if override is not None:
        return MODE_ON if override else MODE_OFF
    value = str(getattr(settings, "tree_search", MODE_OFF) or MODE_OFF).strip().lower()
    return MODE_ON if value in (MODE_ON, "true", "yes", "1") else MODE_OFF


# --------------------------------------------------------------------------- #
# The tree
# --------------------------------------------------------------------------- #

@dataclass
class Node:
    id: int                                    # = the attempt number in the arena record (0 = the root)
    parent: int | None
    depth: int
    visits: int = 0
    value_sum: float = 0.0
    value: float = 0.0                         # own value (score / 100)
    children: list[int] = field(default_factory=list)
    solved: bool = False                       # passes every verifier signal: the search stops
    dead: bool = False                         # expansion failed without changes: not expanded again

    @property
    def mean(self) -> float:
        return self.value_sum / self.visits if self.visits else 0.0


class SearchTree:
    """UCT bookkeeping (pure: no I/O, deterministic)."""

    def __init__(self, branching: int = BRANCHING, max_depth: int = MAX_DEPTH, exploration: float = EXPLORATION):
        self.branching, self.max_depth, self.exploration = branching, max_depth, exploration
        self.nodes: dict[int, Node] = {ROOT: Node(ROOT, None, 0)}

    def add(self, node_id: int, parent: int, value: float, *, solved: bool = False, dead: bool = False) -> Node:
        parent_node = self.nodes[parent]
        node = Node(node_id, parent, parent_node.depth + 1, value=max(0.0, min(1.0, value)), solved=solved, dead=dead)
        self.nodes[node_id] = node
        parent_node.children.append(node_id)
        self.backpropagate(node_id, node.value)
        return node

    def backpropagate(self, node_id: int | None, value: float) -> None:
        while node_id is not None:
            node = self.nodes[node_id]
            node.visits += 1
            node.value_sum += value
            node_id = node.parent

    def expandable(self, node: Node) -> bool:
        return not node.solved and not node.dead and node.depth < self.max_depth and len(node.children) < self.branching

    def exhausted(self, node: Node) -> bool:
        if self.expandable(node):
            return False
        return all(self.exhausted(self.nodes[child]) for child in node.children)

    def uct(self, node: Node, parent_visits: int) -> float:
        if not node.visits:
            return math.inf
        return node.mean + self.exploration * math.sqrt(math.log(max(1, parent_visits)) / node.visits)

    def select(self) -> Node | None:
        """The node to expand next (None: the whole tree is exhausted)."""
        node = self.nodes[ROOT]
        while True:
            if self.expandable(node):
                return node
            children = [self.nodes[c] for c in node.children if not self.exhausted(self.nodes[c])]
            if not children:
                return None
            node = max(children, key=lambda child: (self.uct(child, node.visits), -child.id))

    def solved(self) -> Node | None:
        return next((n for n in self.nodes.values() if n.solved), None)

    def path(self, node_id: int) -> list[int]:
        """Ids from the first node below the root down to node_id."""
        ids: list[int] = []
        while node_id not in (None, ROOT):
            ids.append(node_id)
            node_id = self.nodes[node_id].parent
        return list(reversed(ids))

    def to_json(self) -> dict:
        return {"branching": self.branching, "max_depth": self.max_depth,
                "nodes": [asdict(node) for node in sorted(self.nodes.values(), key=lambda n: n.id)]}


def node_value(attempt: AttemptResult, tests_available: bool) -> float:
    return score_attempt(attempt, tests_available) / 100.0


def is_solved(attempt: AttemptResult) -> bool:
    """Every cheap verifier signal passes: tests ran and all pass, reproduction test (if any) passes, no lint error."""
    if not attempt.changes or not attempt.tests_ran or attempt.tests_passed <= 0:
        return False
    if attempt.tests_failed or attempt.tests_errors or attempt.lint_errors:
        return False
    return not attempt.repro_ran or attempt.repro_passed is True


# --------------------------------------------------------------------------- #
# Budget
# --------------------------------------------------------------------------- #

def adaptive_nodes(effort: str, gpu_available: bool, step_s: float, steps: int, budget_s: float,
                   configured: int = 0) -> int:
    """
    Expansions of a search: agent.tree_search_max_nodes when set, else 6 with a GPU (3 without; heavy effort +2),
    reduced to what fits budget_s with the measured cost of an agent step. 0 = do not run.
    """
    wanted = int(configured or 0)
    if wanted <= 0:
        wanted = NODES_GPU if gpu_available else NODES_CPU
        if effort == "heavy":
            wanted += 2
    per_node = max(MIN_EXPANSION_S, float(step_s or 0) * max(1, steps) + SCORING_OVERHEAD_S)
    fitting = int(max(0.0, float(budget_s or 0)) // per_node)
    return max(0, min(wanted, fitting, MAX_NODES))


# --------------------------------------------------------------------------- #
# Search
# --------------------------------------------------------------------------- #

Expander = Callable[[AttemptResult, list[FileChange] | None, str, dict], Awaitable[None]]


def _facts(attempt: AttemptResult) -> str:
    from engine.agents.specialists.arena_runner import _facts as arena_facts
    return arena_facts(attempt) + (f", lint errors {attempt.lint_errors}" if attempt.lint_errors else "")


def continuation_task(task: str, record: ArenaRecord, tree: SearchTree, parent_id: int) -> str:
    """The task for an expansion of parent_id: the original task + what the path to the parent did (summaries)."""
    if parent_id == ROOT:
        return task
    parent = record.attempt(parent_id)
    reports = []
    for node_id in tree.path(parent_id)[-2:]:                 # the parent and its own parent: enough context
        attempt = record.attempt(node_id)
        if attempt is not None and attempt.report.strip():
            reports.append(attempt.report.strip()[:SUMMARY_CHARS])
    summary = "\n---\n".join(reports) or "(no report)"
    return task + CONTINUE_NOTE.format(facts=_facts(parent) if parent else "unknown", summary=summary)


async def run_tree_search(context: "ToolContext", task: str, base: list[FileChange], *, nodes: int, steps: int,
                          budget_s: float, turn_report: str = "", turn_seconds: float = 0.0, llm_value: bool = True,
                          expand: Expander | None = None, clock: Callable[[], float] = time.monotonic) -> ArenaRecord:
    """
    Node 1 = the turn (scored), then up to `nodes` expansions chosen by UCT, then the hybrid pick. Returns the record
    (status applied, applied_attempt 1: the turn's changes are in the project). expand: injectable (tests).
    """
    from engine.agents.specialists.arena_runner import (
        APPROACH_HINTS, ATTEMPT_TEMPERATURES, run_attempt, verify_and_pick, worktree_manager,
    )

    services: PermissionsSandbox = context.services
    store = arena_store(services)
    record = store.create(context.conversation_id, context.project_root, task, kind=TREE_SEARCH, agent="coder")
    manager = worktree_manager(services)
    manager.activate(record.id)
    tree = SearchTree()
    started = clock()

    async def default_expand(attempt: AttemptResult, start: list[FileChange] | None, task_text: str, options: dict) -> None:
        remaining = max(MIN_EXPANSION_S, budget_s - (clock() - started))
        timeout = min(float(getattr(services.settings.agent, "arena_attempt_timeout_s", 0) or 900), remaining)
        await run_attempt(context, record, attempt, options=options, base_changes=base, start_changes=start,
                          max_steps=steps, task_text=task_text, timeout_s=timeout, judge=llm_value,
                          with_baseline=attempt.number == 2 and start is None)

    expand = expand or default_expand

    def tests_available() -> bool:
        return record.baseline_tests is not None or any(a.tests_ran for a in record.attempts)

    def save() -> None:
        record.tree = tree.to_json()
        store.save(record)

    try:
        first = AttemptResult(1, hint=TURN_HINT)
        first.report, first.duration_s = turn_report[:4000], round(turn_seconds, 1)
        record.attempts = [first]
        save()
        await context.status(msg("Tree search: scoring the changes of this turn"))
        await run_attempt(context, record, first, base_changes=base, run_agent=False, judge=llm_value)
        tree.add(1, ROOT, node_value(first, tests_available()), solved=is_solved(first))
        save()
        durations: list[float] = []
        for index in range(nodes):
            if tree.solved() is not None:
                break
            elapsed = clock() - started
            estimate = sum(durations) / len(durations) if durations else MIN_EXPANSION_S
            if elapsed + estimate > budget_s:
                logger.info("Tree search: time budget reached after %d expansions", index)
                break
            parent = tree.select()
            if parent is None:
                break
            number = len(record.attempts) + 1
            hint = APPROACH_HINTS[(number - 2) % len(APPROACH_HINTS)]
            label = (f"continues node {parent.id}: {hint}" if parent.id != ROOT else hint)
            attempt = AttemptResult(number, hint=label)
            record.attempts.append(attempt)
            save()
            options = {"temperature": ATTEMPT_TEMPERATURES[(number - 1) % len(ATTEMPT_TEMPERATURES)], "seed": 6000 + number}
            start = record.attempt(parent.id).file_changes() if parent.id != ROOT else None
            await context.status(msg("Tree search: node {number} ({done} of {count})", number=number, done=index + 1,
                                     count=nodes))
            begun = clock()
            try:
                await expand(attempt, start, continuation_task(task, record, tree, parent.id), options)
            except asyncio.CancelledError:
                raise
            except Exception as exc:                  # e.g. the worktree could not be created: the tree goes on
                logger.exception("Tree search node %s not expanded", number)
                attempt.status, attempt.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
            durations.append(clock() - begun)
            attempt.score = score_attempt(attempt, tests_available())
            tree.add(number, parent.id, attempt.score / 100.0, solved=is_solved(attempt),
                     dead=not attempt.changes and attempt.status in ("failed", "timeout"))
            save()
        await verify_and_pick(context, record, base_changes=base, cross_tests=False)
        for attempt in record.attempts:                # final scores (critic, pairwise) back into the node values
            node = tree.nodes.get(attempt.number)
            if node is not None:
                node.value = attempt.score / 100.0
        record.status, record.applied_attempt = STATUS_APPLIED, 1        # the turn's changes are in the project
        save()
        return record
    except asyncio.CancelledError:
        record.status, record.message = STATUS_FAILED, "interrupted"
        save()
        raise
    except Exception as exc:                          # the card must not stay "running": the caller logs it
        record.status, record.message = STATUS_FAILED, f"{type(exc).__name__}: {exc}"[:500]
        save()
        raise
    finally:
        await manager.remove_group(record.id)


# --------------------------------------------------------------------------- #
# End of a coding turn
# --------------------------------------------------------------------------- #

async def maybe_tree_search(services: ChatWorkspace, loop, context: "ToolContext", *, task: str, final_text: str, effort: str,
                            model_name: str, emit, transcript=None, turn_seconds: float = 0.0,
                            override: bool | None = None) -> ArenaRecord | None:
    """
    Runs the tree search when it is on (setting or per-turn option) and the turn qualifies (best-of-N trigger rules);
    then switches the project to the best node (with permission) and announces it. None = it did not run (the caller
    may then run best-of-N). Never raises.
    """
    from engine.agents.strategy.best_of_n import (
        _announce, _reason_text, gpu_available, switch_with_permission, trigger, turn_changes,
    )

    settings = services.settings.agent
    if mode_of(settings, override) != MODE_ON:
        return None
    try:
        # Same eligibility as best-of-N, with best_of_n itself not consulted (the tree search is its own opt-in)
        eligibility = _EligibilitySettings(settings)
        why = trigger(eligibility, loop, context, effort)
        if not why:
            return None
        base = turn_changes(services, context)
        if not base:
            return None
        steps = max(2, int(getattr(settings, "tree_search_steps", DEFAULT_STEPS) or DEFAULT_STEPS))
        budget = float(getattr(settings, "tree_search_max_s", DEFAULT_MAX_S) or DEFAULT_MAX_S)
        turn_steps = max(1, int(getattr(loop, "steps", 0) or 0))
        step_s = turn_seconds / turn_steps if turn_seconds else 0.0
        nodes = adaptive_nodes(effort, await gpu_available(services), step_s, steps, budget,
                               int(getattr(settings, "tree_search_max_nodes", 0) or 0))
        from engine.agents.strategy import turn_deadline
        room = turn_deadline.limit(loop, budget, least=MIN_EXPANSION_S)      # the caller's time budget of the turn
        if nodes < 1 or room.too_short:
            logger.info("Tree search skipped: no expansion fits %.0f s", room.seconds)
            return None
        budget = room.seconds
        from engine.agents.strategy.strategy_budget import gate
        estimator = gate(loop)                  # measured speed vs time left (inert without measurements)
        if estimator is not None:
            nodes = estimator.tree_search(nodes, steps=steps)
            if nodes < 1:
                return None                     # the caller may still try best-of-N (it is gated the same way)
        loop._trace.event("tree_search", f"{nodes} expansions of {steps} steps ({why})", problem=False)
        record = await run_tree_search(context, task, base, nodes=nodes, steps=steps, budget_s=budget,
                                       turn_report=final_text, turn_seconds=turn_seconds,
                                       llm_value=bool(getattr(settings, "tree_search_llm_value", True)))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Tree search not completed: %s", exc, exc_info=True)
        return None
    count = len(record.attempts)
    pick = record.auto_pick
    picked = record.attempt(pick) if pick else None
    if picked is None and record.validated is False:
        text = str(msg("Tree search: {count} nodes explored, none passed the mandatory checks ({reason}). The changes "
                       "above stay but are NOT verified: treat them as a partial fix. The Arena card lists the nodes.",
                       count=count, reason=record.not_eligible(record.attempts[0])))
    elif picked is None:
        text = str(msg("Tree search: {count} nodes explored, none produced a usable change; the changes above stay.",
                       count=count))
    elif pick == 1:
        text = str(msg("Tree search: I explored {count} partial attempts at this task and the changes above are the "
                       "best ({reason}). The Arena card lets you apply another node instead.", count=count,
                       reason=_reason_text(picked)))
    else:
        summary = msg("Tree search: replace the changes of this turn with node {number} ({reason}); a restore point "
                      "is created.", number=pick, reason=_reason_text(picked))
        switched = await switch_with_permission(services, loop, context, record, pick, str(summary), emit)
        if switched is None:
            text = str(msg("Tree search: switching to node {number} failed and the project may be partially "
                           "switched: use \"Undo changes\" to go back. The Arena card lists the nodes.", number=pick))
        elif switched:
            text = str(msg("Tree search: I explored {count} partial attempts at this task and applied node {number} "
                           "instead of the changes above ({reason}). \"Undo changes\" reverts it; the Arena card lets "
                           "you apply another node.", count=count, number=pick, reason=_reason_text(picked)))
        else:
            text = str(msg("Tree search: node {number} looks better ({reason}) but was not applied; the changes above "
                           "stay. You can apply it from the Arena card.", number=pick, reason=_reason_text(picked)))
    try:
        await _announce(services, context, transcript, model_name, text, record, emit)
    except Exception as exc:
        logger.warning("Tree search card not attached: %s", exc)
    return record


class _EligibilitySettings:
    """The agent settings seen by best_of_n.trigger with best_of_n "auto" (its effort / failure rules)."""

    best_of_n = "auto"

    def __init__(self, base: Any):
        self._base = base

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)
