"""
The "Society & Culture" domain agent: current news and today's society, culture, sport and everyday life.

Offered to delegate_task only in the turns that need it (scripts/dev/DOMAIN_AGENT_GUIDE.md): the names of the user's
newspapers, press reviews, strikes, fact-checking, scams, the local Bologna events... An unrelated turn is
byte-identical to a CarlEgid without it. Its tools are in engine/domains/humanities/society/tools.py (the logic in engine/domains/humanities/society);
the latest headlines stay in the main loop as a keyword-only tool (news_headlines).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, Dependency
from engine.domains.humanities.society.fetch import NEWS_ARTICLES, NEWS_FEEDS, STRIKES_FEED
from engine.domains.humanities.society.tools import AGENT_TOOLS, NewsHeadlinesTool  # noqa: F401  (main_tools: the .md)

PIP = "pip install {name}   (in CarlEgid's Python environment)"

AGENT = load_agent(
    Path(__file__).with_name("society.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("feedparser", "feedparser", ENGINE, "feedparser",
                   "second try for malformed feeds (CarlEgid's own parser reads the well-formed ones)", "BSD-2-Clause",
                   {"any": PIP.format(name="feedparser")}, url="https://github.com/kurtmckee/feedparser"),
        Dependency("trafilatura", "Trafilatura", ENGINE, "trafilatura",
                   "best main-text extraction of article pages (else CarlEgid's HTML reader)", "Apache-2.0",
                   {"any": PIP.format(name="trafilatura")}, url="https://trafilatura.readthedocs.io"),
        Dependency("icalendar", "icalendar", ENGINE, "icalendar", "strikes and events as .ics calendar files",
                   "BSD-2-Clause", {"any": PIP.format(name="icalendar")}, url="https://icalendar.readthedocs.io"),
        Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "the audio digest as MP3 / OGG (text_to_audio)",
                   "LGPL-2.1+ / GPL-2.0+", {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg",
                                            "macos": "brew install ffmpeg"}, url="https://ffmpeg.org"),
        Dependency("pandoc", "Pandoc", PROGRAM, "pandoc", "saved articles as PDF / EPUB (create_document)",
                   "GPL-2.0+", {"linux": "sudo apt install pandoc", "windows": "winget install JohnMacFarlane.Pandoc",
                                "macos": "brew install pandoc"}, url="https://pandoc.org"),
    ),
    online=(NEWS_FEEDS, NEWS_ARTICLES, STRIKES_FEED),
)
