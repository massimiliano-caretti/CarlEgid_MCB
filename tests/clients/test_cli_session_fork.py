"""
PC-2.2, resume and fork in every client: `--fork-session` and `/fork` in the terminal (carlegid_cli/session_commands.py)
and `session/load` in ACP (carlegid_cli/acp_sessions.py), both over the engine's own routes (a fake client here).
"""

from __future__ import annotations

from tests.support.cli_session_fakes import FakeClient, acp_server, cli_session, rpc  # first: the CLI's path
from carlegid_cli.app import Repl
from carlegid_cli.client import load_cli_config
from carlegid_cli.session_commands import prepare


# --------------------------------------------------------------------------- #
# Terminal
# --------------------------------------------------------------------------- #

def test_fork_session_forks_the_resumed_chat_at_its_last_message_before_the_turn():
    client = FakeClient()
    session, args = cli_session(client, "ask", "--resume", "c1", "--fork-session", "go on")
    assert prepare(session, args)
    assert client.posted("/api/conversations/c1/fork") == [{"message_id": "m2"}]     # the tool row is not a turn end
    assert session.conversation_id == "fork-1"                                      # the turn goes into the fork
    assert load_cli_config()["last_conversation"] == "fork-1"                       # --continue goes on there
    assert "chat c1 stays as it is" in session.err.getvalue()


def test_fork_session_without_a_chat_is_an_error_and_nothing_is_called():
    client = FakeClient()
    session, args = cli_session(client, "run", "--fork-session", "task")
    assert not prepare(session, args)
    assert client.calls == [] and "--fork-session needs the chat to fork" in session.err.getvalue()


def test_a_chat_with_no_messages_is_not_forked():
    client = FakeClient(messages=[])
    session, args = cli_session(client, "chat", "--chat", "c1", "--fork-session")
    assert not prepare(session, args)
    assert client.posted("/fork") == [] and session.conversation_id == "c1"


def test_without_the_flag_nothing_changes():
    client = FakeClient()
    session, args = cli_session(client, "ask", "--resume", "c1", "hello")
    assert prepare(session, args) and client.calls == [] and session.conversation_id == "c1"


def test_the_fork_command_of_the_chat_takes_a_title():
    client = FakeClient()
    session, _ = cli_session(client, "chat", "--chat", "c1")
    repl = Repl(session, input_fn=lambda prompt: "")
    repl.command("/fork try the other approach")
    assert client.posted("/fork") == [{"message_id": "m2", "title": "try the other approach"}]
    assert session.conversation_id == "fork-1"
    repl.command("/help")
    assert "/fork [title]" in session.err.getvalue()


def test_fork_with_no_chat_yet_says_so():
    client = FakeClient()
    session, _ = cli_session(client, "chat")
    Repl(session, input_fn=lambda prompt: "").command("/fork")
    assert client.calls == [] and "nothing to fork" in session.err.getvalue()


# --------------------------------------------------------------------------- #
# ACP: session/load
# --------------------------------------------------------------------------- #

def test_acp_announces_load_session():
    server, lines = acp_server(FakeClient())
    rpc(server, 1, "initialize", {"protocolVersion": 1})
    assert lines()[0]["result"]["agentCapabilities"]["loadSession"] is True


def test_acp_session_load_replays_the_history_before_its_answer(tmp_path):
    client = FakeClient()
    server, lines = acp_server(client)
    rpc(server, 1, "session/load", {"sessionId": "c1", "cwd": str(tmp_path), "mcpServers": []})
    messages = lines()
    answer = next(i for i, m in enumerate(messages) if m.get("id") == 1)
    replayed = [m["params"]["update"] for m in messages[:answer] if m.get("method") == "session/update"]
    assert [(u["sessionUpdate"], u["content"]["text"]) for u in replayed] == [
        ("user_message_chunk", "add a test"), ("agent_message_chunk", "Added tests/test_calc.py.")]
    assert messages[answer]["result"]["modes"]["currentModeId"] == "agent"
    assert "c1" in server.sessions                                     # the next prompt goes into that chat
    # a chat without a code folder gets the editor's folder
    assert ("PATCH", "/api/conversations/c1", {"code_folder": str(tmp_path.resolve())}) in client.calls


def test_acp_session_load_keeps_the_chat_s_own_folder(tmp_path):
    client = FakeClient(code_folder="/somewhere/else")
    server, _ = acp_server(client)
    rpc(server, 1, "session/load", {"sessionId": "c1", "cwd": str(tmp_path), "mcpServers": []})
    assert not [call for call in client.calls if call[0] == "PATCH"]


def test_acp_session_load_of_an_unknown_chat_is_an_error_with_nothing_replayed(tmp_path):
    server, lines = acp_server(FakeClient())
    rpc(server, 1, "session/load", {"sessionId": "someone-else", "cwd": str(tmp_path), "mcpServers": []})
    messages = lines()
    assert len(messages) == 1 and messages[0]["error"]["message"] == "Conversation not found"
    assert "someone-else" not in server.sessions


def test_acp_session_load_checks_its_parameters():
    server, lines = acp_server(FakeClient())
    rpc(server, 1, "session/load", {"sessionId": "c1", "cwd": "relative/path"})
    rpc(server, 2, "session/load", {"cwd": "/abs"})
    assert [m["error"]["code"] for m in lines()] == [-32602, -32602]
