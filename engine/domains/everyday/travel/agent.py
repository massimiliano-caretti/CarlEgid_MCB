"""
The "Travel & Shopping" domain agent (engine/domains/everyday/travel, the tools in engine/domains/everyday/travel/tools/): plans trips and
compares offers, online by nature, so everything is DECLARED and every step CONFIRMED.

Itineraries (places, distances and times with the Geography agent's tools, public transport from GTFS feeds offline),
weather for the dates (Open-Meteo, public), documents and checklists (passport validity computed against the rule
of the official page, ETIAS / ESTA / UK ETA official links, packing lists), price comparison of products and trips
through the browser with every price CONFIRMED against the page shown (source + time), price watches, booking and
checkout only as far as the page before payment, bookings and tickets read from mails, PDFs and Wallet passes into a
trip file and the calendar (.ics).

Safety: every site is opened only after the user's OK for that site (online.py consent, asked once per site; official
government pages are declared public reads); the agent's browser STOPS at payment, final purchase, login and account
steps (the user does them) and never types passwords, cards, IBAN or codes; owner only (no network user).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.humanities.geography.agent import NOMINATIM, OPEN_METEO
from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.humanities.geography.tools import GeoComputeTool, GeoPlaceTool, GeoWeatherTool, GeoWebMapTool
from engine.domains.everyday.travel.tools import (TravelBrowserTool, TravelDocumentsTool, TravelPricesTool, TravelReadTool,
                                       TravelTransitTool, TravelTripTool, TravelWatchTool)

ENGINE_ENV = "in CarlEgid's own Python environment: "
AGENT_ENV = "in the agent's Python environment (agent.python_executable): "

SITES = OnlineService("travel_sites", "Travel and shopping web sites (through the browser)",
                      "searches, offers, prices, timetables and booking steps before payment", consent=True,
                      note="asked once PER SITE (each site is its own service 'travel_web:<site>'); CarlEgid never "
                           "logs in, never pays, never types passwords or card data")
OFFICIAL = OnlineService("travel_official", "Official government pages (ETIAS, ESTA, UK ETA, foreign ministries)",
                         "entry rules, travel authorisations and travel advice", consent=False,
                         note="public official pages, read in the browser; nothing personal is typed without a step "
                              "the user confirms")
SEARCH = OnlineService("web_search", "Web search (CarlEgid's search tool)", "finding shops, offers and official pages",
                       consent=False, note="only the search words are sent")

AGENT = load_agent(
    Path(__file__).with_name("travel.md"),
    agent_tools=(TravelReadTool, TravelTripTool, TravelTransitTool, TravelDocumentsTool, TravelPricesTool,
                 TravelWatchTool, TravelBrowserTool, GeoComputeTool, GeoPlaceTool, GeoWeatherTool, GeoWebMapTool),
    dependencies=(
        Dependency("icalendar", "icalendar", ENGINE, "icalendar", "reading and writing .ics calendars (trip "
                   "export, calendar attachments of booking mails)", "BSD-2-Clause",
                   {"any": ENGINE_ENV + "pip install icalendar"}, url="https://github.com/collective/icalendar",
                   optional=False),
        Dependency("pypdf", "pypdf", ENGINE, "pypdf", "text and pictures of PDF tickets", "BSD-3-Clause",
                   {"any": ENGINE_ENV + "pip install pypdf"}, url="https://pypdf.readthedocs.io"),
        Dependency("pillow", "Pillow", ENGINE, "PIL", "pictures of tickets for the barcode decoder", "MIT-CMU (HPND)",
                   {"any": ENGINE_ENV + "pip install pillow"}, url="https://python-pillow.org"),
        Dependency("zxingcpp", "zxing-cpp", ENGINE, "zxingcpp", "ticket barcodes decoded locally: QR, Aztec, "
                   "PDF417, Data Matrix (boarding passes, rail and event tickets) — the best free decoder on "
                   "every OS", "Apache-2.0", {"any": ENGINE_ENV + "pip install zxing-cpp"},
                   url="https://github.com/zxing-cpp/zxing-cpp"),
        Dependency("zbarimg", "ZBar (zbarimg)", PROGRAM, "zbarimg", "fallback decoder when zxing-cpp is missing: QR "
                   "and 1-D codes only (no Aztec / PDF417)", "LGPL-2.1",
                   {"linux": "sudo apt install zbar-tools", "macos": "brew install zbar",
                    "windows": "conda install -c conda-forge zbar   (or the installer from zbar.sourceforge.net)"},
                   url="https://github.com/mchehab/zbar"),
        Dependency("pdftoppm", "Poppler (pdftoppm)", PROGRAM, "pdftoppm", "renders PDF tickets whose barcode is "
                   "drawn as vectors, so it can be decoded", "GPL-2.0",
                   {"linux": "sudo apt install poppler-utils", "macos": "brew install poppler",
                    "windows": "winget install oschwartz10612.Poppler"}, url="https://poppler.freedesktop.org"),
        Dependency("gtfs_kit", "gtfs-kit", PYTHON, "gtfs_kit", "deeper timetable analysis in run_python (service "
                   "frequencies, route shapes, feed validation); the agent's own journeys need nothing", "MIT",
                   {"any": AGENT_ENV + "pip install gtfs-kit"}, url="https://github.com/mrcagney/gtfs_kit"),
    ),
    online=(SITES, OFFICIAL, SEARCH, OPEN_METEO, NOMINATIM),
)
