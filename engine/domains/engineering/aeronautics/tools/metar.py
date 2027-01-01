"""The AeroMetarTool tool."""

from __future__ import annotations

import re


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.aeronautics.tools.common import _agent, _result, _settings


# --------------------------------------------------------------------------- #
# aero_metar (main loop)
# --------------------------------------------------------------------------- #

class AeroMetarTool(DomainTool):
    name = "aero_metar"
    group = "science"
    read_only = True
    description = ("Aviation weather decoded by CarlEgid's code: give text (a METAR / SPECI / TAF to decode, "
                   "offline) or stations (ICAO codes) to fetch the latest reports over the network from the public "
                   "NOAA Aviation Weather Center (through CarlEgid's online-access check). Not an official "
                   "briefing.")
    input_schema = {"type": "object", "properties": {
        "text": {"type": "string", "description": "METAR / SPECI / TAF text to decode (no network)"},
        "stations": {"type": "array", "items": {"type": "string"}, "maxItems": 20,
                     "description": "1-20 ICAO codes to fetch, e.g. ['LIRF', 'LIML'] (when text is absent)"},
        "kind": {"type": "string", "description": "Report type: 'taf', anything else metar", "default": "metar"},
        "hours": {"type": "integer", "description": "METAR history to fetch, hours (clamped to 1-48)",
                  "default": 2}}}
    annotations = ToolAnnotations(open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.aeronautics import AeroError, navigation

        kind = str(arguments.get("kind") or "metar").lower()
        text = str(arguments.get("text") or "").strip()
        notes: list[str] = []
        if not text:
            stations = [str(s).strip().upper() for s in arguments.get("stations") or [] if str(s).strip()]
            if not stations or not all(re.fullmatch(r"[A-Z][A-Z0-9]{3}", s) for s in stations) or len(stations) > 20:
                return ToolResult.failure("give text, or stations as 1-20 ICAO codes (e.g. LIRF)")
            text = await self._fetch(kind, stations, int(arguments.get("hours") or 2), context)
            if text.startswith("ERROR:"):
                return ToolResult.failure(text[6:].strip())
            notes.append("source: NOAA Aviation Weather Center (aviationweather.gov), public data; check the "
                         "official briefing before flying")
            if not text.strip():
                return ToolResult.failure("no report found for these stations")
        try:
            if kind == "taf":
                blocks = [b for b in re.split(r"\n(?=TAF\b)", text) if b.strip()] if text.count("TAF") > 1 else [text]
                data = [navigation.decode_taf(" ".join(b.split())) for b in blocks][:20]
            else:
                data = [navigation.decode_metar(line) for line in text.splitlines() if line.strip()][:60]
        except AeroError as exc:
            return ToolResult.failure(f"not decoded: {exc}")
        return _result(f"aviation weather ({kind})", data, [], notes=notes)

    async def _fetch(self, kind: str, stations: list[str], hours: int, context: ToolContext) -> str:
        from engine.domains.framework import online
        from engine.domains.science.astronomy import AstronomyError, fetch_text

        service = next(s for s in _agent().online if s.key == "aviation_weather")
        refusal = await online.ensure_online(context, service, f"{kind.upper()} of {', '.join(stations)}")
        if refusal:
            return "ERROR: " + refusal
        options = _settings(context)
        template = options.taf_url if kind == "taf" else options.metar_url
        url = template.format(ids=",".join(stations), hours=max(1, min(hours, 48)))
        try:
            return await fetch_text(url, max_bytes=int(options.max_online_kb) * 1024,
                                    user_agent="CarlEgid/1.0 (local assistant; aviation weather)")
        except (AstronomyError, OSError, ValueError) as exc:
            return f"ERROR: aviation weather not reached: {exc}"
        except Exception as exc:                                  # network errors of the HTTP client
            return f"ERROR: aviation weather not reached: {exc}"
