"""
The agents map of a chat (AGM-1, engine/agents/runs/agent_board.py): every sub-agent the chat started, running or
finished, until dismissed. The owner reads any chat's map; a user only the maps of his own chats (404 otherwise, as
for the chat itself). Nothing of the map module is loaded before the first of these requests.

  GET    /api/chat/{id}/agents                      the root (the chat, its model) and the agents kept
  GET    /api/chat/{id}/agents/stream?agent=<id>    Server-Sent Events: agent_board (all of them), agent_detail (the
                                                    followed agent), then agent_update / agent_step / agent_gone as
                                                    they happen (batched, at most every agent_board.THROTTLE_S);
                                                    no polling: the map closes the stream when it is hidden
  GET    /api/chat/{id}/agents/{agent}              one agent: summary, prompt, steps with tool calls, result
  POST   /api/chat/{id}/agents/{agent}/message      {text}: "inbox" (a running specialist reads it at its next step)
                                                    or "chat" with the text to send as the chat's next message (the
                                                    answer to its question, or a run kept for delegate_task continue);
                                                    409 with the reason when the existing code cannot continue it
  POST   /api/chat/{id}/agents/{agent}/stop         stops it and the agents it started, at their next safe point
  POST   /api/chat/{id}/agents/stop                 stops every running agent of the chat
  DELETE /api/chat/{id}/agents/{agent}              dismisses a finished agent (409 while it runs)
  DELETE /api/chat/{id}/agents                      dismisses every finished agent

A run by its delegation run id (the run's card in the chat, engine/agents/delegation/inbox.py):

  GET    /api/chat/{id}/runs/{run}                  its state: running, waiting (its question), finished, unknown
  POST   /api/chat/{id}/runs/{run}/message          {text}: "queued" (read at its next step), or "waiting" /
                                                    "finished" with the text to send as the chat's next message (the
                                                    answer to its question, the follow-up); 403 when this person
                                                    cannot reach the run (another user's, a restricted message to a
                                                    run with full access), 404 when the chat has no such run
"""

from __future__ import annotations

import sys
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.chat import (AgentDetail, AgentMap, AgentMessageSent, AgentRunMessageSent, AgentRunState,
                                       AgentsDismissed, AgentsStopped)
from engine.api.dependencies import get_access, get_services, owned_conversation
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/chat", tags=["agents map"])
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
MESSAGE_CHARS = 8000
RUN_CHARS = 80


class AgentMessageBody(BaseModel):
    text: str


def _chat(services: ConversationStorage, conversation_id: str, access: Access) -> dict:
    """The chat if this person may see its agents: his own chat, or any chat for the owner."""
    try:
        return owned_conversation(services, conversation_id, access.user_id)
    except HTTPException:
        conversation = services.conversations.get_conversation(conversation_id) if access.owner else None
        if not conversation:
            raise
        return conversation


def _board(conversation: dict):
    """The chat's board, created when missing (the stream: the chat's first agent may start while it is open)."""
    from engine.agents.runs import agent_board
    return agent_board.board_for(conversation["id"], conversation.get("user_id"))


def _kept(conversation: dict):
    """The chat's board if it has one: before the engine's first sub-agent nothing is imported or created."""
    module = sys.modules.get("engine.agents.runs.agent_board")
    board = module.existing(conversation["id"]) if module is not None else None
    if board is None:
        raise HTTPException(status_code=404, detail=msg("Agent not found"))
    return board


def _agent(board, agent_id: str) -> dict:
    entry = board.get(agent_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=msg("Agent not found"))
    return entry


@router.get("/{conversation_id}/agents", **typed(AgentMap))
async def agent_map(conversation_id: str, access: Access = Depends(get_access),
                    services: ConversationStorage = Depends(get_services)):
    conversation = _chat(services, conversation_id, access)
    try:
        agents = _kept(conversation).summaries()
    except HTTPException:
        agents = []                                       # no agent yet: an empty map
    return {"root": {"id": conversation["id"], "title": conversation.get("title") or "",
                     "model": conversation.get("model") or ""},
            "agents": agents, "now": round(time.time(), 3)}


@router.get("/{conversation_id}/agents/stream")
async def agent_map_stream(conversation_id: str, request: Request, agent: str = "",
                           access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    board = _board(_chat(services, conversation_id, access))

    async def events():
        async for event in board.follow(agent, request.is_disconnected, services=services):
            yield event.to_sse()

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/{conversation_id}/agents/stop", **typed(AgentsStopped))
async def stop_all_agents(conversation_id: str, access: Access = Depends(get_access),
                          services: ConversationStorage = Depends(get_services)):
    conversation = _chat(services, conversation_id, access)
    try:
        return {"stopped": _kept(conversation).stop_all()}
    except HTTPException:                                 # no agent yet
        return {"stopped": []}


@router.delete("/{conversation_id}/agents", **typed(AgentsDismissed))
async def dismiss_finished_agents(conversation_id: str, access: Access = Depends(get_access),
                                  services: ConversationStorage = Depends(get_services)):
    conversation = _chat(services, conversation_id, access)
    try:
        return {"dismissed": _kept(conversation).dismiss_ended()}
    except HTTPException:                                 # no agent yet
        return {"dismissed": 0}


@router.get("/{conversation_id}/agents/{agent_id}", **typed(AgentDetail))
async def agent_detail(conversation_id: str, agent_id: str, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    board = _kept(_chat(services, conversation_id, access))
    return {"agent": board.detail(_agent(board, agent_id), services)}


@router.post("/{conversation_id}/agents/{agent_id}/message", **typed(AgentMessageSent))
async def message_agent(conversation_id: str, agent_id: str, body: AgentMessageBody,
                        access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    from engine.agents.runs.agent_board import MessageRefused

    board = _kept(_chat(services, conversation_id, access))
    entry = _agent(board, agent_id)
    try:
        return board.message(entry["id"], body.text[:MESSAGE_CHARS], services)
    except MessageRefused as exc:
        raise HTTPException(status_code=409, detail=exc.args[0] if exc.args else str(exc)) from exc   # translatable


@router.post("/{conversation_id}/agents/{agent_id}/stop", **typed(AgentsStopped))
async def stop_agent(conversation_id: str, agent_id: str, access: Access = Depends(get_access),
                     services: ConversationStorage = Depends(get_services)):
    board = _kept(_chat(services, conversation_id, access))
    return {"stopped": board.stop(_agent(board, agent_id)["id"])}


@router.delete("/{conversation_id}/agents/{agent_id}", **typed(AgentsDismissed))
async def dismiss_agent(conversation_id: str, agent_id: str, access: Access = Depends(get_access),
                        services: ConversationStorage = Depends(get_services)):
    board = _kept(_chat(services, conversation_id, access))
    dismissed = board.dismiss(_agent(board, agent_id)["id"])
    if dismissed is None:
        raise HTTPException(status_code=409, detail=msg("The agent is still working: stop it first"))
    return {"dismissed": dismissed}


@router.get("/{conversation_id}/runs/{run_id}", **typed(AgentRunState))
async def agent_run_state(conversation_id: str, run_id: str, access: Access = Depends(get_access),
                          services: ConversationStorage = Depends(get_services)):
    from engine.agents.delegation import inbox

    conversation = _chat(services, conversation_id, access)
    state, agent = inbox.state_of(services, conversation["id"], run_id[:RUN_CHARS])
    live = inbox.find(conversation["id"], run_id[:RUN_CHARS])
    return {"run": run_id[:RUN_CHARS], "state": state, "agent": agent, "queued": len(live.queue) if live else 0,
            "delivered": sum(1 for item in live.log if item.get("delivered_at")) if live else 0}


@router.post("/{conversation_id}/runs/{run_id}/message", **typed(AgentRunMessageSent))
async def message_agent_run(conversation_id: str, run_id: str, body: AgentMessageBody,
                            access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    from engine.agents.delegation import inbox

    conversation = _chat(services, conversation_id, access)
    text = body.text[:MESSAGE_CHARS].strip()
    if not text:
        raise HTTPException(status_code=409, detail=msg("Nothing to send"))
    run_id = run_id[:RUN_CHARS]
    sent = inbox.post(conversation["id"], run_id, text, user_id=access.user_id, owner=access.owner,
                      restricted=access.restricted, services=services)
    if sent.status == inbox.REFUSED:
        raise HTTPException(status_code=403, detail=msg("You cannot write to this agent"))
    if sent.status == inbox.UNKNOWN:
        raise HTTPException(status_code=404, detail=msg("Agent not found"))
    answer = {"status": sent.status, "run": sent.run_id, "agent": sent.agent}
    if sent.status != inbox.QUEUED:                       # it no longer works: the chat's next message carries it
        answer["text"] = inbox.chat_text(services, conversation["id"], run_id, sent.agent, sent.status, text)
    return answer
