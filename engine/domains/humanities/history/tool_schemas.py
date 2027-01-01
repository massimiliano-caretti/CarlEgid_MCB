"""
Input schemas, action catalogues and annotations of the History tools (engine/domains/humanities/history/tools.py),
kept apart so the tool module stays small. Every default and limit here is the one tools.py applies.
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

OFFLINE_READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
OFFLINE_WRITE = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)


def _flat(operations: dict, default: str = "", shared: dict | None = None, required: tuple = ("action",)) -> dict:
    """A flat action tool: the action enum and every operation's properties (each spec names what it requires)."""
    properties: dict = {}
    for spec in operations.values():
        properties.update(spec.args.get("properties") or {})
    properties.update(shared or {})
    action = {"type": "string", "enum": list(operations), "description": "What to do (see the description)"}
    if default:
        action["default"] = default
    return {"type": "object", "properties": {"action": action, **properties}, "required": list(required)}


CALENDAR_NAMES = ("gregorian, julian, jdn (built in); hebrew, islamic, french_republican, persian, coptic, mayan, "
                  "indian_civil, armenian, bahai (with convertdate); Italian names and a few aliases accepted")
CALENDAR_SCHEMA = {"type": "object", "properties": {
    "date": {"anyOf": [
        {"type": "string"}, {"type": "number"}, {"type": "array", "items": {"type": "integer"}},
        {"type": "object", "properties": {"year": {"type": "integer", "description": "Year"},
                                          "month": {"type": "integer", "description": "Month 1-12"},
                                          "day": {"type": "integer", "description": "Day"},
                                          "bc": {"type": "boolean", "description": "Historical year BC"}}}],
        "description": "The date: '1582-10-04', '44-03-15 BC', '15/03/44 a.C.', '-43-03-15' (astronomical year), a "
                       "JDN, or the calendar's own numbers (e.g. [5784, 7, 1])"},
    "from_calendar": {"type": "string", "default": "gregorian", "description": "Calendar of date: " + CALENDAR_NAMES},
    "to": {"type": ["array", "string"], "items": {"type": "string"},
           "description": "Target calendars, same names (unset: gregorian, julian, jdn; one string may list several "
                          "separated by commas or spaces)"},
    "state": {"type": "string", "description": "Where (italy, papal_states, spain, portugal, poland, france, "
                                               "great_britain, russia, greece; Italian names accepted): tells which "
                                               "calendar was in force there on that day"}},
    "required": ["date"]}

VALUE_SCHEMA = {"type": "object", "properties": {
    "method": {"type": "string", "enum": ["lira_euro", "istat", "index"],
               "description": "lira_euro: currency conversion at 1936.27 ITL per EUR (not inflation); istat: ISTAT "
                              "revaluation coefficients from the official workbooks in history.revaluation_dir; "
                              "index: amount x index_now / index_then"},
    "amount": {"type": "number", "description": "The amount (lire, euro or the index's currency)"},
    "from_year": {"type": "integer", "description": "istat: the year of the amount (required for it)"},
    "to_year": {"type": "integer", "description": "istat: the target year (unset: the latest in the tables)"},
    "direction": {"type": "string", "enum": ["to_euro", "to_lire"], "default": "to_euro",
                  "description": "lira_euro: which way"},
    "index_then": {"type": "number", "description": "index: the price index of the amount's time"},
    "index_now": {"type": "number", "description": "index: the price index of the target time"}},
    "required": ["method", "amount"]}

_POINT = {"anyOf": [{"type": "string"}, {"type": "number"},
                    {"type": "object", "properties": {"year": {"type": ["integer", "string"], "description": "Year"},
                                                      "month": {"type": ["integer", "string"], "description": "Month"},
                                                      "day": {"type": ["integer", "string"], "description": "Day"}}}],
          "description": "'1492-10-12', '44 BC', '10000 BP', '66 Ma', 'c. 1450', a year, or a TimelineJS date "
                         "{year, month, day}"}
TIMELINE_SCHEMA = {"type": "object", "properties": {
    "title": {"type": "string", "description": "Title of the timeline (with path: replaces the file's own)"},
    "events": {"type": "array", "description": "The events (up to 2,000), when no path is given", "items": {
        "type": "object", "properties": {
            "title": {"type": "string", "description": "What happened"},
            "start": {**_POINT, "description": "When (also read from `date` or `year`): " + _POINT["description"]},
            "end": {**_POINT, "description": "End date of a period (same forms as start)"},
            "group": {"type": "string", "description": "Lane, e.g. a country to compare"},
            "text": {"type": "string", "description": "A short description"},
            "source": {"type": "string", "description": "The source (a URL or a reference); without one the event "
                                                        "is marked unverified"}}}},
    "path": {"type": "string", "description": "A TimelineJS .json or .csv (or CarlEgid's own {events}) to read "
                                              "instead of events"},
    "formats": {"type": "array", "items": {"type": "string", "enum": ["png", "html", "json", "csv"]},
                "description": "Files to write (unset: png, html, json; json and csv are TimelineJS)"}},
    "required": []}

_YEAR = {"type": "integer", "description": "The year (negative = BC); the nearest snapshot is used and named"}
_BBOX = {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
         "description": "Area [west, south, east, north] in degrees"}
_NAMES = {"type": "array", "items": {"type": "string"}, "description": "Only polities with these names"}
MAP_OPERATIONS = {
    "snapshots": OperationSpec("The years the data set has", {"type": "object", "properties": {}}),
    "polities": OperationSpec("States / empires of a year", {"type": "object", "properties": {
        "year": _YEAR, "bbox": _BBOX, "names": _NAMES}, "required": ["year"]}),
    "at": OperationSpec("Which polity held a place in a year", {"type": "object", "properties": {
        "year": _YEAR, "lat": {"type": "number", "description": "Latitude, degrees north"},
        "lon": {"type": "number", "description": "Longitude, degrees east"}}, "required": ["year", "lat", "lon"]}),
    "map": OperationSpec("A PNG preview of a year in the outputs folder", {"type": "object", "properties": {
        "year": _YEAR, "bbox": _BBOX, "names": _NAMES}, "required": ["year"]}),
}
MAP_SCHEMA = _flat(MAP_OPERATIONS)

_EVENT = {"anyOf": [{"type": "string"},
                    {"type": "object", "properties": {"date": {"type": "string", "description": "The date"},
                                                      "place": {"type": "string", "description": "Place"}}}],
          "description": "{date, place} or just the date; dates ISO (1850-03-12) or GEDCOM text (ABT 1850)"}
TREE = {"type": "object", "description": "The family tree to write", "properties": {
    "people": {"type": "array", "description": "The people", "items": {"type": "object", "properties": {
        "id": {"type": "string", "description": "Id, e.g. I1"},
        "name": {"type": "string", "description": "'Given /Surname/'"},
        "sex": {"type": "string", "description": "M, F or U"},
        "birth": _EVENT, "baptism": _EVENT, "death": _EVENT, "burial": _EVENT,
        "note": {"type": "string", "description": "A note"}}}},
    "families": {"type": "array", "description": "The families", "items": {"type": "object", "properties": {
        "id": {"type": "string", "description": "Id, e.g. F1"},
        "husband": {"type": "string", "description": "Person id"},
        "wife": {"type": "string", "description": "Person id"},
        "children": {"type": "array", "items": {"type": "string"}, "description": "Person ids"},
        "marriage": _EVENT}}}}}
_FILE = {"type": "string", "description": "A GEDCOM .ged or Gramps .gramps file"}
GENEALOGY_OPERATIONS = {
    "read": OperationSpec("Summary of a family-tree file", {"type": "object", "properties": {"path": _FILE},
                                                           "required": ["path"]}),
    "validate": OperationSpec("Structural errors and implausible dates", {
        "type": "object", "properties": {"path": _FILE}, "required": ["path"]}),
    "chart": OperationSpec("A PNG ancestors / descendants chart in the outputs folder", {
        "type": "object", "properties": {
            "path": _FILE,
            "person": {"type": "string", "description": "The person: id (e.g. I1) or part of the name"},
            "chart": {"type": "string", "enum": ["ancestors", "descendants"], "default": "ancestors",
                      "description": "Which chart"},
            "generations": {"type": "integer", "description": "Generations drawn (unset: 4 ancestors, 3 "
                                                             "descendants)"}},
        "required": ["path", "person"]}),
    "write": OperationSpec("A new GEDCOM 5.5.1 file in the outputs folder, validated", {
        "type": "object", "properties": {
            "tree": TREE, "filename": {"type": "string", "description": "File name stem (unset: family_tree)"}},
        "required": ["tree"]}),
}
GENEALOGY_SCHEMA = _flat(GENEALOGY_OPERATIONS)

DOCUMENT_TEXT_SCHEMA = {"type": "object", "properties": {
    "path": {"type": "string", "description": "An ALTO / PAGE .xml, an image or a (scanned) PDF"},
    "engine": {"type": "string", "enum": ["auto", "tesseract", "kraken"], "default": "auto",
               "description": "tesseract: printed text; kraken: handwriting with the model in history.kraken_model; "
                              "auto: kraken when it and the model are installed, else tesseract"},
    "languages": {"type": "array", "items": {"type": "string"},
                  "description": "Tesseract language codes, e.g. lat, grc, ita_old (unset or not installed: ita, eng, "
                                 "lat among those installed)"},
    "pages": {"type": "array", "items": {"type": "integer"}, "description": "PDF pages, 1-based (the first 20 used)"}},
    "required": ["path"]}

SOURCES_SCHEMA = {"type": "object", "properties": {
    "source": {"type": "string", "enum": ["wikipedia", "wikidata", "archive", "europeana"],
               "description": "wikipedia: summaries; wikidata: dated statements (a Q-id or a name); archive: Internet "
                              "Archive; europeana: European archives, libraries, museums (needs the user's free API "
                              "key)"},
    "query": {"type": "string", "description": "What to search (first 300 characters)"},
    "lang": {"type": "string", "default": "en", "description": "Language code (wikipedia, wikidata)"},
    "limit": {"type": "integer", "default": 5, "description": "How many results"}},
    "required": ["source", "query"]}

OFFLINE_WIKI_SCHEMA = {"type": "object", "properties": {
    "action": {"type": "string", "enum": ["search", "article"], "default": "search",
               "description": "search: matching titles; article: the text of one title"},
    "query": {"type": "string", "description": "Words to search, or the article title"}},
    "required": ["query"]}
