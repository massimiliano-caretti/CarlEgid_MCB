"""
The history agent's main-loop tools (history.md `main_tools`, I217 M2 g): history_calendar and history_value, and
the helpers the history tools share (engine/domains/humanities/history/tools.py imports them from here). Kept apart
so that creating the main-loop tools at startup imports this module only; the calendar arithmetic and the ISTAT
tables load when a tool runs.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from engine.domains.framework import dependencies
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.history.tool_schemas import CALENDAR_SCHEMA, OFFLINE_READ, VALUE_SCHEMA
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.core.service_views import SettingsView


def _agent():
    from engine.domains.humanities.history.agent import AGENT
    return AGENT


def history_settings(settings):
    from engine.core.settings import HistorySettings

    return getattr(settings, "history", None) or HistorySettings()


def data_folder(settings, configured: str, name: str) -> Path:
    """A configured folder, or <paths.data_dir>/history/<name>."""
    if str(configured or "").strip():
        return Path(str(configured)).expanduser()
    base = getattr(getattr(settings, "paths", None), "data_dir", None) or Path("data")
    return Path(base) / "history" / name


def _limit(context: ToolContext) -> int:
    services: SettingsView = context.services
    return services.settings.agent.max_tool_output_chars


# --------------------------------------------------------------------------- #
# Calendars
# --------------------------------------------------------------------------- #

class HistoryCalendarTool(DomainTool):
    name = "history_calendar"
    group = "science"
    read_only = True
    description = ("Converts a historical date between calendars, computed by CarlEgid's calendar arithmetic "
                   "(integer Julian Day Number arithmetic): julian, gregorian, jdn built in; hebrew, islamic, "
                   "french_republican, persian, coptic, mayan, indian_civil, armenian, bahai with convertdate when "
                   "installed (availability: see doctor). state tells which calendar was in force there (Gregorian "
                   "reform dates). Gives the weekday too. Offline.")
    input_schema = CALENDAR_SCHEMA
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.history import calendars

        targets = arguments.get("to") or None
        if isinstance(targets, str):
            targets = [t for t in re.split(r"[,\s]+", targets) if t]
        services: SettingsView = context.services
        try:
            result = calendars.convert(arguments.get("date"), str(arguments.get("from_calendar") or "gregorian"),
                                       targets, str(arguments.get("state") or ""))
        except calendars.CalendarError as exc:
            text = str(exc)
            if "convertdate" in text:
                text += "\n" + dependencies.require(_agent(), ["convertdate"], services.settings)
            return ToolResult.failure(text.strip())
        lines = [f"Julian Day Number {result['jdn']} ({result['weekday']})"]
        lines += [f"- {calendar}: {value}" for calendar, value in result["results"].items()]
        if result["in_force"]:
            lines.append(f"Calendar in force in {arguments.get('state')}: {result['in_force']}")
        if result["unavailable"]:
            problem = dependencies.require(_agent(), ["convertdate"], services.settings)
            lines += [f"- {calendar}: not computed ({reason})" for calendar, reason in result["unavailable"].items()]
            if problem:
                lines.append(problem)
        lines += [f"Note: {note}" for note in result["notes"]]
        lines.append("Computed by CarlEgid's calendar arithmetic (engine/history/calendars.py)"
                     + (" and convertdate." if any(c not in calendars.BUILTIN for c in result["results"]) else "."))
        return ToolResult("\n".join(lines))


# --------------------------------------------------------------------------- #
# Past values
# --------------------------------------------------------------------------- #

class HistoryValueTool(DomainTool):
    name = "history_value"
    group = "science"
    read_only = True
    description = ("Money of the past in today's money, computed by CarlEgid's code: method lira_euro (fixed rate "
                   "1936.27 ITL per EUR; a currency conversion, not a revaluation), istat (ISTAT revaluation "
                   "coefficients read from the official workbooks the user keeps in history.revaluation_dir), index "
                   "(amount x index_now / index_then). Offline. Never estimate a value yourself.")
    input_schema = VALUE_SCHEMA
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.history import values

        try:
            amount = float(arguments.get("amount"))
        except (TypeError, ValueError):
            return ToolResult.failure("amount must be a number")
        method = str(arguments.get("method") or "")
        if method == "lira_euro":
            if arguments.get("direction") == "to_lire":
                return ToolResult(f"{amount:,.2f} EUR = {values.euro_to_lire(amount):,.0f} ITL (fixed rate 1 EUR = "
                                  f"{values.LIRA_PER_EURO} ITL). This converts the currency only: it is not a "
                                  "revaluation for inflation.")
            return ToolResult(f"{amount:,.0f} ITL = {values.lire_to_euro(amount):,.2f} EUR (fixed rate 1 EUR = "
                              f"{values.LIRA_PER_EURO} ITL). This converts the currency only: for the purchasing "
                              "power of a past year use method 'istat'.")
        if method == "index":
            try:
                value = values.index_ratio(amount, float(arguments.get("index_then")), float(arguments.get("index_now")))
            except (TypeError, ValueError) as exc:
                return ToolResult.failure(f"give index_then and index_now ({exc})")
            return ToolResult(f"{amount:,.2f} x {arguments.get('index_now')} / {arguments.get('index_then')} = "
                              f"{value:,.2f} (same currency as the amount; cite the index used)")
        if method != "istat":
            return ToolResult.failure("method must be lira_euro, istat or index")
        if not arguments.get("from_year"):
            return ToolResult.failure("istat needs from_year")
        services: SettingsView = context.services
        settings = history_settings(services.settings)
        folder = data_folder(services.settings, settings.revaluation_dir, "istat")
        try:
            result = await asyncio.to_thread(self._revalue, folder, amount, arguments)
        except values.ValuesError as exc:
            return ToolResult.failure(str(exc))
        lines = [f"{amount:,.2f} of {result['from_year']} = {result['value']:,.2f} in the money of "
                 f"{result['to_year']} (ISTAT coefficient {result['coefficient']}; files: {', '.join(result['files'])})."]
        if result["notes"]:
            lines.append("Notes of the ISTAT tables (they state the currency of the result):")
            lines += [f"- {note}" for note in result["notes"]]
        lines.append("Source: Istat, Il valore della moneta in Italia (CC BY 4.0).")
        return ToolResult(truncate("\n".join(lines), _limit(context)))

    @staticmethod
    def _revalue(folder: Path, amount: float, arguments: dict) -> dict:
        from engine.domains.humanities.history import values

        table = values.read_folder(folder)
        return values.revalue(table, amount, int(arguments["from_year"]),
                              int(arguments["to_year"]) if arguments.get("to_year") else None)
