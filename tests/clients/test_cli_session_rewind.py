"""
PC-2.2, rewind, compaction and background tasks in the terminal chat (`/rewind`, `/compact`, `/tasks` in
carlegid_cli/session_commands.py) and `/compact` in ACP (carlegid_cli/acp_sessions.py), over the engine's routes.
"""

from __future__ import annotations

from tests.support.cli_session_fakes import FakeClient, acp_server, cli_session, rpc  # first: the CLI's path
from carlegid_cli.app import Repl
from carlegid_cli.client import EngineError

POINTS = [{"id": 1, "label": "add a test", "created_at": "2026-12-09T10:00:00", "files": ["src/calc.py"]},
          {"id": 2, "label": "fix the bug", "created_at": "2026-12-09T10:05:00",
           "files": ["src/calc.py", "tests/test_calc.py"]}]
TASKS = [{"id": "t1", "kind": "shell", "label": "npm run dev", "status": "running", "exit_code": None,
          "output_path": "/data/out/t1.log"},
         {"id": "t2", "kind": "shell", "label": "pytest -x", "status": "failed", "exit_code": 1, "output_path": ""}]


def _repl(client: FakeClient, answers: list[str] | None = None, *argv: str):
    session, _ = cli_session(client, "chat", *(argv or ("--chat", "c1")))
    replies = iter(answers or [])
    return Repl(session, input_fn=lambda prompt: next(replies)), session


def test_rewind_lists_the_points_newest_first():
    repl, session = _repl(FakeClient(checkpoints=POINTS))
    repl.command("/rewind")
    text = session.err.getvalue()
    assert text.index("fix the bug") < text.index("add a test")
    assert "2 files: calc.py, test_calc.py" in text and "2026-12-09 10:05" in text


def test_rewind_restores_only_after_yes():
    client = FakeClient(checkpoints=POINTS)
    repl, session = _repl(client, ["n", "yes"])
    repl.command("/rewind 1")
    assert client.posted("/restore") == [] and "nothing changed" in session.err.getvalue()
    repl.command("/rewind 1")
    assert [path for method, path, _ in client.calls if path.endswith("/restore")] == \
        ["/api/conversations/c1/checkpoints/1/restore"]
    assert "restored 2 files" in session.err.getvalue()


def test_rewind_of_an_unknown_point_and_of_a_chat_without_points():
    client = FakeClient(checkpoints=POINTS)
    repl, session = _repl(client)
    repl.command("/rewind 9")
    assert "no restore point 9" in session.err.getvalue() and client.posted("/restore") == []
    repl, session = _repl(FakeClient())
    repl.command("/rewind")
    assert "no restore points in this chat" in session.err.getvalue()
    repl, session = _repl(FakeClient(), None, "--new")
    repl.command("/rewind")
    assert "nothing to rewind" in session.err.getvalue()


def test_compact_shows_the_engine_s_notice():
    client = FakeClient()
    repl, session = _repl(client)
    repl.command("/compact")
    assert client.posted("/api/conversations/c1/compact") == [{}]
    assert "Summarised 4 messages." in session.err.getvalue()


def test_tasks_lists_state_in_words_and_stops_one():
    client = FakeClient(tasks=TASKS)
    repl, session = _repl(client)
    repl.command("/tasks")
    text = session.err.getvalue()
    assert "running  t1  npm run dev" in text and "failed   t2  pytest -x (exit code 1)" in text
    assert "output: /data/out/t1.log" in text
    repl.command("/tasks stop t1")
    assert client.posted("/api/chat/c1/background-tasks/t1/stop") == [{}]
    repl.command("/tasks stop")
    assert "usage: /tasks stop <id>" in session.err.getvalue()


def test_an_engine_refusal_is_printed_not_raised():
    class Busy(FakeClient):
        def post(self, path, body=None):
            raise EngineError(409, "Wait for the answer to finish")

    repl, session = _repl(Busy())
    repl.command("/compact")
    assert "error: Wait for the answer to finish" in session.err.getvalue()


def test_acp_announces_compact_last_even_without_the_list(tmp_path):
    for commands_error in (False, True):
        client = FakeClient(conversation_id="new-1", commands_error=commands_error,
                            commands=[{"name": "test", "kind": "command", "source": "project"}])
        server, lines = acp_server(client)
        rpc(server, 1, "session/new", {"cwd": str(tmp_path), "mcpServers": []})
        (commands,) = [m["params"]["update"]["availableCommands"] for m in lines() if m.get("method") ==
                       "session/update" and m["params"]["update"]["sessionUpdate"] == "available_commands_update"]
        assert commands[-1] == {"name": "compact",
                                "description": "Summarise the conversation now (the messages stay in the history)"}
        assert [c["name"] for c in commands] == (["agents-board", "board", "compact"] if commands_error
                                                 else ["test", "agents-board", "board", "compact"])


def test_acp_compact_is_answered_without_a_turn(tmp_path):
    client = FakeClient(conversation_id="new-1")
    server, lines = acp_server(client)
    rpc(server, 1, "session/new", {"cwd": str(tmp_path), "mcpServers": []})
    rpc(server, 2, "session/prompt", {"sessionId": "new-1", "prompt": [{"type": "text", "text": "/compact"}]})
    assert client.posted("/api/conversations/new-1/compact") == [{}] and client.posted("/api/chat") == []
    chunks = [m["params"]["update"]["content"]["text"] for m in lines() if m.get("method") == "session/update"
              and m["params"]["update"]["sessionUpdate"] == "agent_message_chunk"]
    assert chunks == ["Summarised 4 messages."]
    assert next(m for m in lines() if m.get("id") == 2)["result"] == {"stopReason": "end_turn"}
    assert not server.sessions["new-1"].running


def test_acp_compact_refused_by_the_engine_is_a_message():
    class Busy(FakeClient):
        def post(self, path, body=None):
            raise EngineError(409, "Wait for the answer to finish")

    server, lines = acp_server(Busy(conversation_id="new-1"))
    rpc(server, 1, "session/new", {"cwd": "/", "mcpServers": []})
    rpc(server, 2, "session/prompt", {"sessionId": "new-1", "prompt": [{"type": "text", "text": "/compact"}]})
    updates = [m["params"]["update"] for m in lines() if m.get("method") == "session/update"]
    texts = [update.get("content", {}).get("text") for update in updates]
    assert "Not summarised: Wait for the answer to finish" in texts
