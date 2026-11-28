"""
Hook for the Cameras agent: the cameras of Home Assistant as one more camera MODULE, without the Cameras agent
knowing how Home Assistant works. Everything goes through the same checks as the Home Assistant agent's tools
(access.open_session: configured, local model only, owner / allowed areas, online declaration or consent).

    from engine.domains.everyday.homeassistant import cameras as ha_cameras

    cams, problem = await ha_cameras.list_cameras(context)        # [{"id", "name", "area", "state", ...}], ""
    path, problem = await ha_cameras.snapshot(context, "camera.front_door", folder)   # JPEG/PNG saved, never
                                                                  # overwriting; analysed only by the local model
    url, problem = await ha_cameras.stream_url(context, "camera.front_door")   # HLS playlist: the signed path HA
                                                                  # returns, valid for a short time

MODULE is the "homeassistant" camera module of engine/domains/everyday/cameras/modules.py (registered by the Home
Assistant agent, agent.py): available once the URL and the token are set; its snapshot takes a camera by entity id or
by name. Images stay on this computer: the caller saves them in the chat's outputs folder or its own archive.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.domains.everyday.cameras.modules import CameraModule, CameraModuleError
from engine.domains.everyday.homeassistant import config
from engine.domains.everyday.homeassistant.access import load_home, open_session
from engine.domains.everyday.homeassistant.analysis import new_path
from engine.domains.everyday.homeassistant.client import HAError
from engine.core.service_views import SettingsView

EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp"}


async def list_cameras(context: Any) -> tuple[list[dict], str]:
    session, problem = await open_session(context, "list of the cameras")
    if session is None:
        return [], problem
    try:
        async with session.client as client:
            home = await load_home(client, session.access)
    except HAError as exc:
        return [], str(exc)
    cameras = [{"id": e.entity_id, "name": e.name, "area": e.area, "state": e.state,
                "brand": e.attributes.get("brand", ""), "model": e.attributes.get("model_name", ""),
                "motion_detection": e.attributes.get("motion_detection")}
               for e in home.entities.values() if e.domain == "camera"]
    return sorted(cameras, key=lambda c: c["id"]), ""


async def _allowed(client, session, entity_id: str) -> str:
    if not entity_id.startswith("camera."):
        return f"{entity_id} is not a camera"
    if session.access is not None:
        home = await load_home(client, session.access)
        if entity_id not in home.entities:
            return f"{entity_id} is not among the entities you may use"
    return ""


async def snapshot(context: Any, entity_id: str, folder: Path) -> tuple[Path | None, str]:
    session, problem = await open_session(context, f"snapshot of {entity_id}")
    if session is None:
        return None, problem
    try:
        async with session.client as client:
            problem = await _allowed(client, session, entity_id)
            if problem:
                return None, problem
            data, content_type = await client.camera_image(entity_id)
    except HAError as exc:
        return None, str(exc)
    suffix = EXTENSIONS.get(content_type.split(";")[0].strip().lower())
    if not data or suffix is None:
        return None, f"Home Assistant did not send an image for {entity_id} ({content_type or 'no type'})"
    target = new_path(Path(folder), "ha_" + entity_id.replace(".", "_"), suffix)
    target.write_bytes(data)
    return target, ""


async def stream_url(context: Any, entity_id: str) -> tuple[str, str]:
    session, problem = await open_session(context, f"live view of {entity_id}")
    if session is None:
        return "", problem
    try:
        async with session.client as client:
            problem = await _allowed(client, session, entity_id)
            if problem:
                return "", problem
            result = await client.ws_call("camera/stream", entity_id=entity_id, format="hls")
    except HAError as exc:
        return "", str(exc)
    path = str((result or {}).get("url") or "")
    return (session.connection.url + path if path.startswith("/") else path), ""


# --------------------------------------------------------------------------- #
# The camera module: the hooks above in the shape of the Cameras agent's registry
# --------------------------------------------------------------------------- #

def _configured(services: SettingsView) -> bool:
    """URL and token set (the checks of open_session still run on every call)."""
    return config.load(services.settings).configured and bool(config.token_store(services.settings).token())


async def _module_list(context: Any) -> list[dict]:
    cameras, problem = await list_cameras(context)
    if problem:
        raise CameraModuleError(problem)
    return [{**camera, "source": "homeassistant"} for camera in cameras]


async def _entity_id(context: Any, name: str) -> str:
    """The entity id of a camera named by its id or its Home Assistant name (case-insensitive); "" when none."""
    if name.startswith("camera."):
        return name
    cameras, problem = await list_cameras(context)
    if problem:
        raise CameraModuleError(problem)
    wanted = name.strip().casefold()
    return next((c["id"] for c in cameras if wanted in (c["id"].casefold(), str(c["name"]).casefold())), "")


async def _module_snapshot(context: Any, name: str, output_path: Path) -> Path:
    entity_id = await _entity_id(context, name)
    if not entity_id:
        raise LookupError(name)
    path, problem = await snapshot(context, entity_id, Path(output_path).parent)
    if path is None:
        raise CameraModuleError(problem)
    return path


MODULE = CameraModule("homeassistant", "Home Assistant", online=False, available=_configured,
                      list_cameras=_module_list, snapshot=_module_snapshot,
                      note="the cameras of your Home Assistant server (the Home Assistant agent's URL and token)")
