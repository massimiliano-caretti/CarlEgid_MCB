"""
The "presence" domain agent: reasoning on everyday spoken conversation, present and situation-aware.

Honest premise: no model is conscious. The goal is a conversation partner that FEELS present, built locally: one
conversational agent + light background services that do not use the model (engine/domains/everyday/presence). The always-on parts
live outside the agent and are off by default (settings `presence`):
  - the "here and now" turn note (here_now.py) in voice / conversation turns, never in coding turns;
  - the diary of the day written after each owner turn (diary.py);
  - proactive messages in pauses and the consolidation of past days while idle (proactive.py).
The agent itself is offered on demand (engine/domains/framework/on_demand.py) for the deeper questions about today's talk,
promises, the cues of a message and the measurements of the dialogue test set. The simple diary read stays in the
main loop as a keyword-only tool ("cosa ti ho detto stamattina?" needs no delegation). Owner only.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, Dependency
from engine.domains.everyday.presence.tools import AGENT_TOOLS, PresenceDiaryTool  # noqa: F401  (main_tools: the .md)

PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"

AGENT = load_agent(
    Path(__file__).with_name("presence.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("icalendar", "icalendar (Python)", ENGINE, "icalendar", "reads calendar .ics files for the "
                   "here and now", "BSD-2-Clause", {"any": PIP.format(name="icalendar")},
                   url="https://github.com/collective/icalendar"),
        Dependency("dateutil", "python-dateutil", ENGINE, "dateutil", "next occurrences of recurring events",
                   "Apache-2.0 / BSD-3-Clause", {"any": PIP.format(name="python-dateutil")},
                   url="https://github.com/dateutil/dateutil"),
        Dependency("parselmouth", "Parselmouth (Praat in Python)", ENGINE, "parselmouth", "opt-in voice cues: "
                   "pitch, loudness and speaking rhythm computed by Praat", "GPL-3.0",
                   {"any": PIP.format(name="praat-parselmouth")}, url="https://parselmouth.readthedocs.io"),
        Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "converts WebM / Ogg / M4A recordings for the voice cues",
                   "LGPL-2.1+ / GPL-2.0+", {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg",
                                            "macos": "brew install ffmpeg"}, url="https://ffmpeg.org"),
    ),
)
