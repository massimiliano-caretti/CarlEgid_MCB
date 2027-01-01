"""The HAHistoryTool tool."""

from __future__ import annotations

import time

from engine.domains.everyday.homeassistant import analysis
from engine.domains.everyday.homeassistant.access import OWNER_ONLY, load_home
from engine.domains.everyday.homeassistant.client import HAError
from engine.domains.everyday.homeassistant.config import options
from engine.tools.framework.base import ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.homeassistant.tools.common import HATool, MAX_OUTPUT, STRING_LIST
from engine.core.service_views import SettingsView


def _time_window(arguments: dict, max_days: int, tz=None) -> tuple[float, float]:
    """A time without an offset is Home Assistant's own local time (`tz`), never UTC (one or two hours off)."""
    end = time.time()
    if arguments.get("end"):
        end = analysis.parse_time(arguments["end"], tz)
    if arguments.get("start"):
        start = analysis.parse_time(arguments["start"], tz)
    else:
        start = end - float(arguments.get("days") or 1) * 86400
    if start >= end:
        raise ValueError("the start must be before the end")
    if end - start > max_days * 86400 + 1:
        raise ValueError(f"at most {max_days} days per question (homeassistant.history_max_days)")
    return start, end


# --------------------------------------------------------------------------- #
# History, logbook, statistics, energy
# --------------------------------------------------------------------------- #

class HAHistoryTool(HATool):
    name = "ha_history"
    read_only = True
    description = ("Home Assistant history read from the server and summarised by CarlEgid's code: kind=states (time "
                   "on / heating per day, numeric means; up to 20 entities), logbook, statistics (long-term "
                   "statistics per 5minute / hour / day / week / month), energy (the energy dashboard's sources). "
                   "Writes NEW PNG charts (unless chart=false) and a CSV (csv=true) in the chat's outputs folder. "
                   "At most homeassistant.history_max_days per question. Current states: ha_state.")
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
    input_schema = {"type": "object", "properties": {
        "kind": {"type": "string", "enum": ["states", "logbook", "statistics", "energy"], "default": "states",
                 "description": "What to read"},
        "names": {**STRING_LIST, "description": "Device names or entity ids"},
        "area": {"type": "string", "description": "Only the entities of this area"},
        "domain": {"type": "string", "description": "Only this domain (sensor, climate, light...)"},
        "days": {"type": "number", "default": 1, "description": "Length of the period ending at end (or now), days"},
        "start": {"type": "string", "format": "date-time", "description": "Start, ISO time (instead of days)"},
        "end": {"type": "string", "format": "date-time", "description": "End, ISO time; omitted: now"},
        "period": {"type": "string", "enum": list(analysis.PERIODS),
                   "description": "statistics / energy: the period of the rows; omitted: day for more than 2 days, "
                                  "else hour"},
        "chart": {"type": "boolean", "default": True, "description": "Write PNG charts"},
        "csv": {"type": "boolean", "default": False, "description": "Write the rows as CSV"}}, "required": []}

    async def act(self, client, session, arguments, context):
        services: SettingsView = context.services
        settings = options(services.settings)
        kind = str(arguments.get("kind") or "states")
        if kind == "energy" and session.access is not None:
            return ToolResult.failure(OWNER_ONLY)
        info = await client.config() if session.access is None else {}
        tz = analysis.zone(info.get("time_zone"))
        start, end = _time_window(arguments, int(settings.history_max_days or 92), tz)
        home = await load_home(client, session.access)
        names = [str(n) for n in arguments.get("names") or [] if str(n).strip()]
        entities = []
        if names or arguments.get("area") or arguments.get("domain"):
            entities, problems = home.resolve_many(names, str(arguments.get("domain") or ""),
                                                   str(arguments.get("area") or ""))
            if problems:
                return ToolResult.failure("; ".join(problems) + ". Ask the user which device they mean.")
            if not names and not entities and arguments.get("domain"):
                entities = [e for e in home.entities.values() if e.domain == arguments["domain"]]
        outputs = context.workspace / "outputs"
        header = f"Period: {analysis.iso(start)[:16]} -> {analysis.iso(end)[:16]} UTC"
        if kind == "logbook":
            return await self._logbook(client, entities, start, end, header, session.access)
        if kind in ("statistics", "energy"):
            return await self._statistics(client, kind, entities, start, end, tz, header, arguments, outputs)
        if not entities:
            return ToolResult.failure("name the entities (or an area / domain) whose history you want")
        ids = [e.entity_id for e in entities[:20]]
        climate = [i for i in ids if i.startswith("climate.")]
        series = await client.history(analysis.iso(start), analysis.iso(end), [i for i in ids if i not in climate])
        if climate:
            series = list(series or []) + list(await client.history(analysis.iso(start), analysis.iso(end), climate,
                                                                    attributes=True) or [])
        by_id = {}
        for items in series or []:
            if items:
                entity_id = str(items[0].get("entity_id") or "")
                by_id[entity_id] = [{**item, "entity_id": entity_id} for item in items]
        lines, files_made, numeric, rows = [header], [], {}, []
        for entity_id in ids:
            summary = analysis.summarize_history(entity_id, by_id.get(entity_id, []), start, end, tz)
            summary.unit = summary.unit or home.entities[entity_id].unit
            lines += analysis.history_lines(summary) if by_id.get(entity_id) else [f"{entity_id}: no history in the period"]
            if summary.points and summary.numeric:
                numeric[entity_id] = summary.points
            if arguments.get("chart", True) and summary.active_by_day and not summary.numeric:
                days = sorted(summary.active_by_day)
                target = analysis.new_path(outputs, f"ha_{entity_id.replace('.', '_')}_per_day", ".png")
                files_made.append(analysis.bar_chart(days, [summary.active_by_day[d] / 3600 for d in days], "hours",
                                                     target, f"{entity_id}: active hours per day"))
            rows += [{"entity_id": entity_id, "state": item.get("state"), "last_changed": item.get("last_changed")}
                     for item in by_id.get(entity_id, [])]
        if arguments.get("chart", True) and numeric:
            target = analysis.new_path(outputs, "ha_history", ".png")
            files_made.append(analysis.line_chart(numeric, {i: home.entities[i].unit for i in numeric}, target,
                                                  "Home Assistant history"))
        if arguments.get("csv") and rows:
            files_made.append(analysis.write_csv(rows, analysis.new_path(outputs, "ha_history", ".csv")))
        lines += [f"File: {path}" for path in files_made]
        return ToolResult(truncate("\n".join(lines), MAX_OUTPUT), files=files_made)

    async def _logbook(self, client, entities, start, end, header, access):
        ids = [e.entity_id for e in entities[:10]]
        if not ids and access is not None:
            return ToolResult.failure("name the entities of your areas")
        events = []
        for entity_id in ids or [""]:
            events += await client.logbook(analysis.iso(start), analysis.iso(end), entity_id) or []
        events.sort(key=lambda e: str(e.get("when")))
        lines = [header, f"{len(events)} logbook entries"]
        lines += [f"{str(e.get('when'))[:19]} {e.get('name', '')} {e.get('message') or e.get('state') or ''}"
                  f" ({e.get('entity_id', '')})" for e in events[-200:]]
        return ToolResult(truncate("\n".join(lines), MAX_OUTPUT))

    async def _statistics(self, client, kind, entities, start, end, tz, header, arguments, outputs):
        period = str(arguments.get("period") or ("day" if end - start > 2 * 86400 else "hour"))
        if period not in analysis.PERIODS:
            raise ValueError(f"period must be one of {', '.join(analysis.PERIODS)}")
        async with client.ws() as ws:
            prefs = await ws.call("energy/get_prefs") if kind == "energy" else {}
            sources = analysis.energy_sources(prefs) if kind == "energy" else []
            ids = [statistic for _, statistic in sources] if kind == "energy" else [e.entity_id for e in entities]
            if not ids:
                return ToolResult.failure("no statistics to read: " + (
                    "the energy dashboard has no sources configured" if kind == "energy" else "name the sensors"))
            stats = await ws.call("recorder/statistics_during_period", start_time=analysis.iso(start),
                                  end_time=analysis.iso(end), statistic_ids=ids, period=period,
                                  types=["mean", "min", "max", "change", "sum"],
                                  units={"energy": "kWh", "volume": "m³"})   # Wh + kWh never summed raw
            try:
                meta = await ws.call("recorder/get_statistics_metadata", statistic_ids=ids)
            except HAError:
                meta = []
        units = {m.get("statistic_id"): str(m.get("statistics_unit_of_measurement") or m.get("unit_of_measurement")
                                            or "") for m in meta or []}
        converted = {"wh": "kWh", "kwh": "kWh", "mwh": "kWh", "gwh": "kWh", "l": "m³", "m³": "m³", "ft³": "m³",
                     "ccf": "m³", "gal": "m³"}           # the units asked of the call above
        units = {key: converted.get(unit.lower(), unit) for key, unit in units.items()}
        rows = analysis.statistics_rows(stats or {}, tz)
        totals = analysis.statistics_totals(rows)
        lines = [header, f"Statistics per {period}, computed from Home Assistant's long-term statistics:"]
        for statistic_id in ids:
            total = totals.get(statistic_id)
            if not total:
                lines.append(f"{statistic_id}: no statistics in the period")
                continue
            unit = units.get(statistic_id, "")
            parts = [f"{key} {total[key]:.3f}" for key in ("change", "mean", "min", "max") if key in total]
            lines.append(f"{statistic_id} ({unit}): {total['periods']} periods, " + ", ".join(parts))
        if kind == "energy":
            lines.append("Energy dashboard:")
            lines += analysis.energy_report(prefs, totals, units)
        files_made = []
        if arguments.get("chart", True) and rows:
            first = ids[0]
            mine = [r for r in rows if r["statistic_id"] == first]
            key = "change" if any(r.get("change") is not None for r in mine) else "mean"
            values = [(r["start"][:16 if period in ("hour", "5minute") else 10], r.get(key)) for r in mine
                      if r.get(key) is not None]
            if values:
                target = analysis.new_path(outputs, f"ha_{kind}_{first.replace('.', '_')}", ".png")
                files_made.append(analysis.bar_chart([v[0] for v in values], [v[1] for v in values],
                                                     units.get(first, ""), target, f"{first}: {key} per {period}"))
        if arguments.get("csv") and rows:
            files_made.append(analysis.write_csv(rows, analysis.new_path(outputs, f"ha_{kind}", ".csv")))
        lines += [f"File: {path}" for path in files_made]
        return ToolResult(truncate("\n".join(lines), MAX_OUTPUT), files=files_made)
