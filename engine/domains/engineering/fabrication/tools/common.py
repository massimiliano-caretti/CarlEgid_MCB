"""Helpers shared by the tools."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool, to_json
from engine.core.service_views import SettingsView


MAX_RESULT_CHARS = 24_000


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def fabrication_settings(context: ToolContext):
    from engine.core.settings import FabricationSettings

    services: SettingsView = context.services
    return getattr(services.settings, "fabrication", None) or FabricationSettings()


def _agent():
    from engine.domains.engineering.fabrication.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _json(data) -> str:
    return to_json(data, limit=MAX_RESULT_CHARS)


def _path(arguments: dict, context: ToolContext, key: str = "path", required: bool = True) -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path
    from engine.domains.engineering.fabrication import FabricationError

    raw = str(arguments.get(key) or "").strip()
    if not raw:
        if required:
            raise FabricationError(f"{key} is required")
        return None
    path = resolve_code_path(raw, context)
    if not path.is_file():
        raise FabricationError(f"{path} does not exist or is not a file")
    return path


def _outputs(context: ToolContext) -> Path:
    folder = context.workspace / "outputs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _output(context: ToolContext, stem: str, suffix: str) -> Path:
    from engine.tools.media.subtitles import unique_output

    return unique_output(_outputs(context), stem, suffix)


def _workshop_path(context: ToolContext) -> Path:
    from engine.domains.engineering.fabrication.workshop import path_for

    services: SettingsView = context.services
    return path_for(services.settings.paths.data_dir, context.user_id)


def _workshop(context: ToolContext) -> dict:
    from engine.domains.engineering.fabrication.workshop import load

    return load(_workshop_path(context))


def _machine(context: ToolContext, name: str = "", kind: str = "") -> dict | None:
    from engine.domains.engineering.fabrication.workshop import machine

    return machine(_workshop(context), name, kind)


def _gcode_machine(declared: dict | None, arguments: dict):
    from engine.domains.engineering.fabrication.gcode import Machine

    declared = declared or {}
    size = arguments.get("machine_size_mm") or declared.get("size_mm")
    return Machine(kind=str(arguments.get("kind") or declared.get("kind") or ""),
                   size_mm=tuple(float(v) for v in size) if size else None,
                   accel=float(arguments.get("accel_mm_s2") or declared.get("accel_mm_s2") or 0) or None,
                   rapid_mm_min=float(arguments.get("rapid_mm_min") or declared.get("rapid_mm_min") or 0) or None,
                   max_feed_mm_min=float(declared.get("max_feed_mm_min") or 0) or None,
                   stock_thickness=float(arguments["stock_thickness_mm"]) if arguments.get("stock_thickness_mm")
                   else None)


def _picture(context: ToolContext, segments, stem: str) -> Path | None:
    """A toolpath picture (lines coloured by height) in the outputs folder, None when there is nothing to draw."""
    import numpy as np

    from engine.formats.mesh3d.preview import render_toolpath

    if not segments:
        return None
    array = np.asarray(segments, dtype=float).reshape(-1, 2, 3)
    if len(array) > 60_000:
        array = array[:: len(array) // 60_000 + 1]
    target = _output(context, f"{stem}_toolpath", ".png")
    render_toolpath(array, target)
    return target


class _FabTool(DomainTool):
    """Runs compute() in a thread; the errors of the fabrication package become a failure text."""

    owner_only = True

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError

        try:
            return await asyncio.to_thread(self.compute, arguments, context)
        except (FabricationError, ValueError, OSError, KeyError, TypeError) as exc:
            return ToolResult.failure(str(exc))

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


async def _sandboxed(context: ToolContext, command: list[str], readable: list[Path], writable: list[Path],
                     timeout_s: float, label: str, env: dict[str, str] | None = None):
    from engine.tools.media.model3d import _run_program

    return await _run_program(context, command, readable, writable, timeout_s, label, env=env)


# --------------------------------------------------------------------------- #
# Machines on the network
# --------------------------------------------------------------------------- #

async def _session(context: ToolContext, name: str, purpose: str):
    """(Client, "") or (None, refusal) for the declared machine, with the online declaration / consent."""
    from engine.domains.framework.online import ensure_online
    from engine.domains.engineering.fabrication import FabricationError
    from engine.domains.engineering.fabrication.machines import LAN_SERVICE, REMOTE_SERVICE, Client, connection_for

    problem = _require(context, ["httpx"])
    if problem:
        return None, problem
    declared = _machine(context, name)
    if declared is None:
        return None, (f"no declared machine named '{name}'" if name else
                      "name the machine (fab_workshop action=list shows the declared ones)")
    try:
        services: SettingsView = context.services
        connection = connection_for(declared, services.settings.paths.data_dir)
    except FabricationError as exc:
        return None, str(exc)
    refusal = await ensure_online(context, LAN_SERVICE if connection.local else REMOTE_SERVICE, purpose)
    if refusal:
        return None, refusal
    settings = fabrication_settings(context)
    return Client(connection, float(settings.machine_timeout_s),
                  api_key_fallback=bool(getattr(settings, "prusalink_api_key_fallback", False))), ""
