"""
A graph of steps over CarlEgid (PC-6.2): nodes, edges, conditional edges, a typed shared state, a checkpoint after
every step, resume after a crash, and pauses a person decides through CarlEgid's permission dialogs.

    from typing import TypedDict
    from carlegid_sdk.graph import END, START, Graph, recipe_step, terminal_approver, turn_step

    class Fix(TypedDict, total=False):
        task: str
        plan: str
        result: dict

    graph = Graph("fix", state=Fix)
    graph.add_node("plan", turn_step("Plan how to: {task}. Do not change files yet.", into="plan"))
    graph.add_node("apply", recipe_step(RECIPE, params=lambda s: {"plan": s["plan"]}, into="result"),
                   interrupt_before=True, editable=["plan"], question="Apply this plan?")
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "apply")
    graph.add_conditional_edges("apply", lambda s: s["result"]["outcome"], {"passed": END, "failed": "plan"})
    app = graph.compile(options=CarlEgidOptions(cwd="~/project"), approver=terminal_approver)
    run = await app.run({"task": "the failing date test"}, run_id="fix-dates")
    run = await app.resume("fix-dates")          # after a crash, or to decide a pause later

A node is `action(state)` or `action(state, ctx)`, a function or a coroutine function; it returns a partial update of
the state (a dict of changed keys), None, or (dataclass schema) a whole new state. The CarlEgid steps (graph_nodes.py)
are nodes too: turn_step (a turn in the run's chat), recipe_step (a recipe run, its checks and retries), tool_step
(one tool through `carlegid mcp-serve`'s route). Every tool call inside them keeps its own permission policy and
dialogs; a pause's approval never approves anything else.

Rules checked by compile() (GraphError lists every problem): node names are unique, not START / END; every edge's
ends exist; START has exactly one plain edge; every node has exactly one way out (add_edge or add_conditional_edges,
END included); every node is reachable from START; a conditional edge's route map names existing nodes; on_reject
names an existing node or END; editable keys are keys of the state schema.
Runs (graph_run.py), checkpoints (graph_store.py), pauses (graph_approval.py), the state (graph_state.py).
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from carlegid_sdk.graph_approval import Approve, Approver, InterruptRequest, Reject, terminal_approver
from carlegid_sdk.graph_nodes import NodeError, recipe_step, tool_step, turn_step
from carlegid_sdk.graph_run import END, START, CompiledGraph, GraphRun, NodeContext
from carlegid_sdk.graph_state import GraphStateError, StateSchema
from carlegid_sdk.graph_store import CheckpointError, CheckpointStore

__all__ = ["END", "START", "Approve", "CheckpointError", "CheckpointStore", "CompiledGraph", "Graph", "GraphError",
           "GraphRun", "GraphStateError", "InterruptRequest", "NodeContext", "NodeError", "Reject", "recipe_step",
           "terminal_approver", "tool_step", "turn_step"]

NODE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,79}")
MAX_NODES = 200


class GraphError(ValueError):
    """A graph that cannot run; .problems lists every reason."""

    def __init__(self, problems: list[str]):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class NodeSpec:
    name: str
    action: Callable[..., Any]
    interrupt_before: bool = False
    interrupt_after: bool = False
    question: str = ""
    editable: tuple[str, ...] = ()
    on_reject: str | None = None
    takes_context: bool = False


@dataclass(frozen=True)
class Branch:
    """A conditional edge: route(state) -> a key of `routes` (or a node name / END when routes is None)."""
    route: Callable[[Any], Any]
    routes: dict[str, str] | None = None


# --------------------------------------------------------------------------- #
# The builder
# --------------------------------------------------------------------------- #

class Graph:
    def __init__(self, name: str, state: Any):
        if not isinstance(name, str) or not NODE_NAME.fullmatch(name):
            raise GraphError([f"graph name {name!r}: a letter, then letters, digits, '.', '_' or '-' (80 at most)"])
        self.name = name
        self.schema = StateSchema.of(state)
        self.nodes: dict[str, NodeSpec] = {}
        self.edges: dict[str, str] = {}
        self.branches: dict[str, Branch] = {}
        self._problems: list[str] = []

    def add_node(self, name: str, action: Callable[..., Any], *, interrupt_before: bool = False,
                 interrupt_after: bool = False, question: str = "", editable: list[str] | tuple[str, ...] = (),
                 on_reject: str | None = None) -> "Graph":
        """A step. interrupt_before / interrupt_after: a pause a person decides (graph_approval.py) before the step
        runs / after it committed; `question` is shown in the dialog, `editable` are the state keys the person may
        change there; on_reject: the node that runs when the pause is refused (None: the run ends "rejected")."""
        if name in (START, END) or not isinstance(name, str) or not NODE_NAME.fullmatch(name):
            self._problems.append(f"node name {name!r}: a letter, then letters, digits, '.', '_' or '-'")
        elif name in self.nodes:
            self._problems.append(f"node {name}: added twice")
        elif not callable(action):
            self._problems.append(f"node {name}: its action is not callable")
        else:
            self.nodes[name] = NodeSpec(name, action, bool(interrupt_before), bool(interrupt_after), str(question),
                                        tuple(editable), on_reject, _takes_context(action))
        return self

    def add_edge(self, source: str, target: str) -> "Graph":
        if source == END:
            self._problems.append("no edge can leave END")
        elif source in self.edges or source in self.branches:
            self._problems.append(f"{source}: has a way out already (one edge or one conditional edge per node)")
        else:
            self.edges[source] = target
        return self

    def set_entry_point(self, name: str) -> "Graph":
        return self.add_edge(START, name)

    def add_conditional_edges(self, source: str, route: Callable[[Any], Any],
                              routes: dict[str, str] | None = None) -> "Graph":
        """After `source`, route(state) chooses: a key of `routes`, or (routes None) a node name or END."""
        if source in (START, END):
            self._problems.append(f"{source}: conditional edges leave a node")
        elif source in self.edges or source in self.branches:
            self._problems.append(f"{source}: has a way out already (one edge or one conditional edge per node)")
        elif not callable(route):
            self._problems.append(f"{source}: the route is not callable")
        else:
            mapped = {str(key): value for key, value in routes.items()} if routes is not None else None
            self.branches[source] = Branch(route, mapped)
        return self

    # -- checks -------------------------------------------------------------

    def problems(self) -> list[str]:
        problems = list(self._problems)
        known = set(self.nodes) | {END}
        if len(self.nodes) > MAX_NODES:
            problems.append(f"at most {MAX_NODES} nodes")
        if START not in self.edges:
            problems.append("no entry point: add_edge(START, <node>)")
        for source, target in self.edges.items():
            if source != START and source not in self.nodes:
                problems.append(f"edge {source} -> {target}: no node {source}")
            if target not in known:
                problems.append(f"edge {source} -> {target}: no node {target}")
        for source, branch in self.branches.items():
            if source not in self.nodes:
                problems.append(f"conditional edges of {source}: no node {source}")
            if branch.routes is not None:
                problems += [f"conditional edge {source} [{key}] -> {target}: no node {target}"
                             for key, target in branch.routes.items() if target not in known]
        for name, spec in self.nodes.items():
            if name not in self.edges and name not in self.branches:
                problems.append(f"node {name}: no way out (add_edge({name!r}, END) to finish there)")
            if spec.on_reject is not None and spec.on_reject not in known:
                problems.append(f"node {name}: on_reject {spec.on_reject} is not a node")
            if spec.on_reject is not None and not (spec.interrupt_before or spec.interrupt_after):
                problems.append(f"node {name}: on_reject without a pause (interrupt_before / interrupt_after)")
            problems += [f"node {name}: editable {key} is not a key of the state schema"
                         for key in spec.editable if key not in self.schema.fields]
        unreached = set(self.nodes) - self._reachable()
        problems += [f"node {name}: not reachable from START" for name in sorted(unreached)]
        return problems

    def _reachable(self) -> set[str]:
        seen, todo = set(), [self.edges.get(START)]
        while todo:
            name = todo.pop()
            if name is None or name in seen or name not in self.nodes:
                continue
            seen.add(name)
            spec = self.nodes[name]
            todo += [self.edges.get(name), spec.on_reject]
            branch = self.branches.get(name)
            if branch is not None:
                todo += list(branch.routes.values()) if branch.routes is not None else list(self.nodes)
        return seen

    def validate(self) -> None:
        problems = self.problems()
        if problems:
            raise GraphError(problems)

    def digest(self) -> str:
        """The structure's fingerprint (nodes, pauses, edges, routes, state schema): a checkpoint of another one is
        not resumed by this graph. A node's code is not part of it: fixing a step's body keeps its runs resumable."""
        structure = {
            "graph": self.name, "state": self.schema.describe(), "edges": sorted(self.edges.items()),
            "nodes": {name: [spec.interrupt_before, spec.interrupt_after, list(spec.editable), spec.on_reject]
                      for name, spec in sorted(self.nodes.items())},
            "branches": {name: sorted(branch.routes.items()) if branch.routes is not None else None
                         for name, branch in sorted(self.branches.items())}}
        return hashlib.sha256(json.dumps(structure, sort_keys=True).encode()).hexdigest()[:32]

    def compile(self, *, checkpoints: Any = None, options: Any = None, transport: Any = None,
                approver: Approver | None = None, max_steps: int = 100) -> CompiledGraph:
        """The runnable graph (GraphError when it cannot run). checkpoints: a folder or a CheckpointStore (default
        ~/.carlegid/graph_runs); options / transport: CarlEgid's (CarlEgidOptions; the engine's HTTP client by default),
        used by the CarlEgid steps and the pauses; approver: who answers the pauses' dialogs (None: nobody here, the
        run stops paused and resumes later); max_steps: the most steps one run may take (a loop that never ends)."""
        self.validate()
        if max_steps < 1:
            raise GraphError(["max_steps must be at least 1"])
        store = checkpoints if isinstance(checkpoints, CheckpointStore) else CheckpointStore(checkpoints)
        return CompiledGraph(self, store, options=options, transport=transport, approver=approver,
                             max_steps=int(max_steps))


def _takes_context(action: Callable[..., Any]) -> bool:
    """Whether the action takes (state, ctx) rather than (state)."""
    try:
        parameters = [p for p in inspect.signature(action).parameters.values()
                      if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        variadic = any(p.kind == p.VAR_POSITIONAL for p in inspect.signature(action).parameters.values())
    except (TypeError, ValueError):
        return False
    return variadic or len(parameters) >= 2
