"""
A media file the answer wrote instead of showing it: CarlEgid shows it (agent.harness_show).

Live 2026-11-05, lfm2.5:8b (tool reliability 0.16, ~120 messages of history). In the same afternoon
the model wrote the call instead of making it, every time in another form:
  14:05  `[show_to_user(file="/home/.../self_image/...png")]<|tool_call_end|>`      a call written as text
  14:43  `![Portrait](file:/home/.../self_image/...png)`                             a Markdown image of a local file
  17:43  `[{"url": "/home/.../works/work-481.wav"}]`                                 the call's arguments as JSON
A reminder did not help: at 17:43 the reminder of music_asked.py got the JSON above. A model that ignores one
reminder ignores the next (harness_announced.py, 2026-10-24).

So the HARNESS delivers it, deterministically, in a conversation turn of the main agent (delivery_check.applies),
once per turn: the answer names an existing local media file (image, audio, video) of the Entity's home or of this
chat (the home folder, the chat's workspace and attachments: ROOTS) in ANY written form -- a JSON object or list, a
call written as text, a Markdown image or link, a file: URL, a bare path (spaces allowed: "PYTHON CODE") -- and the
turn showed none of it. CarlEgid then calls show_to_user (kind "file": the panel shows an image and plays an audio
file) at the next step through the loop's normal tool path (loop.harness_call, harness_delegation.run_call:
permissions, trace, result in the transcript) and one note asks for a short answer in its own words, with no path and no JSON. Off: nothing read.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

logger = logging.getLogger(__name__)

SETTING = "harness_show"
TOOL = "show_to_user"
FLAG = "_harness_shown"
IMAGE = (".png", ".jpg", ".jpeg", ".webp", ".gif")
AUDIO = (".wav", ".mp3", ".ogg", ".flac", ".m4a", ".opus")
VIDEO = (".mp4", ".webm", ".mov", ".mkv")
MEDIA = IMAGE + AUDIO + VIDEO
# A path starts after a boundary (start, space, quote, bracket, "=", ":" of file:) and runs to a media suffix; spaces
# inside are allowed (the real folder is "PYTHON CODE"), every candidate end is tried against the disk
START = re.compile(r"(?:^|(?<=[\s\"'`(\[{=,]))(?:file:/{0,2})?(?=/)", re.MULTILINE)
SUFFIX = re.compile(r"\.(?:%s)(?![\w])" % "|".join(sorted({s[1:] for s in MEDIA}, key=len, reverse=True)),
                    re.IGNORECASE)
PATH_CHARS = re.compile(r"[\n\"'`<>|*?\[\]{}]")
HEAR_AGAIN = re.compile(r"\b(?:ascolt\w*|sentir\w*|suon\w*|play|listen\w*|hear)\b", re.IGNORECASE)
NOTE = ("[System note] {why}, so CarlEgid showed it to the person itself (the call above: {name}). Answer in one or two "
        "short sentences of your own, in the person's language, about what they now see or hear. Never write a path, "
        "a file name, JSON or a tool call in your answer.")
WHY_LEAKED = "Your answer wrote the file instead of showing it"


def enabled(loop: Any) -> bool:
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return getattr(agent, SETTING, False) is True


def _roots(loop: Any) -> list[Path]:
    """Where a file it may show lives: the Entity's home folder, the chat's workspace and attachments."""
    from engine.core import persons

    paths = getattr(getattr(getattr(loop, "_services", None), "settings", None), "paths", None)
    if paths is None:
        return []
    found = []
    try:
        found.append(persons.of(paths).root)
    except Exception:                                    # a settings object without a home: that folder unknown
        pass
    conversation = str(getattr(getattr(loop, "_ctx", None), "conversation_id", "") or "")
    from engine.storage.temporary_chat import chat_folder
    for base, part in ((getattr(paths, "workspace_dir", None), "workspace"), (getattr(paths, "files_dir", None), "files")):
        if base is not None and conversation:
            found.append(Path(base) / conversation)                        # a chat of before
            try:
                found.append(chat_folder(Path(base), conversation, part))  # its home's media folder
            except ValueError:
                pass
    return [Path(root).resolve() for root in found]


def _inside(path: Path, roots: list[Path]) -> bool:
    return any(path == root or path.is_relative_to(root) for root in roots)


def written_files(text: str, roots: list[Path]) -> list[Path]:
    """The existing media files inside `roots` the text names, in order, in any written form (see the docstring)."""
    found: list[Path] = []
    text = unquote(str(text or "")).replace("\\/", "/")
    for start in START.finditer(text):
        begin = start.end()
        stop = PATH_CHARS.search(text, begin)
        window = text[begin:stop.start() if stop else len(text)]
        for end in reversed([match.end() for match in SUFFIX.finditer(window)]):   # the longest existing path
            path = Path(window[:end].strip()).expanduser()
            try:
                path = path.resolve()
                if path.is_file() and _inside(path, roots):
                    if path not in found:
                        found.append(path)
                    break
            except (OSError, ValueError):
                continue
    return found


def _delivered(loop: Any) -> list[str]:
    """Lower-cased paths and names of what reached the person this turn (files made or shown, previews)."""
    names = []
    for item in [*(getattr(loop, "produced_files", None) or []), *(getattr(loop, "produced_previews", None) or [])]:
        if isinstance(item, dict):
            names += [str(item.get(key) or "") for key in ("path", "name")]
            inner = item.get("file")
            if isinstance(inner, dict):
                names += [str(inner.get(key) or "") for key in ("path", "name", "kind")]
            names += [str(entry.get("url") or "") for entry in item.get("items") or [] if isinstance(entry, dict)]
            names.append(str(item.get("preview_kind") or ""))
    return [name.lower() for name in names if name]


def previous_request(loop: Any) -> str:
    """The person's message before this one in the request the model read ("" without one)."""
    from engine.memory.correction_learner import clean_user_text

    messages = (getattr(loop, "_last_request", None) or ([],))[0] or []
    users = [m for m in messages if isinstance(m, dict) and m.get("role") == "user"
             and not str(m.get("content") or "").startswith(("[System note]", "[Context provided by the system"))]
    return clean_user_text(str(users[-2].get("content") or "")) if len(users) >= 2 else ""


def previous_exchange(loop: Any) -> str:
    """
    The person's messages of the exchange before this one: those between the two answers before this message (live
    2026-11-06 15:24: "how is it going with <friend>?" then, while she worked, "cosa vi siete dette" - both one exchange), the
    note of a message sent meanwhile left out. "" without one.
    """
    from engine.agents.loop.language_check import INTERJECTION
    from engine.memory.correction_learner import clean_user_text

    messages = [m for m in ((getattr(loop, "_last_request", None) or ([],))[0] or []) if isinstance(m, dict)
                and m.get("role") in ("user", "assistant")
                and not str(m.get("content") or "").startswith(("[System note]", "[Context provided by the system"))]
    while messages and messages[-1].get("role") == "user":
        messages.pop()                                   # this message (and any sent with it)
    while messages and messages[-1].get("role") == "assistant":
        messages.pop()
    found = []
    while messages and messages[-1].get("role") == "user":
        found.insert(0, clean_user_text(str(messages.pop().get("content") or "")).replace(INTERJECTION, "").strip())
    return "\n".join(text for text in found if text)


def music_wanted(loop: Any, request: str) -> bool:
    """Music asked to be heard: in this message, or "me la fai ascoltare" right after asking for it."""
    from engine.agents.loop.music_asked import asked

    return asked(request) or bool(HEAR_AGAIN.search(request or "") and asked(previous_request(loop)))


def wanted(loop: Any, text: str) -> tuple[str, str] | None:
    """(file, why) CarlEgid shows for this final answer; None when nothing is owed or the turn cannot tell which."""
    from engine.agents.loop.delivery_check import applies

    if not enabled(loop) or not applies(loop) or getattr(loop, FLAG, False) or TOOL not in (getattr(loop, "_tools",
                                                                                                    None) or {}):
        return None
    if getattr(loop, "harness_call", None) is not None:
        return None
    delivered = _delivered(loop)
    for path in written_files(text, _roots(loop)):
        if str(path).lower() not in delivered and path.name.lower() not in delivered:
            return str(path), WHY_LEAKED
    return None


def schedule(loop: Any, text: str) -> str:
    """Schedules show_to_user for the next step; the file's name ("" = nothing scheduled)."""
    from engine.core.ids import new_id

    found = wanted(loop, text)
    if found is None:
        return ""
    path, why = found
    setattr(loop, FLAG, True)
    loop.harness_call = {"id": new_id(), "name": TOOL, "arguments": {"kind": "file", "path": path}}
    loop.harness_note = NOTE.format(why=why, name=Path(path).name)
    logger.info("%s: CarlEgid shows %s itself", why, Path(path).name)
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("harness_show", f"{why}: CarlEgid shows {Path(path).name}", problem=True)
    return Path(path).name


__all__ = ["NOTE", "SETTING", "TOOL", "enabled", "music_wanted",
           "previous_exchange", "previous_request", "schedule", "wanted", "written_files"]
