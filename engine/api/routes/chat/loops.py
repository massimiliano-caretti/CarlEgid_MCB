"""
Routes of the loops (engine/assistant/scheduler/loops.py): per user, on the user's own chats only (a network user reaches only
their chats, with the scheduled tasks' 5-minute floor).

  GET  /api/loops?conversation_id=   the loops of a chat (active first)
  POST /api/loops/command            {conversation_id, text}: the text after "/loop" -> start, stop or status
  POST /api/loops/stop               {conversation_id, loop_id?}: stops the chat's active loops (or one)
  POST /api/loops/goal               {conversation_id, text}: the text after "/goal" -> start, pause, resume, stop or
                                     status of the chat's goal (engine/assistant/scheduler/goals.py)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.agents.chat.runner import ChatRunner
from engine.api.dependencies import get_access, get_chat_runner, get_services, owned_conversation
from engine.security.auth.access_policy import Access
from engine.core.i18n import localization_fields, msg
from engine.assistant.scheduler import goals, loops
from engine.assistant.scheduler.schedule_rules import ScheduleError
from engine.api.contracts.chat import LoopReply
from engine.api.contracts import typed
from engine.core.service_views import ChatAgenda, Scheduling

router = APIRouter(prefix="/api/loops", tags=["loops"])


class CommandBody(BaseModel):
    conversation_id: str
    text: str = ""


class StopBody(BaseModel):
    conversation_id: str
    loop_id: str | None = None


def _reply(text, **extra) -> dict:
    return {"message": str(text), **localization_fields(text, "message_"), **extra}


def _status(services: Scheduling, user_id, conversation_id) -> dict:
    listed = [loops.public(task) for task in loops.of_conversation(services, user_id, conversation_id)]
    active = [item for item in listed if item["active"]]
    if not active:
        return _reply(msg("No loop is running in this chat"), loops=listed)
    first = active[0]
    return _reply(msg("Loop running: iteration {iteration} of {maximum}, until: {until}", iteration=first["iteration"],
                      maximum=first["max_iterations"], until=first["until"] or loops.DEFAULT_CONDITION), loops=listed)


@router.get("")
async def list_loops(conversation_id: str, access: Access = Depends(get_access),
                     services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return {"loops": [loops.public(task) for task in loops.of_conversation(services, access.user_id, conversation_id)]}


@router.post("/command", **typed(LoopReply))
async def loop_command(body: CommandBody, access: Access = Depends(get_access),
                       services: ChatAgenda = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    owned_conversation(services, body.conversation_id, access.user_id)
    try:
        command = loops.parse_command(body.text)
        if command["action"] == "status":
            return _status(services, access.user_id, body.conversation_id)
        if command["action"] == "stop":
            count = loops.stop(services, runner, access.user_id, body.conversation_id)
            return _reply(msg("Loops stopped: {count}", count=count), stopped=count)
        task = loops.create(services, access.user_id, body.conversation_id, command["prompt"], command["until"],
                            command["every_seconds"], access.restricted)
    except (loops.LoopError, ScheduleError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    item = loops.public(task)
    text = (msg("Loop started: every {seconds} s, until: {until}", seconds=item["every_seconds"],
                until=item["until"] or loops.DEFAULT_CONDITION) if item["every_seconds"] else
            msg("Loop started: CarlEgid chooses the interval, until: {until}", until=item["until"] or loops.DEFAULT_CONDITION))
    return _reply(text, loop=item)


@router.post("/stop")
async def stop_loops(body: StopBody, access: Access = Depends(get_access),
                     services: ChatAgenda = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    owned_conversation(services, body.conversation_id, access.user_id)
    return {"stopped": loops.stop(services, runner, access.user_id, body.conversation_id, body.loop_id)}


def _goal_reply(text, task: dict | None) -> dict:
    return _reply(text, goal=loops.public(task) if task else None)


def _goal_status(services: Scheduling, user_id, conversation_id) -> dict:
    listed = goals.of_conversation(services, user_id, conversation_id)
    if not listed:
        return _goal_reply(msg("No goal in this chat"), None)
    task = listed[0]
    item = goals.progress(task)
    budget = goals.budget_text(task)
    if task["enabled"]:
        return _goal_reply(msg("Goal active: iteration {iteration}, budget used {budget}, last check: {check}",
                               iteration=item["iteration"], budget=budget, check=item["last_check"] or "-"), task)
    return _goal_reply(msg("Goal not active ({outcome}): iteration {iteration}, budget used {budget}, last check: {check}",
                           outcome=item["outcome"] or "paused", iteration=item["iteration"], budget=budget,
                           check=item["last_check"] or "-"), task)


@router.post("/goal", **typed(LoopReply))
async def goal_command(body: CommandBody, access: Access = Depends(get_access),
                       services: ChatAgenda = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    """Per user: the chat must be the user's own (owned_conversation) and only the user's goals are listed or changed."""
    owned_conversation(services, body.conversation_id, access.user_id)
    try:
        command = goals.parse_command(body.text)
        action = command["action"]
        if action == "status":
            return _goal_status(services, access.user_id, body.conversation_id)
        if action in ("pause", "stop"):
            task = goals.pause(services, runner, access.user_id, body.conversation_id, final=action == "stop")
            if task is None:
                return _goal_reply(msg("No goal is active in this chat"), None)
            return _goal_reply(msg("Goal stopped") if action == "stop" else msg("Goal paused: /goal resume takes it back"), task)
        if action == "resume":
            task = goals.resume(services, access.user_id, body.conversation_id, command["seconds"], command["tokens"])
            return _goal_reply(msg("Goal resumed: budget used {budget}", budget=goals.budget_text(task)), task)
        task = goals.create(services, access.user_id, body.conversation_id, command["objective"], command["until"],
                            command["seconds"], command["tokens"], access.restricted)
    except (loops.LoopError, ScheduleError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    check = task["schedule"]["goal"]["check"]
    text = (msg("Goal started: budget {budget}, verified when {check}", budget=goals.budget_text(task),
                check=goals.describe_check(check)) if check else
            msg("Goal started: budget {budget}, until: {until} (the assistant decides: no check could be read in it)",
                budget=goals.budget_text(task), until=task["schedule"]["until"] or loops.DEFAULT_CONDITION))
    return _goal_reply(text, task)
