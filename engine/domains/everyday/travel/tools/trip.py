"""The TravelTripTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish
from engine.tools.media.subtitles import unique_output
from engine.domains.everyday.travel import pkpass
from engine.domains.everyday.travel.tool_schemas import (
    TRIP_ANNOTATIONS,
    TRIP_DESCRIPTION, TRIP_OPERATIONS, TRIP_PROPERTIES)
from engine.domains.everyday.travel.trips import TravelStore, describe_trip, slug, to_ics_events

from engine.domains.everyday.travel.tools.common import _TravelTool, _checked_file, _store, read_ticket, travel_settings
from engine.core.service_views import SettingsView


def _write_output(context: ToolContext, stem: str, suffix: str, content: str | bytes) -> Path:
    target = unique_output(context.workspace / "outputs", stem, suffix)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8")
    return target


# --------------------------------------------------------------------------- #
# Trips
# --------------------------------------------------------------------------- #

class TravelTripTool(_TravelTool):
    name = "travel_trip"
    path_scope = PATH_SCOPE_READ             # the imported files are only read: exports are NEW files in outputs
    path_arguments = ("paths",)
    reads_external_files = True
    description = TRIP_DESCRIPTION
    input_schema = {"type": "object", "properties": TRIP_PROPERTIES, "required": ["action"]}
    operation_key = "action"
    operations = TRIP_OPERATIONS
    annotations = TRIP_ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        return msg("Travel: trip {name} — {action}", name=str(arguments.get("name") or ""),
                   action=str(arguments.get("action") or ""))

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        store = _store(context)
        name = str(a.get("name") or "").strip()
        if action == "list":
            trips = store.trips()
            if not trips:
                return finish(context, "No trip saved yet.")
            return finish(context, "\n".join(f"- {t['name']} ({t.get('start') or '?'} → {t.get('end') or '?'}), "
                                              f"{len(t.get('segments') or [])} segments" for t in trips))
        if action == "create":
            trip = store.new_trip(name, str(a.get("start") or ""), str(a.get("end") or ""), a.get("travellers"))
            return finish(context, f"Trip created.\n{describe_trip(trip)}")
        trip = store.get_trip(name)
        if trip is None:
            raise ValueError(f"no trip named {name!r} (travel_trip list shows them; create makes a new one)")
        if action == "show":
            return finish(context, describe_trip(trip))
        if action == "add":
            trip, added, skipped = store.add_segments(name, list(a.get("segments") or []))
            return finish(context, f"{added} segment(s) added, {skipped} already there.\n{describe_trip(trip)}")
        if action == "import":
            return await self._import(store, name, a, context)
        if action == "checklist":
            trip = store.set_checklist(name, list(a.get("items") or []), list(a.get("done") or []))
            return finish(context, describe_trip(trip))
        if action == "export":
            return self._export(trip, a, context)
        if action == "archive":
            store.archive_trip(name)
            return finish(context, f"Trip {name!r} archived: kept on this computer, no longer listed.")
        raise ValueError("unknown action: list, show, create, add, import, checklist, export, archive")

    async def _import(self, store: TravelStore, name: str, a: dict, context: ToolContext) -> ToolResult:
        import asyncio

        services: SettingsView = context.services
        limit = travel_settings(services.settings).max_file_mb
        found, report = [], []
        for path in self.target_paths(a, context):
            try:
                _, segments = await asyncio.to_thread(read_ticket, _checked_file(path, context, limit))
            except (ValueError, FileNotFoundError, OSError) as exc:
                report.append(f"- {path.name}: not read ({exc})")
                continue
            except Exception as exc:                          # a damaged file never stops the others
                report.append(f"- {path.name}: not read ({type(exc).__name__}: {str(exc)[:200]})")
                continue
            report.append(f"- {path.name}: {len(segments)} segment(s)"
                          + ("" if segments else " (no structured booking: read it with travel_read and add the "
                                                 "segments yourself, checked against the text)"))
            found += [{**s, "source": s.get("source") or path.name} for s in segments
                      if s.get("title") or s.get("reference") or s.get("start")]
        trip, added, skipped = store.add_segments(name, found) if found else (store.get_trip(name), 0, 0)
        return finish(context, "\n".join(report) + f"\n{added} segment(s) added, {skipped} already there.\n"
                       + describe_trip(trip))

    def _export(self, trip: dict, a: dict, context: ToolContext) -> ToolResult:
        kind = str(a.get("format") or "ics")
        stem = f"trip_{slug(trip['name'])}"
        if kind == "md":
            target = _write_output(context, stem, ".md", describe_trip(trip) + "\n")
            return finish(context, f"Written {target}", [target])
        if kind == "ics":
            from engine.formats.pim.ics import write_calendar
            events = to_ics_events(trip)
            if not events:
                raise ValueError("no segment has a start date: nothing to put in a calendar")
            target = _write_output(context, stem, ".ics", write_calendar(events, name=trip["name"]))
            return finish(context, f"Written {target}: {len(events)} event(s). It can be imported in any calendar "
                                    "(or added one by one with calendar_add_event, which asks first).", [target])
        if kind == "pkpass":
            segments = trip.get("segments") or []
            index = int(a.get("segment") or 0)
            if not 1 <= index <= len(segments):
                raise ValueError(f"segment must be a number from 1 to {len(segments)}")
            segment = segments[index - 1]
            transit = {"flight": "air", "train": "train", "bus": "bus", "boat": "boat"}.get(segment["kind"], "")
            spec = {"kind": "boardingPass" if transit else ("eventTicket" if segment["kind"] == "event" else
                                                            "generic"),
                    "transit": transit or "generic", "description": segment.get("title") or segment["kind"],
                    "organization": segment.get("provider") or "CarlEgid",
                    "relevant_date": segment.get("start") or "",
                    "fields": {"primary": [{"key": "origin", "label": "From", "value": segment.get("origin")},
                                           {"key": "destination", "label": "To", "value": segment.get("destination")}]
                               if transit else [{"key": "title", "label": "", "value": segment.get("title")}],
                               "secondary": [{"key": key, "label": label, "value": segment[key]}
                                             for key, label in (("start", "Date"), ("seat", "Seat"),
                                                                ("reference", "Booking"), ("place", "Place"))
                                             if segment.get(key)]},
                    "barcode": {"message": segment.get("reference"), "format": "QR"} if segment.get("reference")
                    else None}
            target = _write_output(context, f"{stem}_{index}", ".pkpass", pkpass.write_pass(spec))
            return finish(context, f"Written {target} (UNSIGNED: Apple Wallet imports only passes signed by the "
                                    "issuer; other wallet apps and archives can read it). Its QR holds the booking "
                                    "reference, NOT the carrier's real ticket code.", [target])
        raise ValueError("format: ics, md or pkpass")
