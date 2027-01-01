"""
Media player routes: recognition of the short player commands for the interface.

While CarlEgid is answering, a message is normally queued for the model (interjection). With a player open the
interface first asks here whether the text is a short player command ("pausa", "louder"): if so it executes it at
once instead of queueing it. The same table serves the fast path of the chat runner (engine/assistant/media_player.py).
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from engine.assistant.media_player import match_command
from engine.api.dependencies import current_user_id
from engine.api.contracts import typed
from engine.api.contracts.media_jobs import MediaCommand

router = APIRouter(prefix="/api/media", tags=["media"])


class CommandBody(BaseModel):
    text: str = Field("", max_length=200)


@router.post("/command", **typed(MediaCommand))
async def recognise_command(body: CommandBody, user_id: str | None = Depends(current_user_id)):
    return {"command": match_command(body.text)}
