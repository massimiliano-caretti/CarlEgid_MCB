"""
Output style routes: list (built-in styles and the user's own), create or edit, delete.

Per user, like the personas: every user sees the built-in styles and only the custom styles they created; editing or
deleting another user's style fails as if it did not exist. The style chosen for a turn travels with the chat request
(ChatBody.output_style) and is applied by effective_profile (engine/assistant/style/personas.py).
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.companions import OutputStyle
from engine.api.contracts.records import Deleted
from engine.api.dependencies import current_user_id, get_services
from engine.core.i18n import msg
from engine.core.service_views import AgentCatalogue

router = APIRouter(prefix="/api/output-styles", tags=["output styles"])


class OutputStyleBody(BaseModel):
    id: str | None = None
    label: str
    description: str = ""
    directives: str = ""


def _store(services: AgentCatalogue):
    if not getattr(services, "output_styles", None):
        raise HTTPException(status_code=503, detail=msg("Output styles are not available"))
    return services.output_styles


@router.get("", **typed(list[OutputStyle]))
async def list_styles(user_id: str | None = Depends(current_user_id), services: AgentCatalogue = Depends(get_services)):
    return [s.to_dict() for s in _store(services).list(user_id)]


@router.post("", **typed(OutputStyle))
async def save_style(body: OutputStyleBody, user_id: str | None = Depends(current_user_id),
                     services: AgentCatalogue = Depends(get_services)):
    try:
        return _store(services).upsert(body.model_dump(), user_id).to_dict()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.delete("/{style_id}", **typed(Deleted))
async def delete_style(style_id: str, user_id: str | None = Depends(current_user_id),
                       services: AgentCatalogue = Depends(get_services)):
    return {"deleted": _store(services).delete(style_id, user_id)}
