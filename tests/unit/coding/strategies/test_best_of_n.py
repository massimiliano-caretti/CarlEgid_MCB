"""
Automatic best-of-N with a hybrid verifier (engine/agents/strategy/best_of_n.py, engine/agents/specialists/arena_runner.py,
engine/coding/strategies/arena.py):

  - scoring with cross tests, critic model and the pairwise bonus; pairwise judge in both orders
  - adaptive N (effort, difficulty, GPU, time budget) and when it triggers (deep/heavy, setting; never a failed turn below deep)
  - arena run: tests written by one attempt run on the others, optional critic model (only when installed), auto pick
  - best-of-N records: switching the project between attempts (override), conflicts
  - MULTI-TURN through the real ChatRunner: a deep coding turn gets a second isolated attempt, the hybrid verifier
    picks it, the switch goes through the permission system, the Arena card is saved and the next turn works
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.strategy import best_of_n as B
from engine.coding.strategies.arena import BEST_OF_N, PAIRWISE_BONUS, ArenaError, AttemptResult, score_attempt
from engine.coding.workspace.worktrees import FileChange, text_hash


def make_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    return root


def make_context(services, project_root=None, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    conversation = services.conversations.create_conversation()
    if project_root:
        services.conversations.update_conversation(conversation["id"], code_folder=str(project_root))
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def fake_specialist(monkeypatch, behaviour):
    calls = []

    async def run_specialist(agent, task, context, isolation=None):
        number = int(re.search(r"#(\d+)", isolation.label).group(1))
        calls.append((number, isolation.options, Path(isolation.project_root)))
        behaviour(number, Path(isolation.project_root))
        return f"attempt {number} done", []

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist", run_specialist)
    return calls


# --------------------------------------------------------------------------- #
# Scoring, pairwise judge, adaptive N, trigger
# --------------------------------------------------------------------------- #

def test_hybrid_score_signals():
    base = dict(status="done", tests_ran=True, tests_passed=2, judge_rating=6, diff_lines=10, changes=[{}])
    plain = score_attempt(AttemptResult(1, **base), True)
    crossed_ok = score_attempt(AttemptResult(2, **base, cross_ran=True, cross_passed=3), True)
    crossed_bad = score_attempt(AttemptResult(3, **base, cross_ran=True, cross_failed=3), True)
    assert crossed_ok > plain > crossed_bad
    critic_high = score_attempt(AttemptResult(4, **base, critic_rating=10), True)
    assert critic_high > plain
    won = score_attempt(AttemptResult(5, **base, pairwise_won=True), True)
    assert won == pytest.approx(plain + PAIRWISE_BONUS)
    assert score_attempt(AttemptResult(6, status="done", tests_ran=True, tests_passed=9, judge_rating=10,
                                       changes=[{}], pairwise_won=True, critic_rating=10), True) <= 100


def test_pairwise_judge_needs_both_orders_to_agree(services):
    from engine.agents.specialists.arena_runner import pairwise_judge
    from engine.coding.strategies.arena import ArenaRecord

    record = ArenaRecord("a1", "c", "/tmp", "fix add")
    first = AttemptResult(1, diff="+a", tests_ran=True, tests_passed=1)
    second = AttemptResult(2, diff="+b", tests_ran=True, tests_passed=1)
    prompts = []
    replies = []

    async def chat(model, messages, **kwargs):
        prompts.append(messages[-1]["content"])
        return {"content": replies.pop(0)}

    services.ollama.chat = chat
    context = SimpleNamespace(services=services, model_name="m")
    replies[:] = ["WINNER: A\nREASON: handles negatives", "WINNER: B\nREASON: handles negatives"]
    assert asyncio.run(pairwise_judge(context, record, first, second)) == 1
    assert record.pairwise["winner"] == 1 and "negatives" in record.pairwise["reason"]
    assert "CHANGE A (tests 1 passed / 0 failed / 0 errors, 0 diff lines)" in prompts[0] and "+a" in prompts[0].split("CHANGE B")[0]
    assert "+b" in prompts[1].split("CHANGE B")[0]                         # the second call swaps the positions
    replies[:] = ["WINNER: A\nREASON: x", "WINNER: A\nREASON: y"]           # position bias: no winner
    assert asyncio.run(pairwise_judge(context, record, first, second)) is None and record.pairwise["winner"] is None
    replies[:] = ["no idea", "no idea"]
    assert asyncio.run(pairwise_judge(context, record, first, second)) is None


def test_adaptive_attempts_from_effort_difficulty_and_hardware():
    assert B.adaptive_attempts("deep", None, False, True, 100, 1800) == 2
    assert B.adaptive_attempts("heavy", None, False, True, 100, 1800) == 3
    assert B.adaptive_attempts("heavy", 9, True, True, 100, 1800) == 4               # capped at 4
    assert B.adaptive_attempts("heavy", 9, True, False, 100, 1800) == 2              # no GPU: at most 2
    assert B.adaptive_attempts("heavy", None, False, True, 1000, 1500) == 2          # only one extra attempt fits
    assert B.adaptive_attempts("deep", None, False, True, 1000, 500) == 1            # none fits: do not run
    assert B.adaptive_attempts("deep", None, False, True, 0, 40) == 2                # an attempt costs >= 30 s


def test_trigger_conditions(services):
    settings = SimpleNamespace(best_of_n="auto")
    context = SimpleNamespace(project_root=Path("/p"), restricted=False, computer_access=True, plan_mode=False,
                              agent_label="")
    loop = SimpleNamespace(modified_files=[Path("/p/a.py")], last_test_ok=True, stop_reason="finished", verification=None)
    assert B.trigger(settings, loop, context, "normal") == ""
    assert B.trigger(settings, loop, context, "deep") == "effort"
    assert B.trigger(settings, loop, context, "heavy") == "effort"
    # A failed / stuck / error turn below deep effort: no automatic best-of-N; from deep up as before
    loop.last_test_ok = False
    assert B.trigger(settings, loop, context, "normal") == ""
    loop.last_test_ok, loop.verification = None, SimpleNamespace(last_report=SimpleNamespace(blocking=[object()]))
    assert B.trigger(settings, loop, context, "normal") == ""
    for stop in ("stuck", "strategy_stop", "step_limit", "error"):
        stopped = SimpleNamespace(modified_files=[Path("/p/a.py")], last_test_ok=False, stop_reason=stop,
                                  verification=None)
        assert B.trigger(settings, stopped, context, "normal") == ""
        assert B.trigger(settings, stopped, context, "deep") == B.trigger(settings, stopped, context, "heavy") == "effort"
        assert B.trigger(SimpleNamespace(best_of_n="on"), stopped, context, "normal") == "on"   # explicit: unchanged
    assert B.trigger(settings, loop, context, "fast") == ""
    assert B.trigger(SimpleNamespace(best_of_n="off"), loop, context, "heavy") == ""
    assert B.trigger(SimpleNamespace(best_of_n="on"), SimpleNamespace(modified_files=[Path("x")]), context, "normal") == "on"
    for change in ({"restricted": True}, {"computer_access": False}, {"plan_mode": True}, {"agent_label": "coder"}):
        assert B.trigger(settings, loop, SimpleNamespace(**{**vars(context), **change}), "deep") == ""
    assert B.trigger(settings, SimpleNamespace(modified_files=[]), context, "deep") == ""


# --------------------------------------------------------------------------- #
# Arena: cross tests, critic model, automatic pick
# --------------------------------------------------------------------------- #

def test_arena_cross_tests_critic_and_auto_pick(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.arena import ArenaTool

    project = make_project(tmp_path / "proj")

    def behaviour(number, root):
        if number == 1:
            (root / "calc.py").write_text("def add(a, b):\n    return a * b\n")             # wrong
            (root / "test_extra_one.py").write_text("from calc import add\n\n\ndef test_double():\n"
                                                    "    assert add(2, 2) == 4\n")          # passes on both
        else:
            (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")             # right
            (root / "test_extra_two.py").write_text("from calc import add\n\n\ndef test_small():\n"
                                                    "    assert add(1, 2) == 3\n")          # fails on a * b

    fake_specialist(monkeypatch, behaviour)
    critic_calls = []

    async def chat(model, messages, **kwargs):
        if model == "critic:1b":
            critic_calls.append(messages[-1]["content"])
            return {"content": "RATING: 9" if "a + b" in messages[-1]["content"] else "RATING: 2"}
        return {"content": "RATING: 7\nSUMMARY: fine."}

    async def get_model(name):
        return SimpleNamespace(name=name) if name == "critic:1b" else None

    services.ollama.chat = chat
    services.models.get = get_model
    services.settings.agent.arena_critic_model = "critic:1b"
    context = make_context(services, project)
    result = asyncio.run(ArenaTool().run({"task": "fix add", "attempts": 2}, context))
    record = services.arenas.get(result.cards[0]["arena_id"])
    one, two = record.attempt(1), record.attempt(2)
    assert (one.cross_ran, one.cross_passed, one.cross_failed) == (True, 0, 1)      # attempt 2's test fails on it
    assert (two.cross_ran, two.cross_passed, two.cross_failed) == (True, 1, 0)
    assert (one.critic_rating, two.critic_rating) == (2, 9) and len(critic_calls) == 2
    assert record.auto_pick == 2 and "score" in record.pick_reason and record.public()["best_attempt"] == 2
    assert "Automatic pick: attempt 2" in result.output and "other attempts' tests 1/1" in result.output
    assert services.worktrees.list() == [] and "a - b" in (project / "calc.py").read_text()   # nothing applied

    # the critic model is never used (nor pulled) when it is not installed
    services.settings.agent.arena_critic_model = "missing:7b"
    critic_calls.clear()
    asyncio.run(ArenaTool().run({"task": "fix add", "attempts": 2}, make_context(services, project)))
    assert critic_calls == []


# --------------------------------------------------------------------------- #
# Best-of-N records: switching the project between attempts
# --------------------------------------------------------------------------- #

def test_best_of_n_switch_and_conflicts(services, tmp_path):
    project = make_project(tmp_path / "proj")
    original = (project / "calc.py").read_text()
    turn = "def add(a, b):\n    return a * b\n"
    (project / "calc.py").write_text(turn)                                   # the turn's change is in the project
    context = make_context(services, project)
    store = services.arenas
    record = store.create(context.conversation_id, project, "fix add", kind=BEST_OF_N)
    first, second = AttemptResult(1, status="done"), AttemptResult(2, status="done")
    first.set_changes([FileChange("calc.py", original, turn, text_hash(original))], [])
    second.set_changes([FileChange("calc.py", original, "def add(a, b):\n    return a + b\n", text_hash(original)),
                        FileChange("notes.md", None, "why\n", "")], [])
    record.attempts, record.status, record.applied_attempt = [first, second], "applied", 1
    store.save(record)
    assert record.public()["switchable"]

    written = store.apply(services, store.get(record.id), 2)                 # the user overrides the pick
    assert sorted(written) == ["calc.py", "notes.md"] and "a + b" in (project / "calc.py").read_text()
    saved = store.get(record.id)
    assert saved.applied_attempt == 2 and saved.status == "applied" and saved.attempt(1).changes   # still switchable
    with pytest.raises(ArenaError):
        store.apply(services, saved, 2)                                       # already applied
    store.apply(services, saved, 1)                                          # back to the turn's own changes
    assert (project / "calc.py").read_text() == turn and not (project / "notes.md").exists()
    (project / "calc.py").write_text("edited by the user\n")
    with pytest.raises(ArenaError):
        store.apply(services, store.get(record.id), 2)                      # conflict: nothing written
    assert (project / "calc.py").read_text() == "edited by the user\n"
    with pytest.raises(ArenaError):
        store.discard(store.get(record.id))


def test_turn_changes_need_a_restore_point(services, tmp_path):
    project = make_project(tmp_path / "proj")
    context = make_context(services, project)
    assert B.turn_changes(services, context) == []
    services.checkpoints.begin(context.conversation_id, "turn")
    services.checkpoints.save_original(context.conversation_id, project / "calc.py", (project / "calc.py").read_bytes())
    (project / "calc.py").write_text("def add(a, b):\n    return b + a\n")
    services.checkpoints.save_original(context.conversation_id, project / "new.py", None)
    (project / "new.py").write_text("X = 1\n")
    changes = {c.path: c for c in B.turn_changes(services, context)}
    assert changes["calc.py"].before == "def add(a, b):\n    return a - b\n" and changes["new.py"].before is None
    assert "b + a" in changes["calc.py"].after


# --------------------------------------------------------------------------- #
# MULTI-TURN through the chat runner
# --------------------------------------------------------------------------- #

MODEL = "m-best"


class ScriptedModel:
    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []
        self.side: list[str] = []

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
        self.side.append(str(messages[-1]["content"]))
        return {"content": ""}


def write_call(path, content, text=""):
    return {"message": {"content": text, "tool_calls": [{"function": {"name": "write_file",
                                                                       "arguments": {"path": path, "content": content}}}]},
            "done": True}


def chat_with_project(services, tmp_path, monkeypatch):
    """A ChatRunner on a scripted model, a chat bound to the calc project; (runner, fake, specialist, project, chat)."""
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    services.settings.agent.best_of_n = "auto"                # off by default until the F113b A/B: on here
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
    specialist = fake_specialist(monkeypatch, lambda number, root: (root / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n"))
    runner = ChatRunner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))
    return runner, fake, specialist, project, conversation_id


def test_failed_turn_below_deep_effort_gets_no_best_of_n(services, tmp_path, monkeypatch):
    """Normal effort, the turn's own attempt fails its tests, then a follow-up: no extra attempts (they would reuse
    the same model for up to best_of_n_max_s), the turn's changes stay, no Arena card."""
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake, specialist, project, conversation_id = chat_with_project(services, tmp_path, monkeypatch)

    async def drain(request):
        return [json.loads(sse[6:]) async for sse in runner.stream_turn(request)]

    async def scenario():
        fake.scripts = [{"message": {"content": "", "tool_calls": [{"function": {"name": "read_file",
                                                                          "arguments": {"path": "calc.py"}}}]},
                         "done": True},
                        write_call("calc.py", "def add(a, b):\n    return a * b\n"),
                        {"message": {"content": "Fixed add."}, "done": True}]
        first = await drain(ChatTurnRequest(conversation_id=conversation_id, message="Fix add in calc.py: add(2, 3) "
                                            "must return 5.", model=MODEL, language="en", effort="normal",
                                            verification="light", full_access=True))
        fake.scripts = [{"message": {"content": "It multiplies."}, "done": True}]
        second = await drain(ChatTurnRequest(conversation_id=conversation_id, message="Thanks, what changed?",
                                             model=MODEL, language="en", effort="normal"))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second

    first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
    assert specialist == []
    assert "a * b" in (project / "calc.py").read_text()
    assert not [e for e in first if e["type"] == "attachment" and e["file"].get("kind") == "arena"]
    assert services.arenas.for_conversation(conversation_id) == []


def test_multi_turn_deep_turn_gets_best_of_n_and_switches_to_the_pick(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake, specialist, project, conversation_id = chat_with_project(services, tmp_path, monkeypatch)

    async def drain(request):
        return [json.loads(sse[6:]) async for sse in runner.stream_turn(request)]

    async def scenario():
        fake.scripts = [{"message": {"content": "", "tool_calls": [{"function": {"name": "read_file",
                                                                          "arguments": {"path": "calc.py"}}}]},
                         "done": True},
                        write_call("calc.py", "def add(a, b):\n    return a * b\n"),
                        {"message": {"content": "Fixed add."}, "done": True}]
        first = await drain(ChatTurnRequest(conversation_id=conversation_id, message="Fix add in calc.py: add(2, 3) "
                                            "must return 5.", model=MODEL, language="en", effort="deep",
                                            verification="light", full_access=True))
        fake.scripts = [{"message": {"content": "It now adds the numbers."}, "done": True}]
        second = await drain(ChatTurnRequest(conversation_id=conversation_id, message="Thanks, what changed?",
                                             model=MODEL, language="en", effort="normal"))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second

    first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    # attempt 2 ran in an isolated copy reset to the state BEFORE the turn, then won and was applied
    assert [number for number, _, _ in specialist] == [2]
    assert "a + b" in (project / "calc.py").read_text()
    cards = [e["file"] for e in first if e["type"] == "attachment" and e["file"].get("kind") == "arena"]
    assert cards and cards[0]["arena_kind"] == BEST_OF_N
    record = services.arenas.get(cards[0]["arena_id"])
    assert record.kind == BEST_OF_N and record.auto_pick == 2 and record.applied_attempt == 2
    assert record.attempt(1).hint == B.TURN_HINT and record.attempt(1).tests_failed == 1
    assert record.attempt(2).tests_passed == 1 and record.attempt(2).changes[0]["before"] == "def add(a, b):\n    return a - b\n"
    stored = services.conversations.list_messages(conversation_id)
    announcement = next(m for m in stored if m["role"] == "assistant" and str(m["content"]).startswith("Best of 2"))
    assert "applied attempt 2" in announcement["content"]
    assert any(a.get("kind") == "arena" for a in announcement.get("attachments") or [])
    # the next turn is a normal one: no other best-of-N, and the history includes the announcement
    assert len(services.arenas.for_conversation(conversation_id)) == 1
    assert any("Best of 2" in str(m.get("content")) for m in fake.calls[-1])
    assert stored[-1]["role"] == "assistant" and "adds the numbers" in stored[-1]["content"]
