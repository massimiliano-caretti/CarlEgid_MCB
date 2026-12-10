"""
The agents board's engine side (engine/agents/chat/agent_sessions.py, PC-3.5): the caller's running sessions from
the runner's memory (state, activity, sub-agents, the undecided permission requests as the chat got them without
the arguments, the batch item), the ones that need the person first; the size of each turn's changes from its
restore point, counted in lines and cached per chat and per file.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.chat import agent_sessions as board
from engine.agents.runs import agent_runs
from engine.agents.runs.turn_broadcast import TurnBroadcast
from engine.coding.batch.registry import BatchRegistry
from engine.coding.workspace.checkpoints import CheckpointStore
from engine.core import stream_events


class Conversations:
    def __init__(self, chats):
        self.chats = chats

    def get_conversation(self, conversation_id):
        return self.chats.get(conversation_id)

    @staticmethod
    def belongs_to(conversation, user_id):
        return bool(conversation) and conversation.get("user_id") == user_id


class Permissions:
    def __init__(self, pending):
        self.pending = pending                           # request_id -> chat

    def conversation_of(self, request_id):
        return self.pending.get(request_id)


class Runner:
    def __init__(self, broadcasts, states, users):
        self.broadcasts, self.states, self.users = broadcasts, states, users

    def active_conversations(self, user_id=None, all_users=True):
        return [cid for cid, uid in self.users.items() if all_users or uid == user_id]

    def turn_broadcast(self, conversation_id):
        return self.broadcasts.get(conversation_id)

    def chat_state(self, conversation_id):
        return self.states.get(conversation_id, "idle")


def permission(request_id, tool="run_shell"):
    event = stream_events.permission_request(request_id, tool, {"command": "x" * 5000}, "Run the tests", "")
    event.data["impact"] = {"hosts": ["pypi.org"], "ask": ["hosts"], "grants": ["allow_turn"]}
    return event


def make_world():
    chats = {cid: {"id": cid, "title": title, "user_id": uid, "model": "qwen-test"}
             for cid, title, uid in (("c1", "Parser work", None), ("c2", "Docs", None), ("c3", "Mario's", "mario"))}
    one, two = TurnBroadcast("c1", None), TurnBroadcast("c2", None)
    agent_runs.install(None)

    async def emit():
        await two.emit(permission("p1"))
        await two.emit(permission("p2", "write_file"))
        await two.emit(stream_events.permission_resolved("p2", "allow_once"))     # decided in the chat
        await two.emit(permission("p3"))                                        # the manager forgot it: decided now
    asyncio.run(emit())
    one.activity.model = "qwen-test"
    one.activity.steps = 3
    one.activity.set_phase("tool:read_file", label="dates.py")
    one.agents.start("explorer", "explorer", "Where is greet?")
    services = SimpleNamespace(conversations=Conversations(chats), permissions=Permissions({"p1": "c2"}),
                               checkpoints=None, settings=None)
    runner = Runner({"c1": one, "c2": two}, {"c1": "running", "c2": "running", "c3": "queued"},
                    {"c1": None, "c2": None, "c3": "mario"})
    return runner, services


def test_the_callers_sessions_with_the_ones_that_need_him_first():
    runner, services = make_world()
    rows = board.sessions(runner, services, None)
    assert [row["conversation_id"] for row in rows] == ["c2", "c1"]                    # waiting first; c3 not his
    waiting, running = rows
    assert waiting["state"] == "waiting" and waiting["title"] == "Docs"
    assert [p["request_id"] for p in waiting["permissions"]] == ["p1"]               # p2 decided, p3 gone
    shown = waiting["permissions"][0]
    assert "arguments" not in shown and shown["summary"] == "Run the tests"
    assert shown["impact"]["grants"] == ["allow_turn"]
    assert running["state"] == "running" and running["model"] == "qwen-test" and running["agents"] == 1
    assert running["activity"]["phase"] == "tool:read_file" and running["activity"]["tool"] == "read_file"
    assert running["activity"]["label"] == "dates.py" and running["activity"]["step"] == 3
    assert running["diff"] is None and running["batch"] is None and running["permissions"] == []
    mario = board.sessions(runner, services, "mario")
    assert [(row["conversation_id"], row["state"], row["activity"]) for row in mario] == [("c3", "queued", {})]
    agent_runs.install(None)


def test_a_batch_item_is_named_on_its_card_and_the_owner_gets_the_counts():
    runner, services = make_world()
    assert board.batch_items(services) == {} and board.batches_view(services) is None    # no batch since the start
    registry = BatchRegistry(clock=lambda: 1000.0)
    services._coding_batches = registry
    registry.report("b1", {"title": "Fix issues", "jobs": 2, "items": [
        {"n": 1, "title": "one", "state": "running", "branch": "carlegid/batch-b1-1-one", "conversation_id": "c1"},
        {"n": 2, "title": "two", "state": "queued"}, {"n": 3, "title": "three", "state": "done", "insertions": 4}]})
    rows = {row["conversation_id"]: row for row in board.sessions(runner, services, None)}
    assert rows["c1"]["batch"] == {"id": "b1", "title": "Fix issues", "n": 1, "branch": "carlegid/batch-b1-1-one",
                                   "state": "running"}
    assert board.batches_view(services) == [{"id": "b1", "title": "Fix issues", "state": "running", "total": 3,
                                             "counts": {"running": 1, "queued": 1, "done": 1}, "elapsed_s": 0}]
    agent_runs.install(None)


def test_the_size_of_the_turns_changes_counted_and_cached(tmp_path):
    store = CheckpointStore(tmp_path / "checkpoints")
    project = tmp_path / "project"
    project.mkdir()
    edited, created, untouched = project / "dates.py", project / "new.py", project / "same.py"
    edited.write_text("a\nb\nc\nd\n", encoding="utf-8")
    untouched.write_text("same\n", encoding="utf-8")
    store.begin("c1", "fix")
    store.save_original("c1", edited, edited.read_bytes())
    store.save_original("c1", created, None)
    store.save_original("c1", untouched, untouched.read_bytes())               # edited and put back: no change
    edited.write_text("a\nB\nc\nd\ne\n", encoding="utf-8")
    created.write_text("1\n2\n3\n", encoding="utf-8")
    clock = [100.0]
    counter = board.DiffCounter(clock=lambda: clock[0])
    services = SimpleNamespace(checkpoints=store)
    rows = [{"conversation_id": "c1"}, {"conversation_id": "c2"}]
    counter.add(services, rows)
    assert rows[0]["diff"] == {"files": 2, "insertions": 5, "deletions": 1, "counted": True}
    assert rows[1]["diff"] is None                                                 # no edit yet in its turn
    created.write_text("1\n", encoding="utf-8")
    again = [{"conversation_id": "c1"}]
    counter.add(services, again)
    assert again[0]["diff"]["insertions"] == 5                                    # within DIFF_EVERY_S: kept
    clock[0] += board.DIFF_EVERY_S
    counter.add(services, again)
    assert again[0]["diff"] == {"files": 2, "insertions": 3, "deletions": 1, "counted": True}
    counter.add(SimpleNamespace(checkpoints=None), again)                         # no restore points: unchanged


def test_line_counts_and_a_file_too_big_to_count(tmp_path, monkeypatch):
    assert board.line_counts(None, "a\nb\n") == (2, 0) and board.line_counts("a\nb\n", None) == (0, 2)
    assert board.line_counts("a\nb\nc\n", "a\nX\nc\nd\n") == (2, 1) and board.line_counts("a", "a") == (0, 0)
    store = CheckpointStore(tmp_path / "checkpoints")
    big = tmp_path / "big.txt"
    big.write_text("x\n", encoding="utf-8")
    store.begin("c1", "big")
    store.save_original("c1", big, big.read_bytes())
    big.write_text("y\n" * 10, encoding="utf-8")
    monkeypatch.setattr(board, "MAX_DIFF_BYTES", 8)
    assert board.DiffCounter().count(store, "c1") == {"files": 1, "insertions": 0, "deletions": 0, "counted": False}


def test_the_broadcast_and_the_runner_expose_what_the_board_reads():
    broadcast = TurnBroadcast("c9", None)
    agent_runs.install(None)

    async def emit():
        await broadcast.emit(permission("q1"))
        await broadcast.emit(stream_events.status("working"))
        await broadcast.emit(permission("q2"))
        await broadcast.emit(stream_events.permission_resolved("q1", "deny"))
    asyncio.run(emit())
    assert [event.data["request_id"] for event in broadcast.open_requests()] == ["q2"]

    from engine.agents.chat.streaming import TurnStreamingMixin

    class Task:
        def __init__(self, done):
            self._done = done

        def done(self):
            return self._done

    runner = TurnStreamingMixin()
    runner._active = {"c9": Task(False), "c8": Task(True)}
    runner._broadcasts = {"c9": broadcast, "c8": TurnBroadcast("c8", None)}
    agent_runs.install(None)
    assert runner.turn_broadcast("c9") is broadcast
    assert runner.turn_broadcast("c8") is None and runner.turn_broadcast("nope") is None
