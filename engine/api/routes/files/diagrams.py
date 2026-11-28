"""
Diagram route: POST /api/diagrams/render draws a diagram text (Mermaid, PlantUML, Graphviz DOT, draw.io XML) as SVG
with CarlEgid's own layout, for the "Preview" of a code block in the canvas panel (code_canvas.js).

Access: a signed-in user or a request from this computer; a guest from the network gets 401. The route is
stateless — it reads no file and no chat, runs no external program (only CarlEgid's drawing), and the text is
bounded (MAX_TEXT_CHARS), so nobody can reach another user's data through it.
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.dependencies import get_access, get_services
from engine.api.network_limits import heavy_slot
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.api.contracts import typed
from engine.api.contracts.media_jobs import DiagramDrawing

router = APIRouter(prefix="/api/diagrams", tags=["diagrams"])
MAX_TEXT_CHARS = 200_000


class RenderBody(BaseModel):
    text: str
    format: str | None = None          # mermaid | plantuml | dot | drawio (None: detected from the text)


def _render(text: str, fmt: str | None, settings) -> dict:
    from engine.formats.diagrams.formats import FORMATS, parse_text, summary
    from engine.formats.diagrams.layout import layout_graph
    from engine.formats.diagrams.produce import settings_of
    from engine.formats.diagrams.render import to_svg

    fmt = {"graphviz": "dot", "gv": "dot", "puml": "plantuml", "mmd": "mermaid"}.get((fmt or "").lower(), fmt or None)
    graph = parse_text(text, fmt if fmt in FORMATS else None)
    layout = layout_graph(graph, str(settings_of(settings).edges).lower() != "straight")
    return {"svg": to_svg(graph, layout), "summary": summary(graph), "warnings": graph.warnings[:20]}


@router.post("/render", **typed(DiagramDrawing))
async def render(body: RenderBody, access: Access = Depends(get_access),
                 services: SettingsView = Depends(get_services)):
    from engine.formats.diagrams.model import DiagramError

    if access.user is None and not access.local:
        raise HTTPException(status_code=401, detail=msg("Sign-in required"))
    if len(body.text) > MAX_TEXT_CHARS:
        raise HTTPException(status_code=413, detail=msg("The diagram is too large to draw here"))
    try:
        async with heavy_slot(services.settings, access):          # network users: one drawing at a time
            return await asyncio.to_thread(_render, body.text, body.format, services.settings)
    except DiagramError as exc:
        raise HTTPException(status_code=400, detail=msg("Diagram not drawn: {error}", error=str(exc))) from exc
