"""
Wave 2 review fixes of engine/agents (F-B1): arena test env without secrets, unclear finding re-checks,
best-of-N switch failures, changed files of the turn, plan attachments, interjections after the loop,
platform description of the prompts, virtual context after a restore, documents service off, per-chat caps.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest


def _context(services, **extra):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit, **extra)


# --------------------------------------------------------------------------- #
# 1. arena_runner: the test command runs with the plan's environment (no secrets in limits-only mode)
# --------------------------------------------------------------------------- #

def test_arena_test_command_drops_secrets_without_bubblewrap(services, tmp_path, monkeypatch):
    from engine.agents.specialists import arena_runner
    from engine.tools.code import execution as code_tools
    from engine.sandbox import core as sandbox

    monkeypatch.setattr(sandbox.mounts, "sandbox_prefix", lambda *args, **kwargs: [])     # limits only
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret")
    services.settings.agent.sandbox = "task"
    seen = {}

    async def fake_run(command, cwd, timeout, **kwargs):
        seen.update(kwargs)
        return 0, "1 passed in 0.01s"
    monkeypatch.setattr(code_tools, "run_process", fake_run)
    context = _context(services, project_root=tmp_path)
    result = asyncio.run(arena_runner.run_worktree_tests(context, tmp_path, "pytest -q", ""))
    assert result["passed"] == 1
    assert seen.get("base_env") is not None and "GITHUB_TOKEN" not in seen["base_env"]
    assert seen["extra_env"] == {"PYTHONPATH": str(tmp_path)}


# --------------------------------------------------------------------------- #
# 2. finding_check: an unclear model answer is undecided, only NOT_CONFIRMED downgrades
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("answer, expected", [("", ""), ("I am not sure, it depends", ""),
                                              ("NOT_CONFIRMED: the value is checked above", "unverified"),
                                              ("CONFIRMED - the index can be -1", "confirmed")])
def test_unclear_model_answer_keeps_the_finding(tmp_path, answer, expected):
    from engine.agents.review.finding_check import verify_findings
    from engine.agents.review.findings import Finding

    (tmp_path / "app.py").write_text("def pick(items, i):\n    return items[i - 1]\n")
    finding = Finding(severity="high", message="off by one when i is 0", evidence="app.py:2", file="app.py", line=2)

    async def ask(prompt, **kwargs):
        return answer
    counts = asyncio.run(verify_findings([finding], tmp_path, ask=ask))
    assert finding.verification == expected
    assert finding.blocking is (expected != "unverified")
    assert counts["unverified"] == (1 if expected == "unverified" else 0)


# --------------------------------------------------------------------------- #
# 3. best_of_n.switch_with_permission never raises; the failure is announced
# --------------------------------------------------------------------------- #

def _record(tmp_path):
    from engine.coding.strategies.arena import ArenaRecord, AttemptResult

    record = ArenaRecord("a" * 12, "chat", str(tmp_path), "task")
    record.attempts = [AttemptResult(1, status="done"), AttemptResult(2, status="done", score=0.9)]
    record.auto_pick = 2
    return record


@pytest.mark.parametrize("where", ["permission", "switch"])
def test_switch_failure_returns_none(tmp_path, monkeypatch, where):
    from engine.agents.strategy import best_of_n

    class Permissions:
        async def request(self, *args, **kwargs):
            if where == "permission":
                raise RuntimeError("permission stream closed")
            return True

    class Store:
        def switch(self, *args):
            raise OSError("disk full")
    monkeypatch.setattr(best_of_n, "arena_store", lambda services: Store())
    services = SimpleNamespace(permissions=Permissions())
    loop = SimpleNamespace(modified_files=[])
    context = SimpleNamespace(conversation_id="chat", project_root=tmp_path)
    result = asyncio.run(best_of_n.switch_with_permission(services, loop, context, _record(tmp_path), 2, "s", None))
    assert result is None


def test_best_of_n_announces_a_failed_switch(tmp_path, monkeypatch):
    from engine.agents.strategy import best_of_n, strategy_budget

    record = _record(tmp_path)
    announced = []

    async def fake_run(*args, **kwargs):
        return record

    async def no_gpu(services):
        return True

    async def failed_switch(*args):
        return None

    async def announce(services, context, transcript, model_name, text, record, emit):
        announced.append(text)
    monkeypatch.setattr(best_of_n, "trigger", lambda *args: "failed")
    monkeypatch.setattr(best_of_n, "turn_changes", lambda *args: ["change"])
    monkeypatch.setattr(best_of_n, "adaptive_attempts", lambda *args: 2)
    monkeypatch.setattr(best_of_n, "gpu_available", no_gpu)
    monkeypatch.setattr(best_of_n, "run_best_of_n", fake_run)
    monkeypatch.setattr(best_of_n, "switch_with_permission", failed_switch)
    monkeypatch.setattr(best_of_n, "_announce", announce)
    monkeypatch.setattr(strategy_budget.turn, "gate", lambda loop: None)
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(best_of_n_max_s=600,
                                                                              arena_attempt_timeout_s=60)))
    loop = SimpleNamespace(_trace=SimpleNamespace(event=lambda *a, **k: None))
    result = asyncio.run(best_of_n.maybe_best_of_n(services, loop, SimpleNamespace(), task="t", final_text="",
                                                   effort="deep", model_name="m", emit=None))
    assert result is record
    assert len(announced) == 1 and "failed" in announced[0] and "Undo changes" in announced[0]


# --------------------------------------------------------------------------- #
# 4. requirements.changed_files_of: all files reverted = nothing changed (no fallback to the loop's list)
# --------------------------------------------------------------------------- #

def test_reverted_files_are_not_reported_as_changed(tmp_path):
    from engine.agents.modes.requirements import changed_files_of

    path = tmp_path / "app.py"
    path.write_text("original\n")

    class Store:
        def turn_changes(self, conversation_id):
            return [(path, "original\n")]
    context = SimpleNamespace(project_root=tmp_path, conversation_id="c", services=SimpleNamespace(checkpoints=Store()))
    assert changed_files_of(context, [path]) == []
    path.write_text("changed\n")
    assert changed_files_of(context, [path]) == ["app.py"]


def test_changed_files_fall_back_without_a_store_or_on_error(tmp_path):
    from engine.agents.modes.requirements import changed_files_of

    path = tmp_path / "app.py"

    class Broken:
        def turn_changes(self, conversation_id):
            raise RuntimeError("manifest unreadable")
    for store in (None, Broken()):
        context = SimpleNamespace(project_root=tmp_path, conversation_id="c", services=SimpleNamespace(checkpoints=store))
        assert changed_files_of(context, [path]) == ["app.py"]


# --------------------------------------------------------------------------- #
# 5. plan_mode.update_plan: an attachment added after the message was loaded is kept
# --------------------------------------------------------------------------- #

def test_update_plan_keeps_attachments_added_meanwhile(services):
    from engine.agents.modes.plan_mode import plan_attachment, update_plan

    store = services.conversations
    conversation = store.create_conversation()
    reply = store.add_message(conversation["id"], "assistant", "1. a\n2. b")
    plan = plan_attachment("1. a\n2. b", reply["id"])
    store.set_attachments(reply["id"], [plan])
    stale = store.get_message(reply["id"])
    store.append_attachment(reply["id"], {"id": "preview-1", "kind": "preview", "name": "page"})
    updated = update_plan(services.database, stale, plan["id"], status="approved")
    assert updated["status"] == "approved"
    kinds = [a["id"] for a in store.get_message(reply["id"])["attachments"]]
    assert kinds == [plan["id"], "preview-1"]
    assert update_plan(services.database, stale, "missing", status="approved") is None


# --------------------------------------------------------------------------- #
# 6. Interjections after the loop's last safe point: queued=False, the client sends them normally
# --------------------------------------------------------------------------- #

def test_interject_refused_after_the_loop_finished(services):
    from engine.agents.chat.runner import ChatRunner

    async def scenario():
        runner = ChatRunner(services)
        cid = services.conversations.create_conversation()["id"]
        never = asyncio.get_running_loop().create_future()
        task = asyncio.ensure_future(never)
        runner._active[cid] = task
        events = []

        async def emit(event):
            events.append(event)
        hook = runner._make_safe_point_hook(cid, emit)
        hook.loop_started()
        assert runner.interject(cid, "first") is True
        assert await hook() is True and len(events) == 1               # delivered at the safe point
        hook.loop_finished()
        assert runner.interject(cid, "too late") is False              # no safe point follows: send it normally
        hook.loop_started()                                            # a fix round runs the loop again
        assert runner.interject(cid, "in the fix round") is True
        task.cancel()
    asyncio.run(scenario())


def test_agent_loop_tells_the_hook_when_a_run_starts_and_ends():
    from engine.agents.loop.agent_loop import AgentLoop

    calls = []

    class Hook:
        async def __call__(self):
            return False

        def loop_started(self):
            calls.append("started")

        def loop_finished(self):
            calls.append("finished")

    loop = AgentLoop.__new__(AgentLoop)
    loop._services = SimpleNamespace()
    loop._config = SimpleNamespace(stream_to_user=False)
    loop._trace = SimpleNamespace(event=lambda *a, **k: None, flush=lambda: None)
    loop._on_safe_point = Hook()

    async def steps():
        calls.append("steps")
        return "done"
    loop._run_steps = steps
    assert asyncio.run(loop.run()) == "done"
    assert calls == ["started", "steps", "finished"]

    async def failing():
        raise RuntimeError("model down")
    loop._run_steps = failing
    with pytest.raises(RuntimeError):
        asyncio.run(loop.run())
    assert calls[-1] == "finished"


# --------------------------------------------------------------------------- #
# 7. prompts: the real platform and desktop session, not "Linux (X11 desktop)" everywhere
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("system, env, expected, absent", [
    ("Linux", {"XDG_SESSION_TYPE": "wayland"}, "Linux 9.9 (Wayland desktop)", "X11"),
    ("Linux", {"XDG_SESSION_TYPE": "x11"}, "Linux 9.9 (X11 desktop)", "Wayland"),
    ("Linux", {"XDG_SESSION_TYPE": "tty"}, "Linux 9.9 (no graphical desktop)", "X11"),
    ("Linux", {}, "Linux 9.9", "desktop"),
    ("Darwin", {"XDG_SESSION_TYPE": "x11"}, "macOS 9.9", "X11"),
    ("Windows", {}, "Windows 9.9", "Linux"),
])
def test_system_description(monkeypatch, tmp_path, system, env, expected, absent):
    from engine.agents.prompts import prompts

    for name in ("XDG_SESSION_TYPE", "DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(prompts.platform, "system", lambda: system)
    monkeypatch.setattr(prompts.platform, "release", lambda: "9.9")
    prompts.system_description.cache_clear()
    try:
        assert prompts.system_description() == expected
        specialist = prompts.build_specialist_prompt("Role.", tmp_path)
        assert f"- System: {expected}," in specialist and absent not in specialist.split("- System:")[1].split("\n")[0]
        monkeypatch.setattr(prompts.platform, "system", lambda: "Other")
        assert prompts.system_description() == expected                # computed once per process
    finally:
        prompts.system_description.cache_clear()


# --------------------------------------------------------------------------- #
# 8. virtual context: indexes and placeholders are dropped when the database is restored
# --------------------------------------------------------------------------- #

def test_virtual_context_caches_follow_a_database_restore(services):
    from engine.agents.virtual_context import VirtualContext

    vc = VirtualContext(services)
    cid = services.conversations.create_conversation()["id"]
    vc.indexes.get(cid, vc.archive)
    vc.placeholders[(cid, "m1", "used")] = "[old placeholder]"
    vc.mark_recalled(cid, [1])
    old_indexes = vc.indexes
    vc.view(cid, [])
    assert vc.indexes is old_indexes and vc.placeholders                # same database: kept
    services.database.generation += 1                                  # what restore_from does
    vc.view(cid, [])
    assert vc.indexes is not old_indexes and not vc.placeholders and not vc._recalled


# --------------------------------------------------------------------------- #
# 9. turn_context._collection_note without the documents service
# --------------------------------------------------------------------------- #

def test_collection_note_without_knowledge_service():
    from engine.agents.chat.turn_context import TurnContextMixin

    holder = TurnContextMixin.__new__(TurnContextMixin)
    holder._services = SimpleNamespace(knowledge=None)
    assert holder._collection_note({"knowledge_collection": "abc"}, "user", None) == ""
    assert holder._collection_note(None, "user", "abc") == ""


# --------------------------------------------------------------------------- #
# 10. per-chat state is bounded (deleted chats do not accumulate)
# --------------------------------------------------------------------------- #

def test_tool_selector_per_chat_state_is_bounded():
    from engine.agents.tool_choice import tool_selector

    selector = tool_selector.ToolSelector.__new__(tool_selector.ToolSelector)
    selector._sticky, selector._enabled = {}, {}
    total = tool_selector.MAX_TRACKED_CHATS + 40
    for number in range(total):
        cid = f"chat-{number}"
        selector._sticky_selection(cid, ["read_file"])
        selector.remember_enabled(cid, ["web_search"])
        selector.edit_format_for(cid, lambda: SimpleNamespace(note="note"))
    for name in tool_selector.PER_CHAT_STATE:
        assert len(selector.__dict__[name]) <= tool_selector.MAX_TRACKED_CHATS
    last = f"chat-{total - 1}"
    assert selector._sticky[last] == ["read_file", "web_search"] and "chat-0" not in selector._sticky
    selector._sticky_selection("chat-50", ["read_file"])         # an old chat used again is the most recent
    selector._sticky_selection("new", ["read_file"])
    assert "chat-50" in selector._sticky


def test_virtual_context_clocks_and_numbers_are_bounded(services, monkeypatch):
    from engine.agents import virtual_context
    from engine.agents.virtual_context import archive as archive_module

    vc = virtual_context.VirtualContext(services)
    for number in range(virtual_context.MAX_TRACKED_CHATS + 30):
        vc.mark_recalled(f"chat-{number}", [1, 2])
    assert len(vc._recalled) == virtual_context.MAX_TRACKED_CHATS and "chat-0" not in vc._recalled
    assert not vc._cooling("chat-0", 1)
    vc._steps["chat-x"] = 0
    vc._recalled["chat-x"] = {7: 5}                                # a clock reset below the recall step
    assert not vc._cooling("chat-x", 7)
    monkeypatch.setattr(archive_module, "MAX_CACHED_NUMBERS", 10)
    for number in range(25):
        vc.archive._remember_number(("c", f"key-{number}"), number)
    assert len(vc.archive._numbers) == 10 and vc.archive._numbers.get(("c", "key-24")) == 24


def test_finished_embedding_tasks_are_dropped(services, monkeypatch):
    from engine.agents.virtual_context import VirtualContext

    monkeypatch.setattr(VirtualContext, "config", property(lambda self: SimpleNamespace(embeddings=True)))
    vc = VirtualContext(services)

    async def scenario():
        done = asyncio.get_running_loop().create_future()
        done.set_result(0)
        vc._embedding_tasks = {f"old-{n}": asyncio.ensure_future(done) for n in range(5)}

        async def nothing(conversation_id):
            return 0
        vc.embed_pending = nothing
        vc.schedule_embeddings("new")
        assert list(vc._embedding_tasks) == ["new"]
        await vc._embedding_tasks["new"]
    asyncio.run(scenario())


def test_debug_session_registry_is_bounded(tmp_path):
    from engine.agents.modes import debug_mode

    services = SimpleNamespace()
    config = SimpleNamespace(stream_to_user=True, coding=False)
    for number in range(debug_mode.MAX_TRACKED_CHATS + 10):
        loop = SimpleNamespace(_config=config, _services=services,
                               _ctx=SimpleNamespace(conversation_id=f"chat-{number}", workspace=tmp_path,
                                                    project_root=None, plan_mode=False))
        assert debug_mode.create_session(loop) is not None
    registry = getattr(services, debug_mode.REGISTRY_ATTRIBUTE)
    assert len(registry) == debug_mode.MAX_TRACKED_CHATS and "chat-0" not in registry


def test_a_queued_message_can_be_taken_back_until_a_safe_point_reads_it(services):
    """The owner, 2026-11-06: the bin and "send now" next to a queued message, as in Codex."""
    from engine.agents.chat.runner import ChatRunner

    async def scenario():
        runner = ChatRunner(services)
        cid = services.conversations.create_conversation()["id"]
        task = asyncio.ensure_future(asyncio.get_running_loop().create_future())
        runner._active[cid] = task
        events = []

        async def emit(event):
            events.append(event)
        hook = runner._make_safe_point_hook(cid, emit)
        hook.loop_started()
        assert runner.interject(cid, "first") and runner.interject(cid, "second")
        assert runner.withdraw(cid, "first") is True                  # still waiting: taken back
        assert runner.withdraw(cid, "first") is False                 # gone already
        assert await hook() is True and len(events) == 1               # only "second" is delivered
        assert "second" in str(events[0]) and "first" not in str(events)
        assert runner.withdraw(cid, "second") is False                # read: it is part of the answer now
        task.cancel()
    asyncio.run(scenario())
