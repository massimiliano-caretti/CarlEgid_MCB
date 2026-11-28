"""
The model-facing definitions of the Travel & Shopping tools (engine/domains/everyday/travel/tools/): descriptions,
input schemas, operation catalogues (engine/tools/framework/operations.py; the tools are FLAT: each action's
arguments are first-level properties, the spec names the ones that action needs) and annotations. Every statement
here is checked against the code of tools.py and of the modules it calls (trips, gtfs, documents, prices).
"""

from __future__ import annotations

from engine.domains.everyday.travel.documents import ACTIVITIES, RULES
from engine.domains.everyday.travel.trips import SEGMENT_KINDS
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

DATE = {"type": "string", "format": "date"}


def _object(properties: dict | None = None, required: tuple[str, ...] = ()) -> dict:
    schema: dict = {"type": "object", "properties": dict(properties or {})}
    if required:
        schema["required"] = list(required)
    return schema


# --------------------------------------------------------------------------- travel_read
READ_DESCRIPTION = (
    "Reads one ticket or booking file offline and lists what it holds: Wallet pass .pkpass (fields, barcodes), "
    "booking e-mail .eml (schema.org reservations, text hints, attachments), PDF ticket (text hints + barcodes), "
    "picture of a ticket (barcodes decoded with zxing-cpp or zbarimg when installed; availability: see doctor), "
    ".ics calendar. IATA boarding-pass barcodes are parsed field by field (PNR, flight, date, seat). Text hints are "
    "pattern matches to check against the text. Use travel_trip import to add the segments found to a trip; GTFS "
    "feeds go to travel_transit. Reads only (files up to the setting travel.max_file_mb).")
READ_SCHEMA = _object({"path": {"type": "string", "description": "The file: .pkpass, .eml, .pdf, .ics / .ical, or a "
                                                                  "picture (.png, .jpg, .webp, .bmp, .gif, .tif)"}},
                      ("path",))
READ_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

# --------------------------------------------------------------------------- travel_trip
SEGMENT = _object({
    "kind": {"type": "string", "description": f"One of {', '.join(SEGMENT_KINDS)}; any other value is stored as "
                                              "'other'"},
    "title": {"type": "string", "description": "What it is, e.g. 'Flight AZ610'"},
    "start": {"type": "string", "description": "Start, ISO date or date-time (YYYY-MM-DD[THH:MM])"},
    "end": {"type": "string", "description": "End, ISO date or date-time"},
    "origin": {"type": "string", "description": "Departure place / station / airport"},
    "destination": {"type": "string", "description": "Arrival place / station / airport"},
    "place": {"type": "string", "description": "Address or venue (hotels, events)"},
    "reference": {"type": "string", "description": "Booking reference / PNR"},
    "seat": {"type": "string", "description": "Seat"},
    "provider": {"type": "string", "description": "Carrier, hotel or organiser"},
    "passenger": {"type": "string", "description": "Traveller name"},
    "status": {"type": "string", "description": "Booking status as written by the user"},
    "timezone": {"type": "string", "description": "IANA time zone of the times, e.g. 'Europe/Rome'"},
    "notes": {"type": "string", "description": "Free notes"},
})
SEGMENT["description"] = "One booking: needs at least a title, a reference or a start; every value is stored as text"
NAME = {"type": "string", "description": "The trip's name (as listed by action=list)"}
TRIP_PROPERTIES = {
    "action": {"type": "string", "enum": ["list", "show", "create", "add", "import", "checklist", "export", "archive"],
               "description": "What to do (each action's arguments: find_tools 'travel_trip <action>')"},
    "name": NAME,
    "start": {**DATE, "description": "create: first day of the trip, YYYY-MM-DD (stored as given)"},
    "end": {**DATE, "description": "create: last day of the trip, YYYY-MM-DD (stored as given)"},
    "travellers": {"type": "array", "items": {"type": "string"}, "description": "create: the travellers' names"},
    "segments": {"type": "array", "items": SEGMENT, "description": "add: the bookings to add (a segment with the "
                 "same kind + reference + start as one already there is skipped)"},
    "paths": {"type": "array", "items": {"type": "string"}, "description": "import: ticket / booking files "
              "(.pkpass, .eml, .pdf, .ics, pictures), read as travel_read does"},
    "items": {"type": "array", "items": {"type": "string"}, "description": "checklist: items to add (open)"},
    "done": {"type": "array", "items": {"type": "string"}, "description": "checklist: items to mark done (added "
             "when missing)"},
    "format": {"type": "string", "enum": ["ics", "md", "pkpass"], "default": "ics",
               "description": "export: ics (calendar events of the dated segments), md (the trip as text), pkpass "
                              "(one segment as an UNSIGNED pass)"},
    "segment": {"type": "integer", "minimum": 1, "description": "export format=pkpass: the segment's number as shown "
                                                                "by action=show (from 1)"},
}
TRIP_OPERATIONS = {
    "list": OperationSpec("The active trips with dates and number of segments"),
    "show": OperationSpec("One trip: segments, travellers, checklist", _object({"name": NAME}, ("name",))),
    "create": OperationSpec("A new, empty trip (the name must be new)", _object(
        {key: TRIP_PROPERTIES[key] for key in ("name", "start", "end", "travellers")}, ("name",))),
    "add": OperationSpec("Add bookings to a trip (duplicates skipped, sorted by start)", _object(
        {"name": NAME, "segments": TRIP_PROPERTIES["segments"]}, ("name",))),
    "import": OperationSpec("Read ticket / booking files and add the segments found in them", _object(
        {"name": NAME, "paths": TRIP_PROPERTIES["paths"]}, ("name",))),
    "checklist": OperationSpec("Add items to the trip's checklist and mark items done", _object(
        {key: TRIP_PROPERTIES[key] for key in ("name", "items", "done")}, ("name",))),
    "export": OperationSpec("Write the trip as a NEW file in the chat's outputs folder", _object(
        {key: TRIP_PROPERTIES[key] for key in ("name", "format", "segment")}, ("name",))),
    "archive": OperationSpec("Hide a trip from the list (the file is kept)", _object({"name": NAME}, ("name",))),
}
TRIP_DESCRIPTION = (
    "The user's trips, kept in CarlEgid's travel store on this computer: list, show, create, add bookings "
    "(segments), import tickets / e-mails / passes / calendars, keep a checklist, export, archive. Export writes a "
    "NEW file in the chat's outputs folder: .ics (importable by calendars), .md, or .pkpass for one segment "
    "(unsigned: Apple Wallet rejects it; its QR holds the booking reference, not the carrier's ticket code). "
    "Nothing is deleted: archive only hides a trip. To read a single file without saving it: travel_read. Offline.")
TRIP_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

# --------------------------------------------------------------------------- travel_transit
FEED = {"type": "string", "description": "Path of the GTFS .zip; omitted: the first feed of the setting "
                                         "travel.gtfs_feeds"}
WHEN = {
    "date": {**DATE, "description": "Service day, YYYY-MM-DD; omitted: today"},
    "time": {"type": "string", "description": "Earliest time, HH:MM (24 h, the feed's local time); omitted: now"},
}
COUNT = {"type": "integer", "default": 3, "description": "journey: alternatives wanted (1-10); departures: rows "
                                                         "shown, never fewer than 10, at most 30"}
TRANSIT_PROPERTIES = {
    "action": {"type": "string", "enum": ["stops", "departures", "journey"],
               "description": "What to do (each action's arguments: find_tools 'travel_transit <action>')"},
    "feed": FEED,
    "query": {"type": "string", "description": "stops: words of the stop name (accents and case ignored); also "
                                               "used by departures when stop is missing"},
    "stop": {"type": "string", "description": "departures: stop name words or a stop id (its station's platforms "
                                              "included)"},
    "origin": {"type": "string", "description": "journey: origin stop name words or stop id"},
    "destination": {"type": "string", "description": "journey: destination stop name words or stop id"},
    **WHEN,
    "count": COUNT,
    "min_transfer_min": {"type": "number", "minimum": 0, "description": "journey: shortest change between two "
                         "vehicles at the same station, minutes; omitted: the setting travel.min_transfer_minutes"},
}
TRANSIT_OPERATIONS = {
    "stops": OperationSpec("Stops whose name holds every word of the query (at most 15)", _object(
        {"feed": FEED, "query": TRANSIT_PROPERTIES["query"], **WHEN})),
    "departures": OperationSpec("The next departures from a stop after a time", _object(
        {"feed": FEED, "stop": TRANSIT_PROPERTIES["stop"], **WHEN, "count": COUNT})),
    "journey": OperationSpec("Earliest arrivals from origin to destination with transfers (Connection Scan "
                             "Algorithm over the day's connections)", _object(
        {key: TRANSIT_PROPERTIES[key] for key in ("feed", "origin", "destination", "date", "time", "count",
                                                  "min_transfer_min")}, ("origin", "destination"))),
}
TRANSIT_DESCRIPTION = (
    "Public-transport timetables from a GTFS .zip feed, computed offline by CarlEgid's code: stop search, next "
    "departures from a stop, journeys with transfers (earliest arrivals; Connection Scan Algorithm). Every time comes "
    "from the feed, in the feed's local time; trips running past midnight from the day before are included. Needs a "
    "GTFS feed file (argument feed, or the setting travel.gtfs_feeds): the transport company's open-data page "
    "usually offers it. No live delays. Reads only.")
TRANSIT_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

# --------------------------------------------------------------------------- travel_documents
PASSPORT = {
    "expiry": {**DATE, "description": "Passport expiry date, YYYY-MM-DD"},
    "entry": {**DATE, "description": "Date of entry into the country, YYYY-MM-DD"},
    "departure": {**DATE, "description": "Date of leaving the country, YYYY-MM-DD; omitted: the entry date"},
    "rule": {"type": "string", "enum": [*RULES, "custom"], "default": "schengen",
             "description": "The entry rule read on the destination's OFFICIAL page: schengen (3 months after "
                            "departure, issued within 10 years), six_months_entry, six_months_departure, "
                            "three_months_departure, duration_of_stay, or custom (months + anchor)"},
    "months": {"type": "integer", "minimum": 0, "description": "rule=custom: months of validity required"},
    "anchor": {"type": "string", "enum": ["entry", "departure"], "description": "rule=custom: the date the months "
                                                                             "count from"},
    "issued": {**DATE, "description": "Issue date, YYYY-MM-DD (the schengen rule checks it)"},
}
PACKING = {
    "days": {"type": "integer", "minimum": 1, "description": "Length of the trip, days"},
    "min_temp_c": {"type": "number", "description": "Lowest forecast temperature, °C (under 15 / under 5 add warm "
                                                    "layers)"},
    "max_temp_c": {"type": "number", "description": "Highest forecast temperature, °C (25 or more adds summer "
                                                    "clothes)"},
    "rain_days": {"type": "integer", "default": 0, "description": "Rainy days forecast (0 or less: no rain items)"},
    "activities": {"type": "array", "items": {"type": "string"},
                   "description": f"Known: {', '.join(ACTIVITIES)}; others are reported, not listed"},
    "luggage": {"type": "string", "default": "checked",
                "description": "checked or carry_on (also 'carry-on', 'hand'): carry_on adds the hand-luggage rules "
                               "(flights only); any other value counts as checked"},
    "laundry": {"type": "boolean", "default": False, "description": "Laundry available: clothes for at most 7 days"},
    "abroad": {"type": "boolean", "default": True, "description": "Abroad: plug adapter, visa and copies of documents"},
    "flight": {"type": "boolean", "default": True, "description": "Travelling by plane: cabin-bag items"},
    "car_rental": {"type": "boolean", "default": False, "description": "Renting a car: driving licence items"},
    "eu_trip": {"type": "boolean", "default": False, "description": "Within the EU: the European Health Insurance "
                                                                     "Card"},
}
DOCUMENTS_PROPERTIES = {
    "action": {"type": "string", "enum": ["passport", "sources", "packing"],
               "description": "What to do (each action's arguments: find_tools 'travel_documents <action>')"},
    **PASSPORT, **PACKING,
}
DOCUMENTS_OPERATIONS = {
    "passport": OperationSpec("Whether a passport is valid long enough for an entry rule: the date it must be valid "
                              "until and the margin in days", _object(PASSPORT, ("expiry", "entry"))),
    "sources": OperationSpec("The official pages of travel authorisations and travel advice (links)"),
    "packing": OperationSpec("A packing list with quantities from days, forecast and activities",
                             _object(PACKING, ("days",))),
}
DOCUMENTS_DESCRIPTION = (
    "Travel documents computed offline by CarlEgid's code: passport validity against an entry rule (date it must "
    "be valid until, margin in days, issue-date limit for Schengen), the list of official pages for travel "
    "authorisations and advice (ETIAS, EES, ESTA, UK ETA, Canada eTA, Australia ETA, NZeTA, Viaggiare Sicuri...), "
    "and a rule-based packing list with quantities. The rules are built-in templates: the rule that applies must "
    "come from the destination's official page, which this tool does not read. Reads and writes nothing.")
DOCUMENTS_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

# --------------------------------------------------------------------------- travel_prices
AMOUNT = {"type": "string", "description": "Amount as written, e.g. '12,99' or '€1,234.56' (numbers accepted)"}
OFFER = _object({
    "name": {"type": "string", "description": "Label of the offer; omitted: the site or the host of the url"},
    "url": {"type": "string", "description": "Page the price was read on (checked against the browser's log)"},
    "site": {"type": "string", "description": "Site, when the exact page is not known"},
    "price": AMOUNT,
    "currency": {"type": "string", "description": "ISO code or symbol (EUR, €, USD...)"},
    "shipping": {**AMOUNT, "description": "Shipping cost, added to the total"},
    "fees": {**AMOUNT, "description": "Other fees, added to the total"},
    "quantity": {**AMOUNT, "description": "Quantity in the offer (> 0): gives a unit price"},
    "unit": {"type": "string", "default": "unit", "description": "Unit of the quantity, e.g. 'kg'"},
}, ("price",))
PRICES_PROPERTIES = {
    "action": {"type": "string", "enum": ["pages", "compare"],
               "description": "pages: the browser's pages of this chat with the prices written on them; compare: "
                              "rank offers"},
    "offers": {"type": "array", "items": OFFER, "description": "compare: the offers"},
}
PRICES_OPERATIONS = {
    "pages": OperationSpec("The last 15 pages the browser showed in this chat, with time and the prices written "
                           "on them"),
    "compare": OperationSpec("Offers ranked by total (or unit price when every offer has a quantity) per currency, "
                             "each CONFIRMED or NOT against the page shown", _object(
                                 {"offers": PRICES_PROPERTIES["offers"]}, ("offers",))),
}
PRICES_DESCRIPTION = (
    "Checks prices against the pages this agent's browser really showed in this chat (each page is logged with its "
    "time): pages lists them with the prices written on them; compare ranks offers by total (price + shipping + "
    "fees, or unit price) per currency, never converting currencies, and marks each offer CONFIRMED only when its "
    "amount is written on the latest page shown for its url / site. Open the pages with the browser first. No "
    "network access of its own; reads and writes nothing.")
PRICES_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

# --------------------------------------------------------------------------- travel_watch
WATCH_ID = {"type": "integer", "description": "The watch's number (action=list)"}
WATCH_PROPERTIES = {
    "action": {"type": "string", "enum": ["list", "add", "record", "archive"],
               "description": "What to do (each action's arguments: find_tools 'travel_watch <action>')"},
    "id": WATCH_ID,
    "label": {"type": "string", "description": "add: what is watched; omitted: the url"},
    "url": {"type": "string", "format": "uri", "description": "add: the product page, http(s)"},
    "target": {"type": "string", "description": "add: the price wanted (amount as text)"},
    "price": {"type": "string", "description": "record: the price written on the page, as text (numbers accepted)"},
    "currency": {"type": "string", "description": "add / record: ISO code or symbol; record omitted: the watch's"},
}
WATCH_OPERATIONS = {
    "list": OperationSpec("The active watches with their last recorded price"),
    "add": OperationSpec("A new watch", _object(
        {key: WATCH_PROPERTIES[key] for key in ("label", "url", "target", "currency")}, ("url",))),
    "record": OperationSpec("Save a price read on the watch's page (only when written on the page the browser "
                            "showed in this chat) and report the history", _object(
        {key: WATCH_PROPERTIES[key] for key in ("id", "price", "currency")}, ("id", "price"))),
    "archive": OperationSpec("Hide a watch from the list (kept)", _object({"id": WATCH_ID}, ("id",))),
}
WATCH_DESCRIPTION = (
    "Price watches kept in CarlEgid's travel store on this computer: list, add (product page + target price), "
    "record a price and get the history (lowest, highest, change since the first, target reached), archive "
    "(hidden, kept). record saves the price ONLY when it is written on the watch's page as this agent's browser "
    "showed it in this chat: open the page first. The tool itself opens no page; for periodic checks propose a "
    "schedule_task that opens the page and records the price.")
WATCH_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
