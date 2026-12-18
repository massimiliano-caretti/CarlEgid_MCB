"""
Files a script made, told only from what was verified (agent.made_files_note, a repair: on; the owner 2026-11-25,
"controlla sempre prima", the visual check's sister for files that are not pictures).

A run_python / python_session call of a main turn that is not coding succeeds and makes files that are not pictures
(pictures: visual_check.py): ONE step note names them and says how to tell their content only from a check:
  - text, data and documents (csv, json, txt, md, pdf, docx, xlsx...): read it first (read_file / inspect_file), or say
    only that it was made;
  - sounds and videos: they cannot be heard or watched here, so say what they were made to be, never how they sound
    or look.
A file is named once a turn; a call that makes only pictures, or none, adds nothing; a file the visual check took (a
video, a page, a document it looked at or said it could not look at) is left to it. Rules only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

SCRIPT_TOOLS = frozenset({"run_python", "python_session"})
PICTURES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".bmp"})
MEDIA = frozenset({".wav", ".mp3", ".ogg", ".flac", ".m4a", ".mid", ".midi", ".mp4", ".webm", ".mkv", ".mov", ".avi"})
MAX_NAMES = 8
READ_NOTE = ("[Files made] {names}: not read in this turn. Before saying what one holds, read it (read_file, or "
             "inspect_file for data and documents); otherwise say only that it was made.")
MEDIA_NOTE = ("[Files made] {names}: a sound or a video cannot be heard or watched here. Say what it was made to be, "
              "never how it sounds or looks.")


def after_call(loop: Any, call: dict, result: Any) -> None:
    """The step note of a script call that made files other than pictures (nothing for any other call)."""
    if call.get("name") not in SCRIPT_TOOLS or not getattr(result, "ok", False) or not getattr(result, "files", None):
        return
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    config = getattr(loop, "_config", None)
    if getattr(agent, "made_files_note", True) is not True or not getattr(config, "stream_to_user", False) \
            or getattr(config, "coding", False):
        return
    told = loop.__dict__.setdefault("_made_files_told", set())
    looked = getattr(loop.__dict__.get("_visual_check"), "handled", ())    # the visual check took them (seen or not)
    fresh = [Path(path) for path in result.files
             if Path(path).suffix.lower() not in PICTURES and Path(path).name not in told and Path(path).name not in looked]
    if not fresh:
        return
    told.update(path.name for path in fresh)
    media = [path.name for path in fresh if path.suffix.lower() in MEDIA][:MAX_NAMES]
    readable = [path.name for path in fresh if path.suffix.lower() not in MEDIA][:MAX_NAMES]
    notes = [READ_NOTE.format(names=", ".join(readable)) if readable else "",
             MEDIA_NOTE.format(names=", ".join(media)) if media else ""]
    loop.add_note("\n".join(note for note in notes if note))


__all__ = ["READ_NOTE", "MEDIA_NOTE", "after_call"]
