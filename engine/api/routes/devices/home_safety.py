"""
Home safety (engine/assistant/home_safety; TODO_LIST HS10): the panel's state, arming and the test alert. OWNER ONLY.
Not a medical or certified safety device; it never calls an emergency number, and no alert leaves this computer
until the owner chooses the contacts (HS12 / HS15).

    GET  /api/home-safety              the state: on / off, armed, the senses, the alert paths, the last decisions
    PUT  /api/home-safety/armed        {armed, away}: arms / disarms (refused while home_safety.enabled is off);
                                       away = the home is empty (the intrusion sense reads only then)
    POST /api/home-safety/test-alert   exercises the alert path: the stub, logged, nothing sent
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.device_inputs import HomeSafetyAlert, HomeSafetyState
from engine.api.dependencies import get_services, require_owner
from engine.assistant.home_safety import monitor
from engine.core.i18n import msg
from engine.core.service_views import MediaBackends, SettingsView

router = APIRouter(prefix="/api/home-safety", tags=["home_safety"], dependencies=[Depends(require_owner)])


class ArmedBody(BaseModel):
    armed: bool
    away: bool = False                   # the home is empty: nobody should be there (the intrusion sense, HS7)


def _monitor(services: SettingsView) -> monitor.Monitor:
    return monitor.monitor_for(services.settings.paths.data_dir)


def _require_on(services: SettingsView) -> None:
    if not monitor.enabled(services.settings):
        raise HTTPException(status_code=409, detail=msg("Home safety is off (home_safety.enabled in config/settings.yaml)"))


def _follow(services: MediaBackends, armed: bool) -> None:
    from engine.tools.home_safety.common import follow_streams

    follow_streams(services, armed)


@router.get("", **typed(HomeSafetyState))
async def get_state(services: MediaBackends = Depends(get_services)):
    found = _monitor(services).status(services.settings)
    if found["armed"]:
        _follow(services, True)                       # the webcam's skeleton stream resumes after a restart (HS2)
    return found


@router.put("/armed", **typed(HomeSafetyState))
async def put_armed(body: ArmedBody, services: MediaBackends = Depends(get_services)):
    if body.armed:
        _require_on(services)
    found = _monitor(services).arm(services.settings, body.armed, "panel", away=body.away)
    _follow(services, body.armed)
    return found


@router.post("/test-alert", **typed(HomeSafetyAlert))
async def post_test_alert(services: SettingsView = Depends(get_services)):
    _require_on(services)
    return _monitor(services).test_alert(services.settings, "panel")
