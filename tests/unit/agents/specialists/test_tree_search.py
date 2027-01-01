"""
Tree search over agent trajectories (engine/agents/strategy/tree_search.py):

  - UCT bookkeeping: selection order, backpropagation, exhausted / solved / dead nodes (pure, deterministic)
  - adaptive budget and the per-turn option
  - the search loop with a fake expansion (budget, failures, continuation task, record.tree)
  - MULTI-TURN through the real ChatRunner on a tiny repository: a deep coding turn with tree_search=True expands the
    root and then continues the turn's own node, the continuation fixes the bug, the search stops on the solved node,
    the switch goes through the permission system, the Arena card is saved and the next turn works
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from pathlib import Path
from types import SimpleNamespace

from engine.agents.strategy import best_of_n as B
from engine.agents.strategy import tree_search as T
from engine.coding.strategies.arena import TREE_SEARCH, AttemptResult
from engine.coding.workspace.worktrees import FileChange, text_hash


def make_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    return root


def make_context(services, project_root=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


# --------------------------------------------------------------------------- #
# The tree
# --------------------------------------------------------------------------- #

def test_uct_selection_expands_the_root_first_then_descends_by_value():
    tree = T.SearchTree(branching=2, max_depth=3)
    assert tree.select().id == T.ROOT
    tree.add(1, T.ROOT, 0.2)
    assert tree.select().id == T.ROOT                     # the root still has room for a child
    tree.add(2, T.ROOT, 0.8)
    assert tree.nodes[T.ROOT].visits == 2 and math.isclose(tree.nodes[T.ROOT].value_sum, 1.0)
    assert tree.select().id == 2                          # same visits: the better mean wins
    tree.add(3, 2, 0.9)
    assert tree.nodes[3].depth == 2 and tree.nodes[2].visits == 2 and tree.path(3) == [2, 3]
    assert tree.select().id == 2                          # node 2 still has room
    tree.add(4, 2, 0.1)
    chosen = tree.select()                                # node 2 is full: UCT over 1 and 2, then below
    assert chosen.id in (1, 3)
    assert tree.uct(tree.nodes[1], 4) > tree.nodes[1].mean


def test_ties_prefer_the_older_node_and_dead_solved_and_deep_nodes_are_not_expanded():
    tree = T.SearchTree(branching=1, max_depth=2)
    tree.add(1, T.ROOT, 0.5)
    assert tree.select().id == 1
    tree.add(2, 1, 0.5, dead=True)
    assert tree.select() is None                          # depth limit + dead leaf: exhausted
    solved = T.SearchTree(branching=2)
    solved.add(1, T.ROOT, 0.4)
    solved.add(2, T.ROOT, 1.0, solved=True)
    assert solved.solved().id == 2
    assert solved.select().id == 1                        # a solved node is never expanded
    data = solved.to_json()
    assert [n["id"] for n in data["nodes"]] == [0, 1, 2] and data["nodes"][2]["solved"]


def test_solved_needs_every_cheap_verifier_signal():
    good = AttemptResult(1, changes=[{}], tests_ran=True, tests_passed=3)
    assert T.is_solved(good)
    assert not T.is_solved(AttemptResult(1, changes=[{}], tests_ran=True, tests_passed=3, tests_failed=1))
    assert not T.is_solved(AttemptResult(1, changes=[{}], tests_ran=True, tests_passed=3, lint_errors=1))
    assert not T.is_solved(AttemptResult(1, changes=[{}], tests_ran=True, tests_passed=3, repro_ran=True,
                                         repro_passed=False))
    assert not T.is_solved(AttemptResult(1, changes=[{}]))           # no tests: never "solved"
    assert not T.is_solved(AttemptResult(1, tests_ran=True, tests_passed=3))   # no change


def test_adaptive_budget_and_mode():
    assert T.adaptive_nodes("deep", True, 5, 8, 2400) == 6
    assert T.adaptive_nodes("heavy", True, 5, 8, 2400) == 8
    assert T.adaptive_nodes("deep", False, 5, 8, 2400) == 3          # no GPU: fewer nodes
    assert T.adaptive_nodes("deep", True, 30, 8, 1000) == 3          # 260 s per node: 3 fit
    assert T.adaptive_nodes("deep", True, 30, 8, 100) == 0           # none fits: do not run
    assert T.adaptive_nodes("deep", True, 0, 8, 2400, configured=40) == T.MAX_NODES
    assert T.mode_of(SimpleNamespace(tree_search="off")) == T.MODE_OFF
    assert T.mode_of(SimpleNamespace(tree_search="on")) == T.MODE_ON
    assert T.mode_of(SimpleNamespace(tree_search="off"), override=True) == T.MODE_ON
    assert T.mode_of(SimpleNamespace(tree_search="on"), override=False) == T.MODE_OFF


# --------------------------------------------------------------------------- #
# The search loop with a fake expansion
# --------------------------------------------------------------------------- #

def test_search_loop_with_a_fake_expansion(services, tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    original = (project / "calc.py").read_text()
    turn = "def add(a, b):\n    return a * b\n"
    (project / "calc.py").write_text(turn)
    base = [FileChange("calc.py", original, turn, text_hash(original))]
    context = make_context(services, project)
    seen = []

    async def scored(context_, record, attempt, **kwargs):          # node 1: no worktree needed here
        attempt.status = "done"
        attempt.set_changes(list(kwargs.get("base_changes") or []), [])
        attempt.tests_ran, attempt.tests_failed = True, 1

    async def expand(attempt, start, task_text, options):
        seen.append((attempt.number, [c.after for c in start or []], "Continue a partial attempt" in task_text,
                     options["seed"]))
        if attempt.number == 3:
            raise RuntimeError("worktree not created")
        attempt.status = "done"
        attempt.report = f"node {attempt.number} report"
        attempt.set_changes([FileChange("calc.py", original, f"def add(a, b):\n    return a + b  # {attempt.number}\n",
                                        text_hash(original))], [])
        attempt.tests_ran, attempt.tests_passed, attempt.tests_failed = True, 1, 0 if attempt.number == 5 else 1

    async def no_pick(context_, record, **kwargs):
        record.auto_pick = max((a for a in record.attempts if a.changes), key=lambda a: a.score).number

    monkeypatch.setattr("engine.agents.specialists.arena_runner.running.run_attempt", scored)
    monkeypatch.setattr("engine.agents.specialists.arena_runner.running.verify_and_pick", no_pick)
    clock = iter(range(0, 10_000, 10))
    record = asyncio.run(T.run_tree_search(context, "fix add", base, nodes=6, steps=4, budget_s=10_000,
                                           turn_report="turn report", expand=expand, clock=lambda: next(clock)))
    assert record.kind == TREE_SEARCH and record.applied_attempt == 1 and record.status == "applied"
    # node 2 from the root (fresh), node 3 failed (dead), node 4 continues the best node, node 5 solves it: stop
    assert [s[0] for s in seen] == [2, 3, 4, 5]
    assert seen[0][1] == [] and not seen[0][2]
    assert record.attempt(3).status == "failed" and "worktree not created" in record.attempt(3).error
    nodes = {n["id"]: n for n in record.tree["nodes"]}
    assert nodes[3]["dead"] and nodes[5]["solved"]
    continued = [s for s in seen if s[2]]
    assert continued and all(s[1] for s in continued)                 # continuations start from the parent's changes
    assert nodes[5]["parent"] != 0 and record.auto_pick == 5
    assert services.arenas.get(record.id).tree["nodes"][0]["visits"] == 5
    assert services.worktrees.list() == []


def test_search_stops_at_the_time_budget(services, tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    context = make_context(services, project)
    original = (project / "calc.py").read_text()
    base = [FileChange("calc.py", original, "def add(a, b):\n    return b\n", text_hash(original))]
    expanded = []

    async def scored(context_, record, attempt, **kwargs):
        attempt.status = "done"
        attempt.set_changes(list(kwargs.get("base_changes") or []), [])

    async def expand(attempt, start, task_text, options):
        expanded.append(attempt.number)
        attempt.status = "done"

    async def no_pick(context_, record, **kwargs):
        record.auto_pick = 1

    monkeypatch.setattr("engine.agents.specialists.arena_runner.running.run_attempt", scored)
    monkeypatch.setattr("engine.agents.specialists.arena_runner.running.verify_and_pick", no_pick)
    ticks = iter([0, 0, 0, 200, 200, 400, 400, 600])                # every expansion "takes" 200 s
    record = asyncio.run(T.run_tree_search(context, "fix", base, nodes=10, steps=4, budget_s=450, expand=expand,
                                           clock=lambda: next(ticks, 10_000)))
    assert expanded == [2, 3] and len(record.attempts) == 3


# --------------------------------------------------------------------------- #
# MULTI-TURN through the chat runner
# --------------------------------------------------------------------------- #

MODEL = "m-tree"


class ScriptedModel:
    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: fix add in calc.py."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def test_multi_turn_tree_search_continues_a_node_and_switches_to_the_solved_one(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.llm.catalogue.model_registry import ModelInfo

    project = make_project(tmp_path / "proj")
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=16384)
    fake = ScriptedModel()

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 16384}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file"), services.tools.get("write_file")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def gpu(_services):
        return True

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    services.permissions.set_policy("write_file", "auto")
    monkeypatch.setattr(B, "gpu_available", gpu)
    specialist = []

    async def run_specialist(agent, task, context, isolation=None):
        number = int(re.search(r"#(\d+)", isolation.label).group(1))
        root = Path(isolation.project_root)
        current = (root / "calc.py").read_text()
        continuing = "Continue a partial attempt" in task
        specialist.append((number, continuing, current, isolation.max_steps))
        if continuing and "a * b" in current:
            (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")      # finishes the partial attempt
        else:
            (root / "calc.py").write_text("def add(a, b):\n    return a * b\n")      # a fresh attempt: still wrong
        return f"node {number}: changed calc.py", []

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist", run_specialist)
    runner = ChatRunner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))

    async def drain(request):
        return [json.loads(sse[6:]) async for sse in runner.stream_turn(request)]

    async def scenario():
        fake.scripts = [{"message": {"content": "", "tool_calls": [{"function": {"name": "read_file",
                                                                          "arguments": {"path": "calc.py"}}}]},
                         "done": True},
                        {"message": {"content": "", "tool_calls": [{"function": {"name": "write_file", "arguments": {
                            "path": "calc.py", "content": "def add(a, b):\n    return a * b\n"}}}]}, "done": True},
                        {"message": {"content": "Fixed add."}, "done": True}]
        first = await drain(ChatTurnRequest(conversation_id=conversation_id, message="Fix add in calc.py: add(2, 3) "
                                            "must return 5.", model=MODEL, language="en", effort="deep",
                                            verification="light", full_access=True, tree_search=True))
        fake.scripts = [{"message": {"content": "It now adds the numbers."}, "done": True}]
        second = await drain(ChatTurnRequest(conversation_id=conversation_id, message="Thanks, what changed?",
                                             model=MODEL, language="en", effort="normal"))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second

    first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    # node 2: fresh attempt from the state before the turn; node 3: continues node 1 (the turn: a * b) and fixes it
    assert [(n, c) for n, c, _, _ in specialist] == [(2, False), (3, True)]
    assert specialist[0][2] == "def add(a, b):\n    return a - b\n" and "a * b" in specialist[1][2]
    assert all(steps == services.settings.agent.tree_search_steps for *_, steps in specialist)
    assert "a + b" in (project / "calc.py").read_text()
    cards = [e["file"] for e in first if e["type"] == "attachment" and e["file"].get("kind") == "arena"]
    assert cards and cards[0]["arena_kind"] == TREE_SEARCH
    record = services.arenas.get(cards[0]["arena_id"])
    assert record.auto_pick == 3 and record.applied_attempt == 3 and record.public()["switchable"]
    nodes = {n["id"]: n for n in record.tree["nodes"]}
    assert nodes[3]["parent"] == 1 and nodes[3]["solved"] and nodes[2]["parent"] == 0
    assert record.attempt(3).changes[0]["before"] == "def add(a, b):\n    return a - b\n"
    stored = services.conversations.list_messages(conversation_id)
    announcement = next(m for m in stored if m["role"] == "assistant" and str(m["content"]).startswith("Tree search"))
    assert "applied node 3" in announcement["content"]
    # no best-of-N on top of the tree search; the next turn is a normal one and sees the announcement
    assert len(services.arenas.for_conversation(conversation_id)) == 1
    assert any("Tree search" in str(m.get("content")) for m in fake.calls[-1])
    assert stored[-1]["role"] == "assistant" and "adds the numbers" in stored[-1]["content"]
    assert services.worktrees.list() == []
