"""
The History domain agent: from the formation of the Earth to contemporary history (current news belong to the
Society & Culture agent; History gives their historical context when asked).

Offered on demand (engine/domains/framework/on_demand.py) only when a request names the field (specific terms, Italian and
English), attaches a genealogy / timeline / OCR file of digital libraries, or is close to its description; unrelated
turns stay byte-identical. Its tools (engine/domains/humanities/history/tools.py) compute timelines, historical borders, calendar
conversions, past money values, family trees and transcriptions of old documents; online sources are declared
services. Two simple reads stay in the main loop without delegating: calendar conversions and lire / past values
(keyword-only tools).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, Dependency, OnlineService
from engine.core.settings import PROJECT_ROOT
from engine.domains.humanities.history.tools import (
    GenealogyTool, HistoryCalendarTool, HistoryDocumentTextTool, HistoryMapTool, HistoryOfflineWikiTool,  # noqa: F401  (main_tools: the .md)
    HistorySourcesTool, HistoryTimelineTool, HistoryValueTool,  # noqa: F401  (main_tools: the .md)
)

DEFAULT_DATA = PROJECT_ROOT / "data" / "history"         # history.*_dir "" = here (data folder of CarlEgid)

WIKIPEDIA = OnlineService("wikipedia", "Wikipedia", "article search and summaries (public, anonymous)", consent=False,
                          note="a tertiary source: follow its references")
WIKIDATA = OnlineService("wikidata", "Wikidata", "dated statements of people, states and events (public, anonymous)",
                         consent=False)
INTERNET_ARCHIVE = OnlineService("internet_archive", "Internet Archive", "search of digitised books, documents and "
                                 "maps (public, anonymous)", consent=False)
EUROPEANA = OnlineService("europeana", "Europeana", "search of European archives, libraries and museums",
                          consent=True, note="needs the user's free API key (data/secrets/europeana_key)")

AGENT = load_agent(
    Path(__file__).with_name("history.md"),
    agent_tools=(HistoryTimelineTool, HistoryMapTool, GenealogyTool, HistoryDocumentTextTool, HistorySourcesTool,
                 HistoryOfflineWikiTool),
    dependencies=(
        Dependency("convertdate", "convertdate", ENGINE, "convertdate",
                   "Hebrew, Islamic, French republican, Persian, Coptic and Maya calendars", "MIT",
                   {"any": "pip install convertdate (in CarlEgid's engine environment)"},
                   url="https://github.com/fitnr/convertdate"),
        Dependency("tesseract", "Tesseract OCR", PROGRAM, "tesseract",
                   "printed old documents (with the lat / grc / ita_old / frk language packs)", "Apache-2.0",
                   {"linux": "sudo apt install tesseract-ocr tesseract-ocr-ita tesseract-ocr-lat tesseract-ocr-grc",
                    "windows": "winget install UB-Mannheim.TesseractOCR",
                    "macos": "brew install tesseract tesseract-lang"},
                   url="https://github.com/tesseract-ocr/tesseract"),
        Dependency("kraken", "Kraken HTR", PROGRAM, "kraken",
                   "handwriting recognition of manuscripts (with a model chosen by the user)", "Apache-2.0",
                   {"linux": "pipx install kraken", "macos": "pipx install kraken"},
                   url="https://kraken.re", oses=("linux", "macos")),
        Dependency("gramps", "Gramps", PROGRAM, "gramps|gramps.exe",
                   "full genealogy program to edit the family trees CarlEgid reads and writes", "GPL-2.0+",
                   {"linux": "sudo apt install gramps", "macos": "brew install --cask gramps"},
                   url="https://gramps-project.org/blog/download/"),
        Dependency("basemaps", "historical-basemaps data", PATH, str(DEFAULT_DATA / "historical-basemaps"),
                   "historical borders of states and empires (world_<year>.geojson snapshots)", "GPL-3.0",
                   {"any": "git clone --depth 1 https://github.com/aourednik/historical-basemaps "
                           + f'"{DEFAULT_DATA / "historical-basemaps"}"'},
                   url="https://github.com/aourednik/historical-basemaps"),
        Dependency("istat", "ISTAT revaluation coefficients", PATH, str(DEFAULT_DATA / "istat"),
                   "past values of the lira / euro (Il valore della moneta in Italia, Coeff_*.xlsx)", "CC BY 4.0",
                   url="https://www.istat.it (search: Il valore della moneta in Italia coefficienti)"),
        Dependency("libzim", "libzim (python-libzim)", ENGINE, "libzim",
                   "offline Wikipedia from a Kiwix ZIM file (later, when disk space allows)", "GPL-3.0",
                   {"any": "pip install libzim (in CarlEgid's engine environment)"},
                   url="https://github.com/openzim/python-libzim"),
    ),
    online=(WIKIPEDIA, WIKIDATA, INTERNET_ARCHIVE, EUROPEANA),
)
