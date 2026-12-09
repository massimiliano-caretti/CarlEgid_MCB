"""
The session features of `carlegid acp` beyond a new chat (PC-2.2, docs/research/2026-12-09-workflow-parity.md):
reopening a chat in the editor. Every one goes through the engine's own routes (the owner's
chats only, the engine's busy checks), like the web interface and VS Code.

  session/load              {sessionId, cwd, mcpServers} -> {modes}: the CarlEgid chat with that id (the sessionId IS
                            the chat id, as for session/new) is replayed into the editor as session/update
                            notifications, user_message_chunk / agent_message_chunk one per stored message in order,
                            BEFORE the answer, as the protocol requires. A chat without a code folder gets cwd as its
                            folder; a chat that has one keeps it. An unknown chat, or another user's, is the engine's
                            404: an error, nothing replayed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

REPLAYED_ROLES = {"user": "user_message_chunk", "assistant": "agent_message_chunk"}


# --------------------------------------------------------------------------- #
# session/load
# --------------------------------------------------------------------------- #

def load_session(server: Any, params: dict) -> dict:
    from carlegid_cli.acp import INVALID_PARAMS, MODES, RpcError, Session

    session_id, cwd = str(params.get("sessionId") or ""), str(params.get("cwd") or "")
    if not session_id:
        raise RpcError(INVALID_PARAMS, "sessionId is required")
    if not cwd or not Path(cwd).is_absolute():
        raise RpcError(INVALID_PARAMS, "cwd must be an absolute path")
    if params.get("mcpServers"):
        server.log("the client's MCP servers are not attached: CarlEgid uses its own connectors")
    conversation = server.client.get_conversation(session_id)       # 404: not this user's chat
    folder = Path(cwd)
    if folder.is_dir() and not conversation.get("code_folder"):
        server.client.set_code_folder(session_id, str(folder.resolve()))
    session = server.sessions.get(session_id) or Session(session_id, cwd)
    session.cwd = cwd
    server.sessions[session_id] = session
    for message in conversation.get("messages") or []:
        kind, text = REPLAYED_ROLES.get(str(message.get("role"))), str(message.get("content") or "")
        if kind and text:
            server.update(session, {"sessionUpdate": kind, "content": {"type": "text", "text": text}})
    result = {"modes": {"currentModeId": session.mode, "availableModes": [dict(mode) for mode in MODES]}}
    return result
