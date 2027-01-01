"""
Tools of the "Travel & Shopping" domain agent (engine/domains/everyday/travel/agent.py; the logic is in engine/domains/everyday/travel).
They exist only in the agent's runs. Every date, time, price, total and check they return is computed by code.

  travel_read       reads a ticket or booking: Wallet pass .pkpass, booking e-mail .eml, PDF ticket (text + barcodes),
                    picture of a ticket (barcodes), .ics; IATA boarding-pass codes parsed field by field
  travel_trip       the trip file: create, add segments, import tickets / mails / passes / calendars, checklist,
                    export .ics (for the calendar) / .pkpass (unsigned) / Markdown, archive (never deleted)
  travel_transit    public transport from a GTFS feed: stops, departures, journeys with transfers
  travel_documents  passport validity against an entry rule, official pages (ETIAS, ESTA, UK ETA...), packing list
  travel_prices     offers compared by total / unit price, each CONFIRMED against the page the browser showed
  travel_watch      price watches: add, list, record a confirmed price, archive (checked by a scheduled task)
  browser           the browser tool of this agent: the same safeguards as the main one, plus the OK of the user
                    for each site (online consent, engine/domains/framework/online.py), a hard STOP at payment, login and
                    account steps (the user does them), no password / card / IBAN / code ever typed, and every page
                    shown recorded with its time so that prices can be checked (engine/domains/everyday/travel/prices.PageLog)

Writes: only the agent's own store (<data_dir>/travel/<user>, engine/domains/everyday/travel/trips.py) and NEW files in the chat's
outputs folder (never an existing file, never a deletion). Owner only.
"""

from __future__ import annotations

# Split by responsibility into: common, documents, prices, read, transit, trip, watch. Every name of the old module
# stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "datetime": ("date", "datetime", "time"),
    "pathlib": ("Path",),
    "engine.domains.framework": ("dependencies", "online"),
    "engine.domains.framework.spec": ("OnlineService",),
    "engine.integrations.browser.safety": (
        "KIND_CARD", "KIND_IBAN", "KIND_PASSWORD", "host_of", "sensitive_field", "sensitive_text",
    ),
    "engine.core.i18n": ("msg",),
    "engine.tools.framework.base": ("PATH_SCOPE_READ", "ToolContext", "ToolResult"),
    "engine.domains.framework.domain_tool": ("DomainTool", "finish"),
    "engine.tools.web.browser": ("BrowserTool",),
    "engine.tools.files.files": ("is_sensitive_path",),
    "engine.tools.media.subtitles": ("unique_output",),
    "engine.domains.everyday.travel": ("barcodes", "bookings", "documents", "gtfs", "pkpass", "prices"),
    "engine.domains.everyday.travel.tool_schemas": (
        "DOCUMENTS_ANNOTATIONS", "DOCUMENTS_DESCRIPTION", "DOCUMENTS_OPERATIONS", "DOCUMENTS_PROPERTIES",
        "PRICES_ANNOTATIONS", "PRICES_DESCRIPTION", "PRICES_OPERATIONS", "PRICES_PROPERTIES", "READ_ANNOTATIONS",
        "READ_DESCRIPTION", "READ_SCHEMA", "TRANSIT_ANNOTATIONS", "TRANSIT_DESCRIPTION", "TRANSIT_OPERATIONS",
        "TRANSIT_PROPERTIES", "TRIP_ANNOTATIONS", "TRIP_DESCRIPTION", "TRIP_OPERATIONS", "TRIP_PROPERTIES",
        "WATCH_ANNOTATIONS", "WATCH_DESCRIPTION", "WATCH_OPERATIONS", "WATCH_PROPERTIES",
    ),
    "engine.domains.everyday.travel.trips": ("TravelStore", "describe_trip", "slug", "to_ics_events"),
    "engine.formats.common.budget": ("check_size",),
    "engine.domains.everyday.travel.tools.common": (
        "CHECKOUT_STEP", "PICTURES", "SITE_PREFIX", "STOP_TEXT", "TYPING_REFUSED", "TravelBrowserTool", "_TravelTool",
        "_agent", "_checked_file", "_codes_text", "_date", "_iso", "_segment_line", "_store", "read_ticket",
        "segment_from_pass", "segments_from_bcbp", "site_service", "stop_reason", "travel_settings",
    ),
    "engine.domains.everyday.travel.tools.documents": ("TravelDocumentsTool",),
    "engine.domains.everyday.travel.tools.prices": ("TravelPricesTool",),
    "engine.domains.everyday.travel.tools.read": ("TravelReadTool",),
    "engine.domains.everyday.travel.tools.transit": ("TravelTransitTool",),
    "engine.domains.everyday.travel.tools.trip": ("TravelTripTool", "_write_output"),
    "engine.domains.everyday.travel.tools.watch": ("TravelWatchTool", "_watch_line", "_watch_report"),
}, modules=("json", "re"))
