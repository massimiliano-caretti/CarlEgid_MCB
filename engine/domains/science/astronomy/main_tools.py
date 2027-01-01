"""
The astronomy agent's main-loop tool (astronomy.md `main_tools`, I217 M2 g): astro_sky_today, and the helpers every
astronomy tool shares (compute: the place, the sandboxed helper and the formatted answer;
engine/domains/science/astronomy/tools.py imports them from here). Kept apart so that creating the main-loop tool at
startup imports this module and the place schema only, not the exports, satellite, small-body, tide and
plate-solving tools; the place lookup and the helper load when it runs.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.core.i18n import msg
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.astronomy.tool_specs import PLACE_PROPERTIES
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

RESULT_NOTE = ("Report these computed values as they are (never round them into different facts or add numbers of "
               "your own); state the method / precision notes and where the place comes from.")


def _agent():
    from engine.domains.science.astronomy.agent import AGENT
    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies
    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _format(operation: str, answer: dict, place, max_chars: int) -> tuple[str, list[Path]]:
    """The helper's answer as the text the model reads, and the files it created."""
    lines = [f"astro {operation} — computed by CarlEgid with astropy ({answer.get('ephemeris') or 'builtin ephemeris'})."]
    if place is not None and place.data:
        data = place.data
        lines.append(f"Place: {data.get('name') or 'observer'} (lat {data['latitude']:.4f}, lon {data['longitude']:.4f}, "
                     f"{data.get('timezone') or 'UTC'}) from {place.source}.")
    lines.append("Result: " + json.dumps(answer.get("result"), ensure_ascii=False, separators=(", ", ": ")))
    files = [Path(f) for f in answer.get("files") or []]
    if files:
        lines.append("Created:\n" + "\n".join(f"- {f}" for f in files))
    notes = list(answer.get("notes") or []) + list(getattr(place, "notes", []) or [])
    if notes:
        lines.append("Method / precision notes:\n" + "\n".join(f"- {n}" for n in notes))
    lines.append(RESULT_NOTE)
    return truncate("\n".join(lines), max_chars), files


def _failure(answer: dict, context: ToolContext) -> ToolResult:
    if answer.get("missing"):
        from engine.domains.framework import dependencies
        agent = _agent()
        module = str(answer["missing"]).split(".")[0]
        dep = next((d for d in agent.dependencies if d.target == module), None)
        if dep is not None:
            return ToolResult.failure(dependencies.missing_message(dep))
        services: SettingsView = context.services
        python = services.settings.agent.python_executable
        return ToolResult.failure(f"{module} is not installed in the agent's Python environment ({python}). Ask the "
                                  "user to install it there; do not install it yourself.")
    return ToolResult.failure(f"not computed: {answer.get('error') or 'unknown error'}"
                              + ("\nNotes: " + "; ".join(answer["notes"]) if answer.get("notes") else ""))


async def compute(context: ToolContext, operation: str, args: dict, arguments: dict, needs_place: bool = False,
                  timeout_s: float | None = None) -> ToolResult:
    """Resolves the place, runs the helper and formats the answer (shared by every tool of the agent)."""
    from engine.domains.science.astronomy import AstronomyError, resolve_place, run_helper

    place = resolve_place(arguments, context.services)
    if needs_place and place.data is None:
        return ToolResult.failure("; ".join(place.notes) or "no place")
    await context.status(msg("Astronomy: computing {operation}", operation=operation.replace("_", " ")))
    try:
        answer = await run_helper(context, operation, args, place.data, timeout_s)
    except AstronomyError as exc:
        return ToolResult.failure(str(exc))
    if not answer.get("ok"):
        return _failure(answer, context)
    services: SettingsView = context.services
    text, files = _format(operation, answer, place, services.settings.agent.max_tool_output_chars)
    return ToolResult(text, files=files)


class AstroSkyTodayTool(DomainTool):
    """Main-loop tool (keyword-only): the simple daily reads stay available without delegating to the agent."""
    name = "astro_sky_today"
    group = "science"
    read_only = True
    description = ("Today's (or a date's) sunrise, sunset, solar noon, day length, twilights and the Moon's phase, "
                   "illumination, age, next phases and rise / set, computed by CarlEgid's code with astropy "
                   "(sandboxed, offline), at the given coordinates, else the home place of Settings, else the "
                   "approximate IP-based place (the Moon only when no place is known). More astronomy: the "
                   "Astronomy agent (astro_compute).")
    input_schema = {"type": "object", "properties": {"date": {"type": "string", "description": "Date YYYY-MM-DD "
                                                                                              "(local); today when "
                                                                                              "absent"},
                                                   **PLACE_PROPERTIES}, "required": []}
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        problem = _require(context, ["astropy", "numpy"])
        if problem:
            return ToolResult.failure(problem)
        return await compute(context, "today", {"date": arguments.get("date") or ""}, arguments)
