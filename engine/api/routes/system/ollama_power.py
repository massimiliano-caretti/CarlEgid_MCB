"""
The ON / OFF switch of the chat bar (engine/llm/residency/ollama_power.py): the state of Ollama and the two actions.
Owner only: stopping Ollama frees the memory every user's chats depend on.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from engine.api.dependencies import get_services, require_owner
from engine.llm.residency.ollama_power import OllamaPower
from engine.api.contracts.system import PowerState
from engine.api.contracts import typed
from engine.core.service_views import ModelTools

router = APIRouter(prefix="/api/ollama/power", tags=["ollama"], dependencies=[Depends(require_owner)])


class PowerBody(BaseModel):
    on: bool
    model: str = ""                      # ON: the model selected in the chat ("" = the default model)


def _power(services: ModelTools) -> OllamaPower:
    power = getattr(services, "ollama_power", None)
    if power is None:
        power = OllamaPower(services)
        services.ollama_power = power
    return power


@router.get("", **typed(PowerState))
async def power_state(services: ModelTools = Depends(get_services)):
    return await _power(services).status()


@router.post("", **typed(PowerState))
async def set_power(body: PowerBody, services: ModelTools = Depends(get_services)):
    power = _power(services)
    return await (power.on(body.model.strip()) if body.on else power.off())
