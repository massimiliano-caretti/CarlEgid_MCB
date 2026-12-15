"""
What fetch_webpage keeps of a download (RG-4): a short memory of the pages it fetched, and the files that are not pages.

  cached(url, ...) / remember(url, ..., fetched, ttl)
                  the same address fetched again within web.page_cache_minutes (15) is read from memory: a second
                  question on a long page costs no download. The server's Cache-Control wins when it allows less
                  (no-store / no-cache / max-age=0: never kept; max-age=N: N seconds at most), so a departures board or
                  a price page is fetched again. One memory per kind of caller (the owner, a user connected from the
                  network: a page the owner reached on the home network is never served to a network user) and per
                  way of reading (rendered with JavaScript or not). At most CACHE_MAX_CHARS characters in all.
  retrieved()     the time the page being formatted was really fetched (page_markdown's "Retrieved:" line): a page
                  read from memory never says it was fetched now.
  save_binary(response, ...)
                  a response that is not a text page (web.save_binary on): streamed into the chat's files, at most
                  BINARY_MAX_BYTES, never over an earlier file, registered as the chat's file from the web.

Pure bookkeeping and one stream: the network request itself is web.py's (FetchWebpageTool).
"""

from __future__ import annotations

import contextlib
import logging
import re
import time
import uuid
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from engine.core.service_views import ChatWorkspace

logger = logging.getLogger(__name__)

CACHE_MAX_CHARS = 24_000_000          # all the pages kept together (~6 pages at the 4 MB cap, many usual ones)
CACHE_MAX_ENTRIES = 64
BINARY_MAX_BYTES = 100 * 1024 ** 2    # a larger file: download_file (2 GB)
MAX_AGE = re.compile(r"(?:^|,)\s*(?:s-)?max-age\s*=\s*\"?(\d+)", re.IGNORECASE)
NO_STORE = re.compile(r"(?:^|,)\s*(no-store|no-cache|private)\b", re.IGNORECASE)


@dataclass
class Fetched:
    """One download: kind html | text | pdf (text holds the page or the PDF's text)."""
    url: str                                  # the final address (after redirects)
    kind: str
    content_type: str = ""
    text: str = ""
    title: str = ""
    at: float = field(default_factory=time.time)
    from_cache: bool = False


_cache: OrderedDict[tuple[str, bool, bool], tuple[float, Fetched]] = OrderedDict()
_retrieved: ContextVar[float | None] = ContextVar("page_retrieved", default=None)


# --------------------------------------------------------------------------- #
# The memory of the pages
# --------------------------------------------------------------------------- #
def ttl(settings: Any, cache_control: str = "") -> float:
    """Seconds a page may be kept: web.page_cache_minutes, less when the server's Cache-Control allows less."""
    minutes = float(getattr(getattr(settings, "web", None), "page_cache_minutes", 15) or 0)
    seconds = max(0.0, minutes * 60)
    if NO_STORE.search(cache_control or ""):
        return 0.0
    found = MAX_AGE.search(cache_control or "")
    return min(seconds, float(found.group(1))) if found else seconds


def _size(fetched: Fetched) -> int:
    return len(fetched.text) + len(fetched.title)


def cached(url: str, restricted: bool, rendered: bool) -> Fetched | None:
    """The page kept for this address and kind of caller, None when absent or expired (an expired one is dropped)."""
    key = (url.strip(), bool(restricted), bool(rendered))
    entry = _cache.get(key)
    if entry is None:
        return None
    expires, fetched = entry
    if time.time() >= expires:
        _cache.pop(key, None)
        return None
    _cache.move_to_end(key)
    return Fetched(**{**fetched.__dict__, "from_cache": True})


def remember(url: str, restricted: bool, rendered: bool, fetched: Fetched, seconds: float) -> None:
    """Keeps a page for `seconds` (0 or a page larger than the whole memory: not kept)."""
    if seconds <= 0 or fetched.kind not in ("html", "text", "pdf") or _size(fetched) > CACHE_MAX_CHARS // 2:
        return
    key = (url.strip(), bool(restricted), bool(rendered))
    _cache[key] = (time.time() + seconds, fetched)
    _cache.move_to_end(key)
    now = time.time()
    for old in [k for k, (expires, _) in _cache.items() if expires <= now]:
        _cache.pop(old, None)
    while len(_cache) > CACHE_MAX_ENTRIES or sum(_size(f) for _, f in _cache.values()) > CACHE_MAX_CHARS:
        _cache.popitem(last=False)


def reset() -> None:
    _cache.clear()


@contextlib.contextmanager
def retrieved_at(fetched: Fetched) -> Iterator[None]:
    """Inside this block the saved page says when it was really fetched."""
    token = _retrieved.set(fetched.at if fetched.from_cache else None)
    try:
        yield
    finally:
        _retrieved.reset(token)


def retrieved() -> datetime:
    at = _retrieved.get()
    return datetime.fromtimestamp(at) if at else datetime.now()


def cache_note(fetched: Fetched) -> str:
    """One line for a page read from memory ("" for a fresh download)."""
    if not fetched.from_cache:
        return ""
    minutes = max(0, int((time.time() - fetched.at) // 60))
    return f"FETCHED: {minutes} min ago (a copy kept by CarlEgid; fetched again after web.page_cache_minutes)\n"


# --------------------------------------------------------------------------- #
# Files that are not pages
# --------------------------------------------------------------------------- #
def binary_name(url: str, content_type: str) -> str:
    """A file name for a download: the address's last segment, else "download" with the type's extension."""
    import mimetypes
    from urllib.parse import unquote, urlparse

    from engine.storage.file_store import safe_filename

    name = unquote(Path(urlparse(url).path).name).strip()
    if not Path(name).suffix:
        extension = mimetypes.guess_extension(content_type.split(";")[0].strip().lower()) or ".bin"
        name = f"{name or 'download'}{extension}"
    return safe_filename(name)


async def _chunks(response: Any, body: bytes | None):
    if body is not None:
        yield body
        return
    async for chunk in response.aiter_bytes():
        yield chunk


async def not_a_page(response: Any, context: Any, url: str, content_type: str, body: bytes | None = b"") -> Any:
    """
    fetch_webpage's result for a file that is not a text page: saved to the chat's files with web.save_binary, else
    refused as before. body: b"" = still to be streamed; None = read already but cut (too large to keep).
    """
    from engine.core.platform.bounded_download import DownloadTooLarge
    from engine.tools.framework.base import ToolResult

    services: ChatWorkspace = context.services
    kind = content_type or "no content type"
    refusal = f"The resource is not a text page ({kind}). Use download_file to save it."
    if not getattr(getattr(services.settings, "web", None), "save_binary", False) \
            or getattr(services, "files", None) is None or not context.conversation_id:
        return ToolResult.failure(refusal)
    too_large = f"{refusal} It is over {BINARY_MAX_BYTES // 1024 ** 2} MB."
    if body is None:
        return ToolResult.failure(too_large)
    try:
        path, size = await save_binary(response, services, context.conversation_id, url, content_type, body or None)
    except DownloadTooLarge:
        return ToolResult.failure(too_large)
    return ToolResult(f"Not a text page ({kind}): the file was saved to {path} ({size / 1024:.1f} KB). Read it with "
                      "inspect_file or read_file.", files=[path])


async def save_binary(response: Any, services: ChatWorkspace, conversation_id: str, url: str, content_type: str,
                      body: bytes | None = None) -> tuple[Path, int]:
    """
    Streams the body into the chat's files (at most BINARY_MAX_BYTES; DownloadTooLarge otherwise) and registers it:
    (path, size). body: the whole body when it was read already (a scanned PDF). The partial file is removed on any
    failure; an earlier file of the same name is never replaced.
    """
    from engine.core.platform.bounded_download import DownloadTooLarge, declared_size
    from engine.storage.output_names import free_sibling

    files = services.files
    folder = files.conversation_dir(conversation_id)
    declared = declared_size(response)
    if declared is not None and declared > BINARY_MAX_BYTES:
        raise DownloadTooLarge(BINARY_MAX_BYTES, declared)
    partial = folder / f".fetch-{uuid.uuid4().hex}.part"
    size = 0
    try:
        with partial.open("wb") as handle:
            async for chunk in _chunks(response, body):
                size += len(chunk)
                if size > BINARY_MAX_BYTES:
                    raise DownloadTooLarge(BINARY_MAX_BYTES, size)
                handle.write(chunk)
        target = free_sibling(folder / binary_name(url, content_type))
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    files.register(conversation_id, target, origin="web")
    guard_store = getattr(services, "guard", None)        # read later with read_file: external content
    guard = guard_store.for_conversation(conversation_id) if hasattr(guard_store, "for_conversation") else None
    if hasattr(guard, "register_external_path"):
        guard.register_external_path(target)
    return target, size


__all__ = ["BINARY_MAX_BYTES", "Fetched", "cache_note", "cached", "remember", "reset", "not_a_page", "retrieved",
           "retrieved_at", "save_binary", "ttl"]
