"""
The grammatical gender CarlEgid speaks of itself in (engine/assistant/style/gender_choice.py). Owner only.

  GET /api/assistant/gender   {gender, chosen, choices}: the gender in use, whether it was chosen in the interface
  PUT /api/assistant/gender   {gender: feminine | masculine | machine}: saved and applied at once (next turn)
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.core import persons
from engine.api.contracts import typed
from engine.api.contracts.owner_tools import AssistantGender
from engine.api.dependencies import get_services, require_owner
from engine.assistant.style import gender_choice
from engine.core.i18n import msg
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/assistant", tags=["system"], dependencies=[Depends(require_owner)])


class GenderBody(BaseModel):
    gender: str


def _view(services: SettingsView) -> dict:
    return {"gender": str(getattr(services.settings.agent, "assistant_gender", "") or "neutral"),
            "chosen": bool(gender_choice.chosen(persons.of(services.settings.paths).root)),
            "choices": list(gender_choice.CHOICES)}


@router.get("/gender", **typed(AssistantGender))
async def get_gender(services: SettingsView = Depends(get_services)):
    return _view(services)


@router.put("/gender", **typed(AssistantGender))
async def set_gender(body: GenderBody, services: SettingsView = Depends(get_services)):
    try:
        gender_choice.save(persons.of(services.settings.paths).root, services.settings.agent, body.gender)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Unknown gender: {gender}", gender=body.gender)) from exc
    return _view(services)
