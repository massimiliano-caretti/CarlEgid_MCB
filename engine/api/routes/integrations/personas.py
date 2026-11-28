"""
Voice personality routes (personas / animated companions): list, create or edit, delete,
and the voices a persona can use (Piper voices and the saved voices with consent).
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.companions import Persona, PersonaVoices
from engine.api.contracts.records import Deleted
from engine.api.dependencies import current_user_id, get_access, get_services
from engine.core.i18n import msg
from engine.assistant.speech.cloned_voice import any_installed, consented_voices
from engine.assistant.style.personas import AVATAR_CHARACTERS, SAVED_VOICE_PREFIX, clean_voice
from engine.security.auth.access_policy import Access
from engine.core.service_views import AgentCatalogue, MediaBackends

router = APIRouter(prefix="/api/personas", tags=["personas"])


class PersonaBody(BaseModel):
    id: str | None = None
    label: str
    description: str = ""
    directives: str = ""
    profile: str = ""
    options: dict[str, Any] = Field(default_factory=dict)
    voice: str = ""
    speed: float = 1.0
    pitch: float = 1.0
    expressiveness: float = 0.5
    avatar: dict[str, str] = Field(default_factory=dict)
    emoji: str = ""


def _store(services: AgentCatalogue):
    if not services.personas:
        raise HTTPException(status_code=503, detail=msg("Personas are not available"))
    return services.personas


@router.get("", **typed(list[Persona]))
async def list_personas(access: Access = Depends(get_access), services: AgentCatalogue = Depends(get_services)):
    return [p.to_dict() for p in _store(services).list(access.user_id)]


@router.get("/voices", **typed(PersonaVoices))
async def persona_voices(user_id: str | None = Depends(current_user_id), services: MediaBackends = Depends(get_services)):
    """Voices for the persona editor: the installed Piper voices and the user's saved voices with consent."""
    saved = consented_voices(services.settings.paths.data_dir, user_id) if any_installed() else []
    return {
        "builtin": services.tts.available_voices(),
        "saved": [{"id": f"{SAVED_VOICE_PREFIX}{name}", "name": name} for name in saved],
        "characters": list(AVATAR_CHARACTERS),
    }


@router.post("", **typed(Persona))
async def save_persona(body: PersonaBody, user_id: str | None = Depends(current_user_id),
                       services: AgentCatalogue = Depends(get_services)):
    voice = clean_voice(body.voice)
    if voice.startswith(SAVED_VOICE_PREFIX) and \
            voice[len(SAVED_VOICE_PREFIX):] not in consented_voices(services.settings.paths.data_dir, user_id):
        # Only voices saved with a declaration of consent (save_voice) can speak for a persona
        raise HTTPException(status_code=400, detail=msg("Saved voice not found or saved without consent"))
    try:
        return _store(services).upsert(body.model_dump(), user_id).to_dict()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.delete("/{persona_id}", **typed(Deleted))
async def delete_persona(persona_id: str, user_id: str | None = Depends(current_user_id),
                         services: AgentCatalogue = Depends(get_services)):
    return {"deleted": _store(services).delete(persona_id, user_id)}
