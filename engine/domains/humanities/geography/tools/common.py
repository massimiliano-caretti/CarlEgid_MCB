"""Helpers shared by the tools."""

from __future__ import annotations

import json
from pathlib import Path

from engine.storage.output_names import clean_stem, free_file
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.core.service_views import SettingsView


RESULT_NOTE = ("Report these computed values as they are (never round them into different facts or add numbers of "
               "your own); state the method / source notes.")


def _agent():
    from engine.domains.humanities.geography.agent import AGENT
    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies
    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _settings(context: ToolContext):
    from engine.domains.humanities.geography import geography_settings
    services: SettingsView = context.services
    return geography_settings(services.settings)


async def _declared(context: ToolContext, service_key: str, purpose: str) -> str:
    from engine.domains.framework import online

    service = next(s for s in _agent().online if s.key == service_key)
    return await online.ensure_online(context, service, purpose)


def _result(title: str, result, context: ToolContext, notes: list[str] | None = None,
            files: list[Path] | None = None) -> ToolResult:
    lines = [f"{title} — computed by CarlEgid.",
             "Result: " + json.dumps(result, ensure_ascii=False, separators=(", ", ": "), default=str)]
    if files:
        lines.append("Created:\n" + "\n".join(f"- {f}" for f in files))
    if notes:
        lines.append("Method / source notes:\n" + "\n".join(f"- {n}" for n in notes))
    lines.append(RESULT_NOTE)
    services: SettingsView = context.services
    return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                      files=list(files or []))


def _free_name(folder: Path, stem: str, suffix: str) -> Path:
    """A file name in folder that does not exist yet (never overwrites)."""
    return free_file(folder, clean_stem(stem, "geography", limit=60, dots=False), suffix)


def _point(value) -> tuple[float, float]:
    """(lat, lon) from [lat, lon], {"lat", "lon"} or {"latitude", "longitude"} (texts in DMS accepted)."""
    from engine.domains.humanities.geography import GeographyError
    from engine.domains.humanities.geography.coords import parse_angle

    if isinstance(value, dict):
        lat = value.get("lat", value.get("latitude"))
        lon = value.get("lon", value.get("lng", value.get("longitude")))
    elif isinstance(value, (list, tuple)) and len(value) >= 2:
        lat, lon = value[0], value[1]
    else:
        raise GeographyError(f"not a point: {value!r} (use [lat, lon] or {{lat, lon}})")
    if lat is None or lon is None:
        raise GeographyError(f"not a point: {value!r}")
    return parse_angle(lat), parse_angle(lon)


def _reproject(data, context: ToolContext) -> list[str]:
    """A projected file in WGS84 longitude / latitude (pyproj when installed, else UTM / Web Mercator built in)."""
    from engine.domains.humanities.geography import GeographyError
    from engine.domains.humanities.geography.reproject import to_lon_lat

    try:
        return to_lon_lat(data)
    except GeographyError as exc:
        hint = _require(context, ["pyproj_engine"])
        raise GeographyError(f"{exc}. {hint}" if hint else str(exc)) from exc
