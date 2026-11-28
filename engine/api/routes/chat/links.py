"""
Several chats open at once (engine/agents/chat/chat_links.py) and side questions (engine/agents/chat/side_question.py).

Per user, never owner-only: everyone works with their own chats, and only with them. Every route checks that the
chats it names belong to the caller (404 otherwise, as for the other chat routes), and the list shows only the
caller's chats: a user connected from the network never sees or reaches another user's chats.

  POST /api/chats/open                   {current}: the open tab reports its chat; answer: the user's open chats
                                         (name, state) and the messages from other chats this chat received since
                                         the last report (taken: a report changes state, so it is never a GET, which
                                         another web page could send through the owner's browser)
  GET  /api/chats/open                   the user's open chats only (read-only; no report, no messages taken)
  POST /api/chat/{id}/send-to-chat       {target, message}: a message from this chat to another chat of the user
  POST /api/chats/send                   the same without a sending chat (from the list of the open chats)
  POST /api/chat/{id}/btw                {question}: a side question answered apart, nothing saved
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.agents.chat import side_question
from engine.agents.chat.chat_links import ChatLinkError
from engine.agents.chat.runner import ChatRunner
from engine.api.dependencies import current_user_id, get_chat_runner, get_services, owned_conversation
from engine.core.i18n import msg
from engine.api.contracts.chat import OpenChats, SentToChat, SideAnswer
from engine.api.contracts import typed
from engine.core.service_views import ConversationStorage, SideQuestion

router = APIRouter(prefix="/api", tags=["chat-links"])


class SendBody(BaseModel):
    target: str
    message: str


class SideQuestionBody(BaseModel):
    question: str


def _links(runner: ChatRunner):
    if not runner.links.enabled():
        raise HTTPException(status_code=404, detail=msg("Messages between chats are turned off (server.chat_messaging)"))
    return runner.links


class ReportBody(BaseModel):
    current: str | None = None


@router.get("/chats/open", **typed(OpenChats))
async def open_chats(user_id: str | None = Depends(current_user_id), runner: ChatRunner = Depends(get_chat_runner)):
    return {"chats": _links(runner).open_chats(user_id), "notices": []}


@router.post("/chats/open", **typed(OpenChats))
async def report_open_chat(body: ReportBody | None = None, user_id: str | None = Depends(current_user_id),
                           runner: ChatRunner = Depends(get_chat_runner),
                           services: ConversationStorage = Depends(get_services)):
    links = _links(runner)
    notices: list[dict] = []
    current = body.current if body is not None else None
    if current:
        owned_conversation(services, current, user_id)
        links.mark_open(current)
        notices = links.take_notices(current)
    return {"chats": links.open_chats(user_id), "notices": notices}


def _send(runner: ChatRunner, user_id: str | None, from_id: str | None, body: SendBody) -> dict:
    try:
        return _links(runner).send(user_id, from_id, body.target, body.message)
    except ChatLinkError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/chat/{conversation_id}/send-to-chat", **typed(SentToChat))
async def send_from_chat(conversation_id: str, body: SendBody, user_id: str | None = Depends(current_user_id),
                         runner: ChatRunner = Depends(get_chat_runner), services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    return _send(runner, user_id, conversation_id, body)


@router.post("/chats/send", **typed(SentToChat))
async def send_from_list(body: SendBody, user_id: str | None = Depends(current_user_id),
                         runner: ChatRunner = Depends(get_chat_runner)):
    return _send(runner, user_id, None, body)


@router.post("/chat/{conversation_id}/btw", **typed(SideAnswer))
async def ask_side_question(conversation_id: str, body: SideQuestionBody, user_id: str | None = Depends(current_user_id),
                            runner: ChatRunner = Depends(get_chat_runner), services: SideQuestion = Depends(get_services)):
    conversation = owned_conversation(services, conversation_id, user_id)
    try:
        return await side_question.answer(services, runner, conversation, body.question)
    except side_question.SideQuestionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
