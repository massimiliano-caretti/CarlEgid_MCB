"""
Input schemas, action catalogues and annotations of the Society & Culture tools (engine/domains/humanities/society/
tools.py), kept apart so the tool module stays small. Every default and limit here is the one tools.py applies.
"""

from __future__ import annotations

from engine.domains.humanities.society.topics import TOPICS
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

CHANNELS = ["telegram", "discord", "matrix", "signal", "email"]


def name_list(description: str) -> dict:
    """A list of names; the tools also split one comma-separated string (tools._strings)."""
    return {"type": ["array", "string"], "items": {"type": "string"},
            "description": f"{description} (a list, or one comma-separated string)"}


def flat_schema(operations: dict, default: str, shared: dict | None = None) -> dict:
    """A flat action tool: the action enum (optional, `default` when absent) and every operation's properties."""
    properties: dict = {}
    for spec in operations.values():
        properties.update(spec.args.get("properties") or {})
    properties.update(shared or {})
    action = {"type": "string", "enum": list(operations), "default": default,
              "description": "What to do (see the description)"}
    return {"type": "object", "properties": {"action": action, **properties}, "required": []}


# Fetches the user's feeds / the outlet's page (declared services, engine/domains/framework/online.py)
ONLINE_READ = ToolAnnotations(read_only_hint=True, open_world_hint=True)

DIGEST_SCHEMA = {"type": "object", "properties": {
    "sources": name_list("Only these sources (names, as news_sources lists them)"),
    "topics": name_list("Only these topics: " + ", ".join(TOPICS)),
    "hours": {"type": "number", "minimum": 0,
              "description": "Items of the last N hours (unset: the society.digest_hours setting; 0 = no limit)"},
    "local_only": {"type": "boolean", "default": False, "description": "Only the local sources (the user's town)"},
    "period": {"type": "string", "enum": ["day", "week"], "default": "day",
               "description": "week = the week in review (last 7 days, more items per source, stories ranked by "
                              "outlets; hours is ignored)"},
    "save": {"type": ["array", "string"], "items": {"type": "string", "enum": ["md", "json", "csv", "spoken"]},
             "description": "Also write the digest as new files in the outputs folder: md, json, csv, spoken (plain "
                            "text for text_to_audio)"}}, "required": []}

COMPARE_SCHEMA = {"type": "object", "properties": {
    "query": {"type": "string", "description": "Words of the story (e.g. 'Nobel pace Pillay')"},
    "story": {"type": "integer", "description": "Number of the story (1 = first) in the last news_digest"},
    "hours": {"type": "number", "default": 48,
              "description": "Items of the last N hours, when no digest of this chat from the last 30 minutes is "
                             "reused"}}, "required": []}

ARTICLE_SCHEMA = {"type": "object", "properties": {
    "url": {"type": "string", "description": "The article address (http:// or https://)"},
    "save": {"type": "boolean", "default": False,
             "description": "Save a Markdown copy in the outputs folder and add it to the reading list"}},
    "required": ["url"]}

SOURCES_OPERATIONS = {
    "list": OperationSpec("The sources with their state", {"type": "object", "properties": {}}),
    "add": OperationSpec("Add a public feed (only when the user asks)", {"type": "object", "properties": {
        "name": {"type": "string", "description": "Source name (unset: the url)"},
        "url": {"type": "string", "description": "Feed address"},
        "outlet": {"type": "string", "description": "Newspaper it belongs to (unset: the name)"},
        "topics": name_list("Topics of the feed: " + ", ".join(TOPICS)),
        "local": {"type": "boolean", "default": False, "description": "Local news of the user's town"}},
        "required": ["url"]}),
    "remove": OperationSpec("Remove the sources matching a name", {"type": "object", "properties": {
        "name": {"type": "string", "description": "Source name, id or outlet"}}, "required": ["name"]}),
    "enable": OperationSpec("Turn a source on", {"type": "object", "properties": {
        "name": {"type": "string", "description": "Source name, id or outlet"}}, "required": ["name"]}),
    "disable": OperationSpec("Turn a source off (kept in the list)", {"type": "object", "properties": {
        "name": {"type": "string", "description": "Source name, id or outlet"}}, "required": ["name"]}),
    "reset": OperationSpec("Replace the list with the default sources", {"type": "object", "properties": {}}),
    "import_opml": OperationSpec("Add the feeds of an OPML file not already listed", {"type": "object", "properties": {
        "path": {"type": "string", "description": "The OPML file"}}, "required": ["path"]}),
    "export_opml": OperationSpec("The list as a new OPML file in the outputs folder",
                                 {"type": "object", "properties": {}}),
}
SOURCES_SCHEMA = flat_schema(SOURCES_OPERATIONS, "list", {"name": {
    "type": "string", "description": "add: the new source's name; remove / enable / disable: a source's name, id or "
                                     "outlet"}})

_VALUE = {"type": "object", "properties": {"value": {"type": "string", "description": "A topic (id or name) or a "
                                                                                     "word / phrase"}},
          "required": ["value"]}
_URL = {"type": "object", "properties": {"url": {"type": "string", "description": "The article address"}},
        "required": ["url"]}
PERSONAL_OPERATIONS = {
    "show": OperationSpec("Followed / muted topics and words, counts", {"type": "object", "properties": {}}),
    "follow": OperationSpec("Follow a topic or word", _VALUE),
    "unfollow": OperationSpec("Stop following a topic or word", _VALUE),
    "mute": OperationSpec("Hide a topic or word from digests", _VALUE),
    "unmute": OperationSpec("Show a muted topic or word again", _VALUE),
    "reading_list": OperationSpec("The reading list (first 100)", {"type": "object", "properties": {}}),
    "save": OperationSpec("Add an article to the reading list", {"type": "object", "properties": {
        "url": {"type": "string", "description": "The article address"},
        "title": {"type": "string", "description": "Its title (unset: the url)"}}, "required": ["url"]}),
    "unsave": OperationSpec("Remove an article from the reading list", _URL),
    "mark_read": OperationSpec("Mark a reading-list article as read", _URL),
    "history": OperationSpec("The reading history (first 100)", {"type": "object", "properties": {}}),
    "clear_history": OperationSpec("Delete the whole reading history (asks the user first)",
                                   {"type": "object", "properties": {}}),
}
PERSONAL_SCHEMA = flat_schema(PERSONAL_OPERATIONS, "show")

STRIKES_SCHEMA = {"type": "object", "properties": {
    "region": {"type": "string", "description": "Italian region (unset: the society.region setting; ignored with "
                                                "all=true)"},
    "province": {"type": "string", "description": "Province (unset: the society.province setting, only when no "
                                                  "region is given)"},
    "sector": {"type": "string", "description": "Words of the sector, e.g. Ferroviario, Trasporto pubblico locale, "
                                                "Aereo, Scuola"},
    "days": {"type": "integer", "default": 30, "description": "From today, N days ahead (clamped to 1-366)"},
    "all": {"type": "boolean", "default": False, "description": "Every place in Italy"},
    "save_ics": {"type": "boolean", "default": False,
                 "description": "Also write the strikes found as a new .ics calendar file in the outputs folder"}},
    "required": []}

MEDIA_CHECK_SCHEMA = {"type": "object", "properties": {
    "kind": {"type": "string", "enum": ["url", "headline", "message"], "default": "message",
             "description": "url: an address; headline: a title; message: an SMS / e-mail / chat text and its links"},
    "text": {"type": "string", "description": "What to check (a message: its first 20,000 characters)"}},
    "required": ["text"]}

SHARE_SCHEMA = {"type": "object", "properties": {
    "channel": {"type": "string", "enum": CHANNELS, "description": "A channel the user has paired in Settings"},
    "text": {"type": "string", "description": "What to send (the first 12,000 characters)"},
    "path": {"type": "string", "description": "Instead of text: a file of this chat's outputs folder, sent as text"}},
    "required": ["channel"]}

HEADLINES_SCHEMA = {"type": "object", "properties": {
    "source": {"type": "string", "description": "Only this source (name)"},
    "limit": {"type": "integer", "default": 10, "description": "How many (clamped to 1-30)"}}, "required": []}
