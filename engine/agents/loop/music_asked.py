"""
CarlEgid's music asked to be heard and none played (agent.answer_music_check).

Live 2026-11-05 (lfm2.5:8b): asked to hear a melody of its own - the turn note listed its pieces with their .wav
files, no tool was called, the answer denied the work and only offered to try something else. When the person asks to
HEAR a piece (ASK: ascoltare/sentire/suonare/play/listen, with a music word or "composto") and the turn put no audio
file before them (a file shown, made or played), the answer gets one rewrite asking to play one of its pieces with
show_to_user.
"""

from __future__ import annotations

import re
from typing import Any

HEAR = re.compile(r"\b(?:ascolt\w*|sentir\w*|fa(?:mmi|i|r)?\s+sentire|suon\w*|play|listen\w*|hear)\b", re.IGNORECASE)
MUSIC = re.compile(r"\b(?:melodi\w*|music\w*|brano|brani|canzon\w*|composizion\w*|compost[oaie]|pezzo|pezzi|"
                   r"sinfoni\w*|song\w*|tune\w*|piece\w*|composed|composition\w*)\b", re.IGNORECASE)
AUDIO = (".wav", ".mp3", ".ogg", ".flac", ".m4a", ".opus", ".mid", ".midi")
PLAY_TOOLS = ("play_media", "media_control")
NOTE = ("[System note] The person asked to hear your music here, and nothing played in this turn. Play one of your "
        "pieces now with show_to_user (kind \"file\", path \"<its .wav file>\"): your works and their files are in "
        "your note (or ask self_recall for your works). If you truly have none, say so plainly.")


def asked(request: str) -> bool:
    return bool(HEAR.search(request or "") and MUSIC.search(request or ""))


def played(loop: Any) -> bool:
    """An audio file before the person in this turn: shown or made (produced files and previews), or a player used."""
    names = []
    for item in [*(getattr(loop, "produced_files", None) or []), *(getattr(loop, "produced_previews", None) or [])]:
        if isinstance(item, dict):
            names += [str(item.get(key) or "") for key in ("path", "name")]
            names += [str((item.get("file") or {}).get(key) or "") for key in ("path", "name")
                      if isinstance(item.get("file"), dict)]
    if any(name.lower().endswith(AUDIO) for name in names):
        return True
    return any(tool in PLAY_TOOLS and ok for tool, ok in (getattr(loop, "tool_log", None) or ()))   # a player run


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_music_check", False) or not applies(loop):
        return ""
    from engine.agents.loop.harness_show import music_wanted   # "me la fai ascoltare" after asking for it counts

    return NOTE if music_wanted(loop, request_of(loop)) and not played(loop) else ""


__all__ = ["NOTE", "asked", "note", "played"]
