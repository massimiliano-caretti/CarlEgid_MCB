"""
The live checks (#/live-checks, interface/js/components/live_checks_page.js; engine/maintenance/live_checks.py),
owner only: the built features waiting for a person to try them once, and his answers.

  GET  /api/live-checks                 the items of config/live_checks.yaml, the answers, and every need with whether
                                        it is available now (Ollama / ComfyUI probed at most PROBE_TIMEOUT_S, the
                                        profile's features, an NVIDIA GPU, Podman / Docker)
  PUT  /api/live-checks/{item_id}       {state: works | fails | skip | "", note} -> the answer as stored, with the time
                                        and CarlEgid's version (written atomically into data/live_checks/answers.json)
  GET  /api/live-checks/export          ?format=markdown (default) | json: the answers as a download for the developer
"""

from __future__ import annotations

import asyncio
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.live_checks import LiveCheckAnswer, LiveChecksView
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import EngineReadiness, SettingsView

router = APIRouter(prefix="/api/live-checks", tags=["live checks"], dependencies=[Depends(require_owner)])


class AnswerBody(BaseModel):
    state: Literal["works", "fails", "skip", ""] = ""
    note: str = Field(default="", max_length=4000)


def _version() -> str:
    from engine.core import version

    try:
        return version.current()
    except (OSError, ValueError):
        return "unknown"


def _host_programs() -> tuple[bool, bool]:
    from engine.core.platform.os_support import find_program

    return bool(find_program("nvidia-smi")), bool(find_program("podman") or find_program("docker"))


@router.get("", **typed(LiveChecksView))
async def view(services: EngineReadiness = Depends(get_services)):
    from engine.core.features import active
    from engine.maintenance import live_checks

    data = live_checks.catalog()
    probes = await services.readiness.probe(services, wait=False)
    gpu, container = await asyncio.to_thread(_host_programs)
    needs = live_checks.needs_state(data, probes=probes, features=active(services.settings), gpu=gpu,
                                    container=container)
    for name, need in data["needs"].items():
        needs[name]["label"] = need.get("label", {})
    answers = await asyncio.to_thread(live_checks.read_answers, services.settings.paths.data_dir)
    return {"version": _version(), "areas": data["areas"], "needs": needs, "items": data["items"], "answers": answers}


@router.put("/{item_id}", **typed(LiveCheckAnswer))
async def answer(item_id: str, body: AnswerBody, services: SettingsView = Depends(get_services)):
    from engine.maintenance import live_checks

    if item_id not in live_checks.item_ids(live_checks.catalog()):
        raise HTTPException(status_code=404, detail=msg("No live check has this id"))
    return await asyncio.to_thread(live_checks.save_answer, services.settings.paths.data_dir, item_id, body.state,
                                   body.note, _version())


@router.get("/export")
async def export(format: Literal["markdown", "json"] = Query("markdown"),
                 services: SettingsView = Depends(get_services)):
    from engine.maintenance import live_checks

    data = live_checks.catalog()
    answers = await asyncio.to_thread(live_checks.read_answers, services.settings.paths.data_dir)
    version = _version()
    if format == "json":
        body = json.dumps(live_checks.export_json(data, answers, version), ensure_ascii=False, indent=1)
        return Response(body, media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="carlegid-live-checks.json"'})
    return Response(live_checks.export_markdown(data, answers, version), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="carlegid-live-checks.md"'})
