"""CarlEgid's voice setting (engine/assistant/style/personas.py): the companion window reads its look from here."""

from fastapi import APIRouter, Depends, HTTPException

from engine.api.contracts import typed
from engine.api.contracts.companions import Persona
from engine.api.dependencies import get_access, get_services
from engine.core.i18n import msg
from engine.security.auth.access_policy import Access
from engine.core.service_views import AgentCatalogue

router = APIRouter(prefix="/api/personas", tags=["personas"])


@router.get("", summary="List the voice settings", **typed(list[Persona]))
async def list_personas(access: Access = Depends(get_access), services: AgentCatalogue = Depends(get_services)):
    if not services.personas:
        raise HTTPException(status_code=503, detail=msg("Voice settings are not available"))
    return [persona.to_dict() for persona in services.personas.list(access.user_id)]
