"""
PC-2.2, the file commands and skills in the terminal chat and in the ACP editors: `/commands` and `/<name> [arguments]`
in `carlegid chat` (carlegid_cli/session_commands.py), `available_commands_update` in ACP
(carlegid_cli/acp_sessions.py).
The engine resolves the command (engine/agents/custom/slash_invocation.py); the clients only list and send it.
"""

from __future__ import annotations

from tests.support.cli_session_fakes import FakeClient, acp_server, cli_session, rpc  # first: the CLI's path
from carlegid_cli.app import Repl

COMMANDS = [{"name": "test", "kind": "command", "source": "project", "description": "Run the tests",
             "argument_hint": "[pattern]", "path": ".claude/commands/test.md"},
            {"name": "frontend:lint", "kind": "skill", "source": "user", "description": "", "argument_hint": "",
             "path": "~/.claude/skills/lint/SKILL.md"}]


def _repl(client: FakeClient, *argv: str):
    session, _ = cli_session(client, "chat", *argv)
    sent: list[str] = []
    session.send = lambda message, resume=False: sent.append(message) or 0
    return Repl(session, input_fn=lambda prompt: ""), session, sent


# --------------------------------------------------------------------------- #
# Terminal
# --------------------------------------------------------------------------- #

def test_a_file_command_of_the_chat_is_sent_as_it_is_and_the_engine_resolves_it():
    repl, session, sent = _repl(FakeClient(commands=COMMANDS), "--chat", "c1")
    repl.command("/test calc --fast")
    repl.command("/frontend:lint")
    assert sent == ["/test calc --fast", "/frontend:lint"]
    assert "unknown command" not in session.err.getvalue()


def test_an_unknown_name_is_still_unknown_and_nothing_is_sent():
    repl, session, sent = _repl(FakeClient(commands=COMMANDS), "--chat", "c1")
    repl.command("/tset")
    assert sent == [] and "unknown command /tset (see /help, /commands)" in session.err.getvalue()


def test_a_command_of_the_terminal_keeps_its_name():
    client = FakeClient(commands=[{"name": "model", "kind": "command", "source": "project"}])
    repl, session, sent = _repl(client, "--chat", "c1")
    repl.command("/model qwen3:8b")
    assert sent == [] and session.model == "qwen3:8b"
    assert not [call for call in client.calls if call[1].endswith("/commands")]


def test_the_list_names_kind_source_and_hint():
    repl, session, _ = _repl(FakeClient(commands=COMMANDS), "--chat", "c1")
    repl.command("/commands")
    text = session.err.getvalue()
    assert "/test [pattern]  [command, project]  Run the tests" in text and "/frontend:lint  [skill, user]" in text


def test_an_empty_list_says_where_the_files_go_and_the_chat_is_the_next_message_s():
    client = FakeClient()
    repl, session, _ = _repl(client)
    repl.command("/commands")
    assert "no file commands or skills here" in session.err.getvalue()
    assert session.conversation_id == "new-1" and client.created == 1      # the chat the next message goes to


# --------------------------------------------------------------------------- #
# ACP: available_commands_update
# --------------------------------------------------------------------------- #

def _commands_update(messages: list) -> list:
    return [m["params"]["update"]["availableCommands"] for m in messages if m.get("method") == "session/update"
            and m["params"]["update"]["sessionUpdate"] == "available_commands_update"]


def test_acp_announces_the_commands_after_the_answer_to_session_new(tmp_path):
    server, lines = acp_server(FakeClient(conversation_id="new-1", commands=COMMANDS))
    rpc(server, 1, "session/new", {"cwd": str(tmp_path), "mcpServers": []})
    messages = lines()
    answer = next(i for i, m in enumerate(messages) if m.get("id") == 1)
    assert not _commands_update(messages[:answer])                       # never before the session exists
    (commands,) = _commands_update(messages[answer:])
    assert commands[0] == {"name": "test", "description": "Run the tests", "input": {"hint": "[pattern]"}}
    assert commands[1] == {"name": "frontend:lint", "description": "skill"}


def test_acp_announces_them_after_session_load_too(tmp_path):
    server, lines = acp_server(FakeClient(commands=COMMANDS))
    rpc(server, 1, "session/load", {"sessionId": "c1", "cwd": str(tmp_path), "mcpServers": []})
    assert [c["name"] for c in _commands_update(lines())[0]][:2] == ["test", "frontend:lint"]


def test_acp_without_the_list_announces_no_file_command(tmp_path):
    server, lines = acp_server(FakeClient(conversation_id="new-1", commands_error=True))
    rpc(server, 1, "session/new", {"cwd": str(tmp_path), "mcpServers": []})
    (commands,) = _commands_update(lines())
    assert not [command for command in commands if command["name"] not in ("compact", "board", "agents-board")]   # none
    assert next(m for m in lines() if m.get("id") == 1)["result"]["sessionId"] == "new-1"


def test_acp_sends_a_file_command_to_the_engine_as_the_prompt_s_text(tmp_path):
    client = FakeClient(conversation_id="new-1", commands=COMMANDS)
    server, lines = acp_server(client)
    rpc(server, 1, "session/new", {"cwd": str(tmp_path), "mcpServers": []})
    rpc(server, 2, "session/prompt", {"sessionId": "new-1", "prompt": [{"type": "text", "text": "/test calc"}]})
    assert client.posted("/api/chat")[0]["message"] == "/test calc"
    assert next(m for m in lines() if m.get("id") == 2)["result"] == {"stopReason": "end_turn"}
