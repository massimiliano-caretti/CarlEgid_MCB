"""
The "teacher" domain agent: a tutor and instructional designer (engine/domains/humanities/teacher, the tools in
engine/domains/humanities/teacher/tools/).

It explains with evidence-based teaching (retrieval practice, spacing, worked examples, dual coding, storytelling,
Socratic questions), builds lessons and whole courses toward a goal with open material found online (Wikipedia,
Wikibooks, Wikiversity, Wikimedia Commons, Internet Archive, PeerTube, Open Library, YouTube metadata), and trains
how to study: flashcards with FSRS spaced repetition, quizzes, study calendars, memory techniques, speed reading,
focus sessions. Every date, interval, score and timing is computed by code. The owner's, and open to the users
connected from the network with teacher.network_users (each with their own learner data only, never the owner's files
or memories); the learner's data stay on this computer. teach_due (what is due today) stays in the main loop as a keyword-only read.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, Dependency, OnlineService
from engine.domains.humanities.teacher.tools import (TeachCardsTool, TeachCourseTool, TeachDueTool, TeachLearnerTool,  # noqa: F401  (main_tools: the .md)
                                        TeachMemoryTool, TeachPlanTool, TeachQuizTool, TeachReadingTool,
                                        TeachSourcesTool, network_access)

PUBLIC = "Public data, anonymous request: only the search words are sent."
SERVICES = {
    "wikipedia": OnlineService("wikipedia", "Wikipedia (online)", "encyclopaedia articles for lessons",
                               consent=False, note=PUBLIC + " Text under CC BY-SA 4.0."),
    "wikibooks": OnlineService("wikibooks", "Wikibooks (online)", "free textbooks", consent=False,
                               note=PUBLIC + " Text under CC BY-SA 4.0."),
    "wikiversity": OnlineService("wikiversity", "Wikiversity (online)", "free courses and learning resources",
                                 consent=False, note=PUBLIC + " Text under CC BY-SA 4.0."),
    "commons": OnlineService("commons", "Wikimedia Commons (online)", "free images, diagrams, audio and video",
                             consent=False, note=PUBLIC + " Each file has its own licence and author."),
    "archive": OnlineService("archive", "Internet Archive (online)", "films, recorded lectures, old books",
                             consent=False, note=PUBLIC),
    "peertube": OnlineService("peertube", "PeerTube / SepiaSearch (online)", "free educational videos",
                              consent=False, note=PUBLIC),
    "openlibrary": OnlineService("openlibrary", "Open Library (online)", "books to read or borrow", consent=False,
                                 note=PUBLIC),
    "youtube": OnlineService("youtube", "YouTube through yt-dlp (online)", "video search and subtitles",
                             consent=False, note=PUBLIC + " Metadata and subtitles only: no video is downloaded."),
}

AGENT = load_agent(
    Path(__file__).with_name("teacher.md"),
    agent_tools=(TeachLearnerTool, TeachPlanTool, TeachCourseTool, TeachCardsTool, TeachQuizTool, TeachMemoryTool,
                 TeachReadingTool, TeachSourcesTool),
    dependencies=(
        Dependency("yt_dlp", "yt-dlp", PROGRAM, "yt-dlp", "YouTube video search and subtitles (no download)",
                   "Unlicense", {"linux": "pipx install yt-dlp", "windows": "winget install yt-dlp.yt-dlp",
                                 "macos": "brew install yt-dlp"}, url="https://github.com/yt-dlp/yt-dlp"),
        Dependency("genanki", "genanki", ENGINE, "genanki", "flashcard decks as Anki .apkg packages", "MIT",
                   {"any": "python -m pip install genanki   (in CarlEgid's engine environment)"},
                   url="https://github.com/kerrickstaley/genanki"),
    ),
    online=tuple(SERVICES.values()),
    network_access=network_access,
)
