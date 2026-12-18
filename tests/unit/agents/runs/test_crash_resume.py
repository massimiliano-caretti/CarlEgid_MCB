"""
Crash-safe resume (engine/agents/runs/turn_journal.py).

A "crash" is simulated by leaving a turn blocked in the middle (a tool that never returns,
or a model stream that stops) and then building a NEW services instance on the same
database file, as the engine does after a reboot: the leftover journal row must become an
interrupted turn with a valid transcript, and "Continue" must start a resume turn with the
same options and the resume note.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.agents.runs import turn_journal as tj
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.core import stream_events as ev
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import ToolResult

MODEL = "m-test"


# --------------------------------------------------------------------------- #
# Helpers: a services instance with a scripted model and no network calls
# --------------------------------------------------------------------------- #

class ScriptedModel:
    """Fake Ollama chat_stream: each call plays the next script; records the messages it received."""

    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.calls: list[list[dict]] = []

    def __call__(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        script = self.scripts.pop(0) if self.scripts else [{"message": {"content": "Done."}, "done": True}]

        async def stream():
            for chunk in script:
                if callable(chunk):
                    await chunk()
                else:
                    yield chunk
        return stream()


def offline(services, scripts):
    """Patches the services that would talk to Ollama or the network."""
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    scripted = ScriptedModel(scripts)

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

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
    services.ollama.chat_stream = scripted
    services.ollama.embed = nothing                     # no request embedding (no Ollama in the tests)
    return scripted


def tool_call_chunk(name, arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}


def journal_rows(services):
    return [dict(r) for r in services.database.query("SELECT * FROM turn_journal")]


async def drain(stream):
    events = []
    async for sse in stream:
        events.append(json.loads(sse[6:]))
    return events


async def read_until(stream, event_type):
    events = []
    while True:
        event = json.loads((await stream.__anext__())[6:])
        events.append(event)
        if event["type"] == event_type:
            return events


def restart(isolated_settings):
    """A new engine on the same database file (the old process is "dead")."""
    from engine.app.container import build_services

    services = build_services(isolated_settings)
    runner = ChatRunner(services)
    recovered = tj.recover_interrupted_work(services, runner.journal)
    return services, runner, recovered


def first_request(**extra):
    return ChatTurnRequest(conversation_id=None, message="Read notes.txt and summarise it", model=MODEL,
                           effort="fast", language="en", **extra)


# --------------------------------------------------------------------------- #
# Phrases and pure helpers
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text", ["continue", "Continua!", "vai avanti", "Go on please", "ok, continua pure",
                                  "Continue from where you stopped.", "mach weiter", "continúa", "继续"])
def test_continue_phrases(text):
    assert tj.is_continue_message(text)


@pytest.mark.parametrize("text", ["", "continue the story with a dragon", "how are you?", "write the tests",
                                  "go on and delete everything in /tmp then reinstall the packages please now"])
def test_not_continue_phrases(text):
    assert not tj.is_continue_message(text)


# --------------------------------------------------------------------------- #
# Normal turns, user stop
# --------------------------------------------------------------------------- #

def test_normal_turn_leaves_no_journal(services):
    offline(services, [[tool_call_chunk("read_file", {"path": "notes.txt"})],
                       [{"message": {"content": "It says hello."}, "done": True}]])
    runner = ChatRunner(services)
    seen = []
    original_begin = runner.journal.begin

    def spy(*args, **kwargs):
        seen.append(args)
        return original_begin(*args, **kwargs)
    runner.journal.begin = spy

    async def scenario():
        events = await drain(runner.stream_turn(first_request()))
        await asyncio.sleep(0)
        return events

    events = asyncio.run(scenario())
    assert [e for e in events if e["type"] == "tool_result"]
    assert events[-1]["type"] == "done"
    assert seen, "the turn was journaled while running"
    assert journal_rows(services) == []                         # normal end: nothing left
    conversation_id = events[0]["conversation"]["id"]
    assert runner.journal.interrupted(conversation_id) is None


def test_user_stop_is_not_an_interruption(services):
    async def never():
        await asyncio.Event().wait()
    offline(services, [[{"message": {"content": "Working on "}}, never]])
    runner = ChatRunner(services)

    async def scenario():
        stream = runner.stream_turn(first_request())
        events = await read_until(stream, "token")
        conversation_id = events[0]["conversation"]["id"]
        assert journal_rows(services)[0]["state"] == "running"
        runner.stop(conversation_id)
        await drain(stream)
        await asyncio.sleep(0)
        return conversation_id

    conversation_id = asyncio.run(scenario())
    assert journal_rows(services) == []
    assert runner.journal.interrupted(conversation_id) is None
    last = services.conversations.list_messages(conversation_id)[-1]
    assert "[answer interrupted]" in last["content"]               # unchanged behaviour of the Stop button


# --------------------------------------------------------------------------- #
# Crash in the middle of a tool call
# --------------------------------------------------------------------------- #

def test_crash_mid_tool_call_and_resume(services, isolated_settings):
    offline(services, [[tool_call_chunk("read_file", {"path": "notes.txt"})]])
    tool = services.tools.get("read_file")
    runner = ChatRunner(services)
    holder = {}

    async def blocked_run(arguments, context):
        holder["started"].set()
        await asyncio.Event().wait()                      # the power goes off while the tool runs
        return ToolResult(output="never")

    async def scenario():
        holder["started"] = asyncio.Event()
        tool.run = blocked_run
        stream = runner.stream_turn(first_request(persona=None, plan_mode=False))
        events = await read_until(stream, "tool_call")
        await holder["started"].wait()
        conversation_id = events[0]["conversation"]["id"]
        row = journal_rows(services)[0]
        assert row["state"] == "running" and json.loads(row["last_tool"])["name"] == "read_file"
        assert json.loads(row["options"])["effort"] == "fast" and json.loads(row["options"])["model"] == MODEL

        # --- "reboot": a new engine on the same database file -------------------------------
        services2, runner2, recovered = restart(isolated_settings)
        try:
            assert [r["conversation_id"] for r in recovered] == [conversation_id]
            info = runner2.journal.interrupted(conversation_id)
            assert info["turn"] and info["reason"] == tj.REASON_CRASH and info["last_tool"]["name"] == "read_file"
            assert info["options"]["effort"] == "fast"
            messages = services2.conversations.list_messages(conversation_id)
            synthetic = [m for m in messages if m["role"] == "tool"]
            assert len(synthetic) == 1 and synthetic[0]["content"] == tj.SYNTHETIC_TOOL_RESULT
            assert synthetic[0]["tool_ok"] is False
            call_id = next(m for m in messages if m["role"] == "assistant")["tool_calls"][0]["id"]
            assert synthetic[0]["tool_call_id"] == call_id
            # Recovering again changes nothing (idempotent)
            assert runner2.journal.recover(services2.conversations) == []
            assert info["conversation_id"] in runner2.journal.interrupted_ids()

            # --- Continue: same options, resume note --------------------------------------------
            scripted = offline(services2, [[{"message": {"content": "Resumed and done."}, "done": True}]])
            seen_requests = []
            real_run_turn = runner2._run_turn

            async def capture(request, conversation, emit):
                seen_requests.append(request)
                await real_run_turn(request, conversation, emit)
            runner2._run_turn = capture
            resume = ChatTurnRequest(conversation_id=conversation_id, message="", resume=True, model="other-model",
                                     effort="deep", language="en")
            events2 = await drain(runner2.stream_turn(resume))
            await asyncio.sleep(0)
            assert events2[-1]["type"] == "done" and not [e for e in events2 if e["type"] == "error"]
            request = seen_requests[0]
            assert request.model == MODEL and request.effort == "fast" and request.resume
            assert "Read notes.txt and summarise it" in request.resume_note
            sent = scripted.calls[0]
            note = next(m for m in sent if m["role"] == "user" and m["content"].startswith("[Resuming an interrupted task]"))
            assert "verify the current state first" in note["content"] and "read_file" in note["content"]
            assert any(m.get("role") == "tool" and tj.SYNTHETIC_TOOL_RESULT in m.get("content", "") for m in sent)
            final = services2.conversations.list_messages(conversation_id)
            assert final[-1]["content"] == "Resumed and done." and final[-2]["role"] == "user"
            assert final[-2]["content"] == "Continue"
            assert runner2.journal.interrupted(conversation_id) is None and journal_rows(services2) == []
        finally:
            services2.database.close()
            for task in list(runner._active.values()):
                task.cancel()
            await asyncio.sleep(0.05)

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# Crash in the middle of the streamed answer
# --------------------------------------------------------------------------- #

def test_crash_mid_stream_keeps_partial_text(services, isolated_settings):
    clock = [0.0]

    async def tick():
        clock[0] += 3.0                                   # more than FLUSH_INTERVAL_S since the last write
        await asyncio.sleep(0)

    async def never():
        await asyncio.Event().wait()

    offline(services, [[{"message": {"content": "The file says "}}, tick, {"message": {"content": "hello, and "}},
                        never]])
    runner = ChatRunner(services)
    runner.journal._clock = lambda: clock[0]

    async def scenario():
        stream = runner.stream_turn(first_request())
        events = await read_until(stream, "token")
        await read_until(stream, "token")
        conversation_id = events[0]["conversation"]["id"]
        row = journal_rows(services)[0]
        assert row["partial_text"] == "The file says hello, and " and row["step"] == 1

        services2, runner2, _ = restart(isolated_settings)
        try:
            messages = services2.conversations.list_messages(conversation_id)
            partial = messages[-1]
            assert partial["role"] == "assistant" and partial["content"].startswith("The file says hello, and ")
            assert partial["content"].endswith(tj.INTERRUPTED_MARK) and partial["model"] == MODEL
            info = runner2.journal.interrupted(conversation_id)
            assert info["turn"] and info["request"] == "Read notes.txt and summarise it"
            # A message like "continua" right after the interruption resumes with the same options
            resumed = runner2.journal.prepare_resume(
                ChatTurnRequest(conversation_id=conversation_id, message="continua", model="x", effort="deep"))
            assert resumed.resume and resumed.model == MODEL and resumed.effort == "fast" and resumed.message == "continua"
            # Any other message is an ordinary turn
            other = ChatTurnRequest(conversation_id=conversation_id, message="what time is it?", model="x")
            assert runner2.journal.prepare_resume(other) is other
            # Dismiss: the card goes away
            assert runner2.journal.dismiss(conversation_id) and runner2.journal.interrupted(conversation_id) is None
        finally:
            services2.database.close()
            for task in list(runner._active.values()):
                task.cancel()
            await asyncio.sleep(0.05)

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# Clean shutdown, jobs, API, notification
# --------------------------------------------------------------------------- #

def test_clean_shutdown_marks_turn_interrupted(services, isolated_settings):
    async def never():
        await asyncio.Event().wait()
    offline(services, [[{"message": {"content": "Half an answer"}}, never]])
    runner = ChatRunner(services)

    async def scenario():
        stream = runner.stream_turn(first_request())
        events = await read_until(stream, "token")
        await runner.shutdown()                            # SIGTERM: the lifespan stops the turns
        await asyncio.sleep(0)
        return events[0]["conversation"]["id"]

    conversation_id = asyncio.run(scenario())
    row = journal_rows(services)[0]
    assert row["state"] == tj.STATE_INTERRUPTED and row["reason"] == tj.REASON_SHUTDOWN
    services2, runner2, recovered = restart(isolated_settings)
    try:
        assert recovered and recovered[0]["reason"] == tj.REASON_SHUTDOWN
        texts = [m["content"] for m in services2.conversations.list_messages(conversation_id) if m["role"] == "assistant"]
        assert len(texts) == 1 and "Half an answer" in texts[0]      # saved once (no duplicate partial message)
        assert runner2.journal.interrupted(conversation_id)["reason"] == tj.REASON_SHUTDOWN
    finally:
        services2.database.close()


def test_jobs_are_reported_interrupted(services, isolated_settings):
    runner = ChatRunner(services)
    conversation = services.conversations.create_conversation()
    runner.journal.record_job("job-1", conversation["id"], None, "extend")
    runner.journal.record_job("job-2", conversation["id"], None, "audio")
    runner.journal.finish_job("job-2")                       # finished normally: forgotten
    services2, runner2, recovered = restart(isolated_settings)
    try:
        info = runner2.journal.interrupted(conversation["id"])
        assert info["jobs"] == ["extend"] and info["turn"] is False
        # A job is not a turn: "continue" is an ordinary message
        request = ChatTurnRequest(conversation_id=conversation["id"], message="continue")
        assert runner2.journal.prepare_resume(request) is request
    finally:
        services2.database.close()


def test_notification_only_when_enabled(services):
    runner = ChatRunner(services)
    conversation = services.conversations.create_conversation()
    sent = []
    services.scheduler = SimpleNamespace(tasks=SimpleNamespace(notify=lambda *args: sent.append(args)))
    for enabled in (False, True):
        runner.journal.begin(conversation["id"], None, {"model": MODEL})
        runner.journal._live.clear()                         # the process "dies"
        services.settings.interface.notify_interrupted_turns = enabled
        tj.recover_interrupted_work(services, runner.journal)
        assert len(sent) == int(enabled)
    assert sent[0][3] == conversation["id"]
    assert services.settings.interface.__class__().notify_interrupted_turns is False      # default: off


def test_api_interrupted_and_dismiss(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as api:
        services, runner = api.app.state.services, api.app.state.chat_runner
        chat = api.post("/api/conversations", json={}).json()
        services.conversations.add_message(chat["id"], "user", "do it")
        assert api.get(f"/api/chat/{chat['id']}/interrupted").json() == {"interrupted": None}
        runner.journal.begin(chat["id"], None, {"model": MODEL, "effort": "fast"})
        runner.journal._live.clear()
        runner.journal.recover(services.conversations)
        info = api.get(f"/api/chat/{chat['id']}/interrupted").json()["interrupted"]
        assert info["turn"] and info["request"] == "do it" and info["options"]["effort"] == "fast"
        listed = api.get("/api/chat-interrupted").json()["conversations"]
        assert [c["conversation_id"] for c in listed] == [chat["id"]] and listed[0]["title"]
        chats = api.get("/api/conversations").json()
        assert next(c for c in chats if c["id"] == chat["id"])["interrupted"] is True
        # Another user sees nothing and cannot dismiss it
        token = api.post("/api/auth/register", json={"username": "other", "password": "secret1234-test-passphrase"}).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert api.get("/api/chat-interrupted", headers=headers).json()["conversations"] == []
        assert api.post(f"/api/chat/{chat['id']}/interrupted/dismiss", headers=headers).status_code == 404
        assert api.post(f"/api/chat/{chat['id']}/interrupted/dismiss").json() == {"dismissed": True}
        assert api.get(f"/api/chat/{chat['id']}/interrupted").json() == {"interrupted": None}
        # The chat body accepts the resume flag (empty message allowed with it)
        fields = set(api.get("/openapi.json").json()["components"]["schemas"]["ChatBody"]["properties"])
        assert "resume" in fields
        assert api.post("/api/chat", json={"conversation_id": chat["id"], "message": ""}).status_code == 400


def test_database_durability_unchanged(services):
    # WAL + synchronous=NORMAL (decided trade-off): a power cut can lose the last commits but never corrupts
    # the database; OFF (no sync at all) and a rollback journal stay excluded
    synchronous = services.database.query("PRAGMA synchronous")[0][0]
    assert synchronous >= 1                                  # NORMAL (or FULL/EXTRA): never OFF
    assert str(services.database.query("PRAGMA journal_mode")[0][0]).lower() == "wal"


# --------------------------------------------------------------------------- #
# CLI: carlegid chat -c shows the notice, /continue resumes, /dismiss forgets
# --------------------------------------------------------------------------- #

def test_cli_interrupted_notice_continue_and_dismiss(monkeypatch, tmp_path):
    import io
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "integrations" / "cli"))
    from carlegid_cli import app, client as client_module, turn

    monkeypatch.setattr(client_module, "CLI_CONFIG", tmp_path / "cli.json")
    client_module.save_cli_config({"last_conversation": "c-1"})
    info = {"turn": True, "reason": "crash", "interrupted_at": "2026-10-05T08:30:00+00:00",
            "last_tool": {"name": "run_shell", "done": False}, "jobs": []}

    class FakeClient:
        base_url = "http://fake"

        def __init__(self):
            self.posts = []

        def get(self, path):
            if path == "/api/chat/c-1/interrupted":
                return {"interrupted": info}
            if path == "/api/health":
                return {}
            raise client_module.EngineError(404, "Not Found")

        def get_conversation(self, conversation_id):
            return {"id": conversation_id, "title": "Long task", "messages": [{"role": "user", "content": "build it"}]}

        def chat_body_fields(self):
            return {"conversation_id", "message", "resume"}

        def post(self, path, body=None):
            self.posts.append(path)
            return {"dismissed": True}

    bodies = []

    def fake_run_turn(client, body, options, out, err):
        bodies.append(body)
        return turn.TurnResult(conversation_id=body["conversation_id"])

    monkeypatch.setattr(app, "run_turn", fake_run_turn)
    args = app.build_parser().parse_args(["chat", "-c"])
    out, err = io.StringIO(), io.StringIO()
    fake = FakeClient()
    session = app.Session(fake, args, out, err, None)
    lines = iter(["/continue", "continua", "/dismiss", "/help"])

    def input_fn(_prompt):
        try:
            return next(lines)
        except StopIteration:
            raise EOFError from None

    assert app.cmd_chat(session, args, input_fn) == 0
    log = err.getvalue()
    assert "CarlEgid was interrupted at" in log and "run_shell (possibly incomplete)" in log and "/continue" in log
    assert bodies[0]["resume"] is True and bodies[0]["conversation_id"] == "c-1" and bodies[0]["message"] == "Continue"
    assert "resume" not in bodies[1] and bodies[1]["message"] == "continua"      # the engine recognises it too
    assert fake.posts == ["/api/chat/c-1/interrupted/dismiss"] and "dismissed" in log
    assert "/continue" in log.split("Commands:")[1]
