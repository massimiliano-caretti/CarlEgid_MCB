"""
The cameras agent: security cameras of the home — RTSP / ONVIF cameras of the local network (offline), Blink (Amazon
cloud, only after the user's OK), Home Assistant cameras later through a module hook (engine/domains/everyday/cameras/modules.py).

Offered only in the turns that need it (triggers, its export / ONVIF event files, "@cameras", similarity); owner
only. Simple reads stay in the main loop as keyword-only tools (camera_list, camera_events); everything else runs in
the agent (engine/domains/everyday/cameras/tools/). Images are analysed only by the local vision model, without face recognition;
arming / disarming, PTZ, settings and the Blink login are always confirmed; nothing records continuously.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, Dependency, OnlineService
from engine.domains.everyday.cameras.tools import AGENT_TOOLS, MAIN_TOOLS  # noqa: F401  (main_tools: the .md)

BLINK = OnlineService(
    "blink", "Blink (Amazon cloud)", "Blink cameras and sync modules: status, arm / disarm, snapshots, motion clips, "
    "USB clips, live view",
    consent=True, note="Unofficial API (blinkpy): it may stop working when Amazon changes it.")

AGENT = load_agent(
    Path(__file__).with_name("cameras.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("ffmpeg", "FFmpeg", PROGRAM, "ffmpeg", "snapshots, clips, GIF exports, motion frames and the live "
                   "view of RTSP cameras", "LGPL-2.1+ / GPL-2.0+",
                   {"linux": "sudo apt install ffmpeg", "windows": "winget install Gyan.FFmpeg",
                    "macos": "brew install ffmpeg"}, url="https://ffmpeg.org"),
        Dependency("blinkpy", "blinkpy", ENGINE, "blinkpy", "Blink cameras (unofficial API of the Amazon cloud)", "MIT",
                   {"any": "python -m pip install blinkpy   (with the Python that runs CarlEgid)"},
                   url="https://github.com/fronzbot/blinkpy"),
    ),
    online=(BLINK,),
)
