"""The TravelTransitTool tool."""

from __future__ import annotations

import re
from datetime import date, datetime, time
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish
from engine.domains.everyday.travel import gtfs
from engine.domains.everyday.travel.tool_schemas import (
    TRANSIT_ANNOTATIONS, TRANSIT_DESCRIPTION, TRANSIT_OPERATIONS, TRANSIT_PROPERTIES)

from engine.domains.everyday.travel.tools.common import _TravelTool, _checked_file, _date, travel_settings
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Public transport (GTFS)
# --------------------------------------------------------------------------- #

class TravelTransitTool(_TravelTool):
    name = "travel_transit"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("feed",)
    description = TRANSIT_DESCRIPTION
    input_schema = {"type": "object", "properties": TRANSIT_PROPERTIES, "required": ["action"]}
    operation_key = "action"
    operations = TRANSIT_OPERATIONS
    annotations = TRANSIT_ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        return msg("Travel: public transport timetable ({action})", action=str(arguments.get("action") or ""))

    def _feed_path(self, a: dict, context: ToolContext) -> Path:
        targets = self.target_paths(a, context) if a.get("feed") else []
        if targets:
            return targets[0]
        services: SettingsView = context.services
        feeds = list(travel_settings(services.settings).gtfs_feeds or [])
        if not feeds:
            raise ValueError("no GTFS feed given and none configured (setting travel.gtfs_feeds): ask the user for "
                             "the transport company's GTFS .zip (usually on its open-data page or transit.land)")
        return Path(str(feeds[0])).expanduser()

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        import asyncio

        services: SettingsView = context.services
        settings = travel_settings(services.settings)
        path = _checked_file(self._feed_path(a, context), context, gtfs.MAX_FEED_BYTES / (1024 * 1024))
        day = _date(a.get("date"), "date") if a.get("date") else date.today()
        # another day without a time: from its start (never from the current clock); "8:00" is 08:00
        clock = str(a.get("time") or "").strip() or (datetime.now().strftime("%H:%M") if day == date.today()
                                                     else "00:00")
        if re.fullmatch(r"\d(?::\d{2})?", clock):
            clock = f"0{clock}"
        try:
            moment = time.fromisoformat(clock if len(clock) > 2 else f"{clock}:00")
        except ValueError as exc:
            raise ValueError(f"time must be HH:MM, not {clock!r}") from exc
        after = moment.hour * 3600 + moment.minute * 60
        await context.status(msg("Reading the timetable {feed}", feed=path.name))
        feed = await asyncio.to_thread(gtfs.load, path, day)
        head = (f"Feed {path.name} ({', '.join(a for a in feed.agencies if a) or 'agency not named'}; times in "
                f"{feed.timezone or 'the feed local time'}), service day {day.isoformat()}.")
        notes = ("\n" + "\n".join(feed.notes)) if feed.notes else ""
        count = max(1, min(int(a.get("count") or 3), 30))
        if action == "stops":
            rows = gtfs.find_stops(feed, str(a.get("query") or a.get("stop") or ""))
            body = "\n".join(f"- {stop['name']} (id {stop_id})" for stop_id, stop in rows) or "No stop matches."
            return finish(context, f"{head}\n{body}{notes}")
        if action == "departures":
            rows = gtfs.departures(feed, str(a.get("stop") or a.get("query") or ""), after, max(count, 10))
            body = "\n".join(f"- {r['clock']} {r['line']} from {r['stop']} (to {r['last_stop']})" for r in rows)
            return finish(context, f"{head}\nDepartures after {clock}:\n{body or 'none on this day.'}{notes}")
        if action == "journey":
            minutes = a.get("min_transfer_min")
            transfer = float(minutes) if minutes not in (None, "") else float(settings.min_transfer_minutes)
            found, info = await asyncio.to_thread(gtfs.journeys, feed, str(a.get("origin") or ""),
                                                  str(a.get("destination") or ""), after, count, int(transfer * 60))
            if not info["origins"] or not info["destinations"]:
                missing = "origin" if not info["origins"] else "destination"
                return finish(context, f"{head}\nNo stop matches the {missing}: list them with action=stops.")
            lines = [head, f"From {', '.join(info['origins'][:5])} to {', '.join(info['destinations'][:5])} after "
                           f"{clock} (changes need at least {transfer:g} min):"]
            for number, journey in enumerate(found, 1):
                lines.append(f"{number}. {journey['departure']} → {journey['arrival']} ({journey['duration_min']} "
                             f"min, {journey['transfers']} change(s))")
                lines += [f"   {leg['departure']} {leg['from']} → {leg['arrival']} {leg['to']} — {leg['line']}"
                          for leg in journey["legs"]]
            if not found:
                lines.append("No journey found on this day after that time.")
            return finish(context, "\n".join(lines) + notes)
        raise ValueError("unknown action: stops, departures, journey")
