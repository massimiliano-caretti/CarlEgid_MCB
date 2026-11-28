"""
Pictures made in the chat carried into an artifact (the owner, 2026-11-16: slides on Gundam "con immagini, mettine
molte", and a deck could not hold a picture generate_image had made). Two ways, both in artifact_publish:

  copied(files, context)          a file item {"path": "images/x.png", "from": "<the path a tool returned>"}: the
                                  bytes of that picture become the file (base64 for the store)
  referenced(files, context)      slides.md / index.md naming a picture of the chat (![alt](<its path>), absolute or
                                  relative as the tool printed it): the picture is copied as images/<name>, the
                                  reference rewritten; a slide holding it gets the image-text layout when it has none
                                  (Refused, with the reason, for a picture too large or not a picture)

Only THIS conversation's folders are read (data/files/<conversation_id>/ and the chat's working folder, where
generate_image and download_file write), a resolved path never leaves them (no "..", no symbolic link out), and only
raster images (PNG, JPEG, GIF, WebP, AVIF, checked by their first bytes) of at most MAX_PICTURE_BYTES.
"""

from __future__ import annotations

import base64
import os
import re
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.limits import MAX_BINARY_FILE_BYTES
from engine.core.ids import safe_child
from engine.storage.temporary_chat import chat_folder
from engine.tools.framework.base import ToolContext

MAX_PICTURE_BYTES = MAX_BINARY_FILE_BYTES          # what an artifact holds per binary file (and the editor's uploads)
MAX_PICTURES = 60                                  # copied by one publish
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
         ".webp": "image/webp", ".avif": "image/avif"}
FOLDER = "images"
MARKDOWN_ENTRIES = ("slides.md", "index.md")
# ![alt](src): src may hold spaces (a data folder under "PYTHON CODE"), or be written <like this>
REFERENCE = re.compile(r"!\[([^\]\n]*)\]\(\s*<?([^)<>\n]+?)>?\s*\)")
SERVED = ("http://", "https://", "data:", "/a/", "/api/", "blob:")
_LAYOUT = re.compile(r"^\s*<!--\s*[^>]*\blayout\s*:", re.I)
_SPLIT = re.compile(r"^\s*---\s*$")
_HEADING = re.compile(r"^ {0,3}# ")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


class Refused(ValueError):
    """A picture that may not be copied (the message names it for the model)."""


def roots(context: ToolContext) -> list[Path]:
    """The conversation's own folders a picture may come from (resolved); [] without a conversation."""
    conversation = str(getattr(context, "conversation_id", "") or "")
    paths = getattr(getattr(getattr(context, "services", None), "settings", None), "paths", None)
    if not conversation or paths is None:
        return []
    found = []
    for base, part in ((getattr(paths, "files_dir", None), "files"), (getattr(paths, "workspace_dir", None), "workspace")):
        if base is None:
            continue
        try:
            found.append(Path(os.path.realpath(safe_child(base, conversation))))        # a chat of before
            found.append(Path(os.path.realpath(chat_folder(base, conversation, part))))   # its home's media folder
        except ValueError:
            continue
    return list(dict.fromkeys(found))


def located(context: ToolContext, given: Any) -> Path | None:
    """The file `given` names inside the conversation's folders (absolute, or relative to one of them), else None."""
    text = str(given or "").strip().strip("<>\"'`")
    text = text[len("file://"):] if text.startswith("file://") else text
    if not text or "\x00" in text or text.startswith(SERVED):
        return None
    folders = roots(context)
    path = Path(text).expanduser()
    for candidate in ([path] if path.is_absolute() else [folder / path for folder in folders]):
        real = Path(os.path.realpath(candidate))
        if any(real.is_relative_to(folder) for folder in folders) and real.is_file():
            return real
    return None


def _sniffed(data: bytes) -> bool:
    return (data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a"))
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP") or data[4:12] in (b"ftypavif", b"ftypavis"))


def picture(path: Path) -> tuple[bytes, str]:
    """(bytes, type) of a raster picture of at most MAX_PICTURE_BYTES; Refused otherwise."""
    mime = TYPES.get(path.suffix.lower())
    if mime is None:
        raise Refused(f"{path.name} is not a picture (png, jpg, gif, webp, avif)")
    if path.stat().st_size > MAX_PICTURE_BYTES:
        raise Refused(f"{path.name} is too large (at most {MAX_PICTURE_BYTES // (1024 * 1024)} MB)")
    data = path.read_bytes()
    if len(data) > MAX_PICTURE_BYTES:
        raise Refused(f"{path.name} is too large (at most {MAX_PICTURE_BYTES // (1024 * 1024)} MB)")
    if not _sniffed(data):
        raise Refused(f"{path.name} is not a picture (png, jpg, gif, webp, avif)")
    return data, mime


def _free_name(name: str, taken: set[str]) -> str:
    """images/<name> with only safe characters, not yet used in this publish."""
    stem, suffix = os.path.splitext(name)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_")[:80] or "picture"
    suffix = suffix.lower() if suffix.lower() in TYPES else ".png"
    candidate, counter = f"{FOLDER}/{stem}{suffix}", 1
    while candidate in taken:
        candidate, counter = f"{FOLDER}/{stem}_{counter}{suffix}", counter + 1
    return candidate


def _entry(path: str, data: bytes, mime: str) -> dict:
    return {"path": path, "base64": base64.b64encode(data).decode("ascii"), "type": mime}


def copied(files: list[dict], context: ToolContext) -> list[dict]:
    """The items with "from" turned into the picture's bytes; Refused names the first that may not be copied."""
    taken = {str(item.get("path")) for item in files if item.get("path")}
    out = []
    for item in files:
        if item.get("from") is None or item.get("content") is not None or item.get("base64") is not None:
            out.append(item)
            continue
        found = located(context, item["from"])
        if found is None:
            raise Refused(f"{str(item['from'])[:120]}: only a picture made or downloaded in this chat can be copied")
        data, mime = picture(found)
        path = str(item.get("path") or "").strip() or _free_name(found.name, taken)
        if os.path.splitext(path)[1].lower() not in TYPES:
            path = _free_name(os.path.basename(path) or found.name, taken)
        taken.add(path)
        out.append(_entry(path, data, mime))
    return out


def _with_layout(markdown: str, lines_with_pictures: set[int]) -> str:
    """slides.md with '<!-- layout: image-text -->' on each slide holding a copied picture and no layout line."""
    lines = markdown.split("\n")
    slides, current, fenced = [], [], False
    for number, line in enumerate(lines):
        if _FENCE.match(line):
            fenced = not fenced
        starts = not fenced and (_SPLIT.match(line) or _HEADING.match(line))
        if starts and current:
            slides.append(current)
            current = []
        current.append(number)
    slides.append(current)
    insert_before = set()
    for numbers in slides:
        if lines_with_pictures & set(numbers) and not any(_LAYOUT.match(lines[at]) for at in numbers):
            heading = next((at for at in numbers if _HEADING.match(lines[at])), None)
            insert_before.add(heading + 1 if heading is not None else numbers[0] + (1 if _SPLIT.match(
                lines[numbers[0]]) else 0))
    out = []
    for number, line in enumerate(lines + [""]):
        if number in insert_before:
            out.append("<!-- layout: image-text -->")
        if number < len(lines):
            out.append(line)
    return "\n".join(out)


def referenced(files: list[dict], context: ToolContext) -> list[dict]:
    """The Markdown entry files with their chat pictures copied as images/<name> and the references rewritten."""
    if not roots(context):
        return files
    taken = {str(item.get("path")) for item in files if item.get("path")}
    given = taken.copy()
    added: dict[Path, str] = {}
    pictures: list[dict] = []
    out = []
    for item in files:
        if item.get("path") not in MARKDOWN_ENTRIES or not isinstance(item.get("content"), str):
            out.append(item)
            continue
        rows: set[int] = set()

        def swap(match: re.Match, number: int) -> str:
            src = match.group(2).strip()
            if src in given or src.startswith(SERVED) or os.path.splitext(src)[1].lower() not in TYPES:
                return match.group(0)
            found = located(context, src)
            if found is None:
                return match.group(0)
            if found not in added:
                if len(added) >= MAX_PICTURES:
                    raise Refused(f"at most {MAX_PICTURES} pictures in one publish")
                data, mime = picture(found)
                added[found] = _free_name(found.name, taken)
                taken.add(added[found])
                pictures.append(_entry(added[found], data, mime))
            rows.add(number)
            return f"![{match.group(1)}]({added[found]})"

        lines = item["content"].split("\n")
        text = "\n".join(REFERENCE.sub(lambda match, at=at: swap(match, at), line) for at, line in enumerate(lines))
        if rows and item["path"] == "slides.md":
            text = _with_layout(text, rows)
        out.append({**item, "content": text})
    return out + pictures

