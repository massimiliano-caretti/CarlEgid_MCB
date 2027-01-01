"""
The session features of `carlegid acp` beyond a new chat (PC-2.2, docs/research/2026-12-09-workflow-parity.md):
reopening a chat in the editor and the "/" commands. Every one goes through the engine's own routes (the owner's
chats only, the engine's busy checks), like the web interface and VS Code.

  session/load              {sessionId, cwd, mcpServers} -> {modes}: the CarlEgid chat with that id (the sessionId IS
                            the chat id, as for session/new) is replayed into the editor as session/update
                            notifications, user_message_chunk / agent_message_chunk one per stored message in order,
                            BEFORE the answer, as the protocol requires. A chat without a code folder gets cwd as its
                            folder; a chat that has one keeps it; with --remote (or _meta.carlegid.remote) the chat
                            is bound to that remote folder instead, and a chat bound to one keeps it. An unknown
                            chat, or another user's, is the engine's 404: an error, nothing replayed.
  available_commands_update after the answer to session/new and session/load: the file commands, skills and workflows of
                            the chat's folder and of the owner (GET /api/conversations/{id}/commands) and /compact. The
                            editor sends "/<name> [arguments]" as the prompt's text and the engine resolves it (its
                            allowed-tools only narrow the turn, every permission is asked as always). None when the
                            engine has agent.file_commands / agent.portable_skills off: /compact alone.
  /compact                  answered here, not by the model: POST /api/conversations/{id}/compact, and the engine's
                            notice is the agent's message of the turn.
  /agents-board [id]        answered here too (PC-7.1): the projects run by several agents (GET /api/projects/agents),
                            or one of them as the CLI shows it (`carlegid project show`), with the same project and
                            task ids as the web board and VS Code. `/board [id]` is the same, unless the chat has a
                            file command or skill named "board": then that command wins (it is the chat's own) and
                            the projects stay at /agents-board. The menu offers /board for whichever answers it.
  /desktop <command> [k=v]  answered here (DESK-14): the chat's desktop session through the engine's interface for
                            desktop CLIENTS (desktop_uplink.py), with the client token the owner created for this
                            editor (CARLEGID_DESKTOP_TOKEN), never the editor's own sign-in: only the scopes granted,
                            never an approval or a resume. Offered in the menu only when such a token is set.
  pre-warm                  after the answer to session/new and session/load (PC-2.4): POST /api/editor/prewarm, the
                            engine may load the chat's model in advance. It decides (residency.prewarm_on_open, off by
                            default; only while idle, never evicting or unloading a model) and answers at once.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from carlegid_cli import remote_folder
from carlegid_cli.client import EngineError

COMPACT = {"name": "compact", "description": "Summarise the conversation now (the messages stay in the history)"}
BOARD = {"name": "agents-board", "description": "Projects run by several agents: the list, or one by its id",
         "input": {"hint": "[project id]"}}
DESKTOP = {"name": "desktop", "description": "The owner's desktop through CarlEgid, with this editor's desktop scopes "
           "(observe, status... act only if granted)", "input": {"hint": "<command> [key=value ...]"}}
BOARD_ALIAS = "board"                   # /board = /agents-board while the chat has no command of its own named board
MAX_COMMANDS = 100                      # entries announced at most (the editor's "/" menu)
REPLAYED_ROLES = {"user": "user_message_chunk", "assistant": "agent_message_chunk"}


@dataclass
class AfterReply:
    """A method's result, plus what to send once its response is out (a notification the client must not get first)."""
    result: Any
    then: Callable[[], None]


# --------------------------------------------------------------------------- #
# session/load
# --------------------------------------------------------------------------- #

def load_session(server: Any, params: dict) -> AfterReply:
    from carlegid_cli.acp import INVALID_PARAMS, MODES, RpcError, Session

    session_id, cwd = str(params.get("sessionId") or ""), str(params.get("cwd") or "")
    if not session_id:
        raise RpcError(INVALID_PARAMS, "sessionId is required")
    if not cwd or not Path(cwd).is_absolute():
        raise RpcError(INVALID_PARAMS, "cwd must be an absolute path")
    if params.get("mcpServers"):
        server.log("the client's MCP servers are not attached: CarlEgid uses its own connectors")
    conversation = server.client.get_conversation(session_id)       # 404: not this user's chat
    folder, remote = Path(cwd), remote_folder.acp_target(server, params)
    bound = (conversation.get("remote_workspace") or {}).get("url", "") if isinstance(
        conversation.get("remote_workspace"), dict) else ""
    if remote:                                   # --remote / _meta: bound (or moved) there
        bound = remote_folder.acp_bind(server, session_id, remote)
    elif folder.is_dir() and not conversation.get("code_folder") and not bound:
        server.client.set_code_folder(session_id, str(folder.resolve()))
    session = server.sessions.get(session_id) or Session(session_id, cwd)
    session.cwd, session.remote = cwd, bound
    server.sessions[session_id] = session
    for message in conversation.get("messages") or []:
        kind, text = REPLAYED_ROLES.get(str(message.get("role"))), str(message.get("content") or "")
        if kind and text:
            server.update(session, {"sessionUpdate": kind, "content": {"type": "text", "text": text}})
    result = {"modes": {"currentModeId": session.mode, "availableModes": [dict(mode) for mode in MODES]}}
    return AfterReply(result, lambda: opened(server, session_id))


def opened(server: Any, session_id: str) -> None:
    """What follows the answer to session/new and session/load: the "/" commands, then the pre-warm."""
    announce_commands(server, session_id)
    prewarm(server, session_id)


def prewarm(server: Any, session_id: str) -> None:
    """The engine may load the chat's model in advance; a help: an engine without the route (404) or down is ignored.
    Runs on the request's worker thread, after its response is out: the editor never waits for it."""
    try:
        server.client.post("/api/editor/prewarm", {"conversation_id": session_id})
    except Exception:                                # noqa: BLE001 - EngineError, an answer that is not JSON, ...
        pass


# --------------------------------------------------------------------------- #
# The "/" commands
# --------------------------------------------------------------------------- #

def available_commands(server: Any, session_id: str) -> list[dict]:
    """The commands of the editor's "/" menu: the chat's file commands, skills and workflows, then /compact."""
    try:
        entries = server.client.get(f"/api/conversations/{session_id}/commands").get("commands") or []
    except EngineError as exc:                       # an older engine, a network user: /compact alone
        server.log(f"no file commands: {exc.detail}")
        entries = []
    commands: list[dict] = []
    for entry in entries[:MAX_COMMANDS]:
        name = str(entry.get("name") or "")
        if not name or name in (COMPACT["name"], BOARD["name"]):
            continue
        command: dict[str, Any] = {"name": name,
                                   "description": str(entry.get("description") or entry.get("kind") or name)}
        if entry.get("argument_hint"):
            command["input"] = {"hint": str(entry["argument_hint"])}
        commands.append(command)
    alias = [] if any(item["name"].lower() == BOARD_ALIAS for item in commands) else [
        {**BOARD, "name": BOARD_ALIAS, "description": BOARD["description"] + " (also /agents-board)"}]
    from carlegid_cli.desktop_uplink import desktop_token

    desktop = [dict(DESKTOP)] if desktop_token() and not any(item["name"] == DESKTOP["name"] for item in commands) else []
    return commands + [dict(BOARD), *alias, *desktop, dict(COMPACT)]


def has_command(server: Any, session_id: str, name: str) -> bool:
    """The chat has a file command or skill of that name (an engine that cannot say: no)."""
    try:
        entries = server.client.get(f"/api/conversations/{session_id}/commands").get("commands") or []
    except Exception:                                # noqa: BLE001 - EngineError, an older engine, an answer not JSON
        return False
    return any(str(entry.get("name") or "").lower() == name for entry in entries)


def announce_commands(server: Any, session_id: str) -> None:
    session = server.sessions.get(session_id)
    if session is not None:
        server.update(session, {"sessionUpdate": "available_commands_update",
                                "availableCommands": available_commands(server, session_id)})


def builtin(server: Any, session: Any, message: str) -> bool:
    """A command answered here instead of by a turn ("/compact", "/board"); False = the message goes to the engine
    as it is."""
    words = message.strip().split(maxsplit=1)
    first = words[0].lower() if words else ""
    if first == "/" + BOARD["name"] or (first == "/" + BOARD_ALIAS
                                        and not has_command(server, getattr(session, "session_id", ""), BOARD_ALIAS)):
        from carlegid_cli import project

        text = project.board_text(server.client, words[1].strip() if len(words) > 1 else "")
        server.update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})
        return True
    if first == "/" + DESKTOP["name"] and not has_command(server, getattr(session, "session_id", ""), DESKTOP["name"]):
        from carlegid_cli.desktop_uplink import acp_command

        text = acp_command(server.client.base_url, words[1] if len(words) > 1 else "")
        server.update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})
        return True
    if message.strip().lower() != "/" + COMPACT["name"]:
        return False
    try:
        result = server.client.post(f"/api/conversations/{session.session_id}/compact", {})
        text = str(result.get("message") or ("Summarised." if result.get("compacted") else "Not summarised."))
    except EngineError as exc:                       # e.g. 409 while another turn of the chat runs
        text = f"Not summarised: {exc.detail}"
    server.update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})
    return True
