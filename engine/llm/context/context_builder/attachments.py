"""Images and attachments in the context: encoded, described, or as text for a model without tools."""

from __future__ import annotations

import base64
import json
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Callable




# How many images (the most recent) to send as pixels to a vision model
MAX_IMAGES_IN_CONTEXT = 4
MAX_CACHED_IMAGES = 16


_IMAGE_CACHE: "OrderedDict[tuple, str]" = OrderedDict()
# encode_image also runs in worker threads (asyncio.to_thread): check-then-read and eviction under one lock, or a
# concurrent eviction raises KeyError (review 2026-10-29)
_IMAGE_CACHE_LOCK = threading.Lock()


def encode_image(path: str) -> str | None:
    """Base64 of an image, cached by path, size and modification time (it is re-sent at every step)."""
    try:
        info = Path(path).stat()
        key = (str(path), info.st_size, info.st_mtime_ns)
        with _IMAGE_CACHE_LOCK:
            if key in _IMAGE_CACHE:
                _IMAGE_CACHE.move_to_end(key)
                return _IMAGE_CACHE[key]
        data = _photo_preview(path)
        if data is None:
            data = Path(path).read_bytes()
        elif not data:
            return None                       # a photo format that cannot be converted: nothing a model could decode
        encoded = base64.b64encode(data).decode("ascii")
    except OSError:
        return None
    with _IMAGE_CACHE_LOCK:
        _IMAGE_CACHE[key] = encoded
        while len(_IMAGE_CACHE) > MAX_CACHED_IMAGES:
            _IMAGE_CACHE.popitem(last=False)
    return encoded


# The photo formats a vision model cannot open (PSD, camera RAW, EXR, HEIC): engine/formats/photos/convert.py gives its
# two functions here when it is configured at start-up, (preview(path) -> bytes | None, note(path) -> str). None (a
# profile without the formats, a bare test): every file is sent as it is.
PHOTOS: tuple[Callable[[str], bytes | None], Callable[[str], str]] | None = None


def _photo_preview(path: str) -> bytes | None:
    """A photo file's JPEG / PNG preview for the vision model (b"" = not convertible); None = sent as it is."""
    return PHOTOS[0](path) if PHOTOS is not None else None


def photo_attachment_note(path: str) -> str:
    """" | <format, size, what the model is shown>" for a photo file attached as an image ("" for other files)."""
    note = PHOTOS[1](path) if PHOTOS is not None else ""
    return f" | {note}" if note else ""


def describe_attachment_reference(file_info: dict) -> str:
    """Line of text that tells the model about the file and its path on disk."""
    if file_info.get("kind") == "preview":
        return f"[Shown to the user in the preview panel: {file_info.get('title')}]"
    if file_info.get("kind") == "media_command":          # instant player command (engine/assistant/media_player.py)
        value = f" {file_info['value']}" if file_info.get("value") else ""
        return f"[Media player command done instantly: {file_info.get('action')}{value}]"
    if file_info.get("kind") == "plan":
        return f"[Plan shown to the user for approval (plan mode), status: {file_info.get('status')}]"
    if file_info.get("kind") == "location" and file_info.get("lat") is not None:
        # Location shared by the user (phone geolocation or a channel): stable text, part of the stored message
        accuracy = f", accuracy about {file_info['accuracy_m']} m" if file_info.get("accuracy_m") is not None else ""
        label = f" ({file_info['label']})" if file_info.get("label") else ""
        return f"[Location shared by the user: latitude {file_info['lat']}, longitude {file_info['lon']}{accuracy}{label}]"
    if file_info.get("kind") == "context" and file_info.get("text"):
        # Editor context attached with an @ mention (VS Code): stable text, part of the stored user message
        label = f": {file_info['label']}" if file_info.get("label") else ""
        cut = " (truncated)" if file_info.get("truncated") else ""
        return (f"[Context attached by the user with @{file_info.get('mention') or 'context'}{label}{cut}]\n"
                f"{file_info['text']}\n[End of the attached context]")
    if file_info.get("kind") == "review_comments" and file_info.get("text"):
        # Inline comments on a diff (engine/integrations/channels/cards.py review_comments_card): the stored block
        return str(file_info["text"])
    if not file_info.get("path"):
        # Interface cards without a file (follow-up suggestions, sources, todo list, verification, arena...):
        # the model does not need them; a missing path must never break the conversation
        return ""
    line = f"[Attached file: {file_info.get('name') or Path(file_info['path']).name} | type: {file_info.get('kind')} | path: {file_info['path']}]"
    if file_info.get("description"):
        line += f"\n[Description of the content: {file_info['description']}]"
    return line


def tool_calls_as_text(tool_calls: list[dict]) -> str:
    return "\n".join(
        f"[I used the tool {c['name']} with arguments {json.dumps(c.get('arguments', {}), ensure_ascii=False)}]"
        for c in tool_calls
    )


def stored_message_as_text(stored: dict) -> str:
    """Compact text representation of a saved message (for the summaries)."""
    role = {"user": "User", "assistant": "Assistant", "tool": f"Tool {stored.get('tool_name')}"}.get(stored["role"], stored["role"])
    parts = [stored.get("content") or ""]
    if stored.get("tool_calls"):
        parts.append(tool_calls_as_text(stored["tool_calls"]))
    for att in stored.get("attachments") or []:
        parts.append(describe_attachment_reference(att))
    return f"{role}: " + "\n".join(p for p in parts if p)


# How an image the model sees is read (the owner's chat of 23 November 2026, a shoulder X-ray: a hip prosthesis named
# in a shoulder, the analysis first refused and then made): the region from the image's own marks first, then only
# what belongs to it; a medical image described for study with one disclaimer, decided once for the whole chat.
# Once per message that carries images, in the history as written (the cache prefix stays the same)
IMAGE_READING_NOTE = ("[Reading the image: first say what it shows from its own labels, text and view (a side mark, "
                      "the body part or object, the projection); name a part, an implant or a device only if it "
                      "belongs to that region. A medical image (an X-ray, a scan) is described for study with one "
                      "short line that it is no diagnosis: decide this once and keep it for the whole chat, never "
                      "refusing and then analysing, nor the reverse. Answer in your own voice, as in the rest of "
                      "the chat.]")

