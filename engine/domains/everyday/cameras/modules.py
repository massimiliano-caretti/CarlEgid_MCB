"""
Camera modules: where the cameras come from. Built in: "rtsp" (RTSP / ONVIF cameras of the LAN, offline) and
"blink" (Blink cloud, online after the user's OK). Other sources plug in WITHOUT changing the cameras agent:

    register_module(CameraModule(...))

A module gives a key, a label, whether it is online, and two optional async callables: list_cameras(context) ->
[{"name", "source", ...}] and snapshot(context, camera_name, output_path) -> Path. camera_list shows every module;
camera_snapshot uses a module's snapshot for a camera whose name it lists: snapshot raises LookupError for a camera
that is not its own (the next module is tried) and CameraModuleError with the text for the user when it cannot take it.

Home Assistant is such a module: engine/domains/everyday/homeassistant/cameras.py, loaded here when the modules are
asked for (or by the Home Assistant agent). The stub below only says it is not available when that import fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable


class CameraModuleError(RuntimeError):
    """A module could not take a snapshot of one of its cameras (the message is for the user)."""


@dataclass(frozen=True)
class CameraModule:
    key: str
    label: str
    online: bool = False
    available: Callable[[Any], bool] = lambda services: True
    list_cameras: Callable[[Any], Awaitable[list[dict]]] | None = None
    snapshot: Callable[[Any, str, Path], Awaitable[Path]] | None = None
    note: str = ""


_modules: dict[str, CameraModule] = {}


def register_module(module: CameraModule) -> None:
    _modules[module.key] = module


def unregister_module(key: str) -> None:
    _modules.pop(key, None)
    if key == HOME_ASSISTANT_STUB.key:
        _modules[key] = HOME_ASSISTANT_STUB


def _load_home_assistant() -> None:
    """
    The real Home Assistant module in place of the stub. The agent's manifest is lazy (framework/registry.py): its
    agent.py, which also registers the module, may never be imported, so the Cameras agent asks for it here.
    """
    if _modules.get(HOME_ASSISTANT_STUB.key) is HOME_ASSISTANT_STUB:
        try:
            from engine.domains.everyday.homeassistant.cameras import MODULE
        except ImportError:
            return
        register_module(MODULE)


def modules() -> list[CameraModule]:
    _load_home_assistant()
    return list(_modules.values())


def get_module(key: str) -> CameraModule | None:
    _load_home_assistant()
    return _modules.get(key)


async def module_snapshot(context: Any, name: str, output_path: Path) -> tuple[CameraModule, Path] | None:
    """
    The snapshot of a camera of another module: the first available module that knows the name takes it (None when
    none does). CameraModuleError, prefixed with the module's label, when the module that knows it cannot.
    """
    for module in modules():
        if module.snapshot is None or not module.available(context.services):
            continue
        try:
            return module, await module.snapshot(context, name, output_path)
        except LookupError:
            continue
        except CameraModuleError as exc:
            raise CameraModuleError(f"{module.label}: {exc}") from exc
    return None


HOME_ASSISTANT_STUB = CameraModule(
    "homeassistant", "Home Assistant", online=False, available=lambda services: False,
    note="not available yet: Home Assistant cameras will come from the Home Assistant agent when it is installed")

register_module(CameraModule("rtsp", "RTSP / ONVIF (local network)", online=False))
register_module(CameraModule("blink", "Blink (Amazon cloud)", online=True,
                             note="online: used only after your OK; unofficial API, may break when Amazon changes it"))
register_module(HOME_ASSISTANT_STUB)
