"""
The files of an exported chat page: each image, video, audio or other file of a message embedded as a data: URI while
it fits the caps (one file, and the whole export), else listed with its name, size and the reason. Nothing is ever
fetched: a file is read only through the resolver the caller gives (file id -> a path on this computer it may read,
or None), so a file of another user or a missing one is listed, never embedded.

  Embedder(resolve, words, file_cap=, total_cap=)
    .attachment(card) -> html     one attachment card of a message (image / video / audio / file / preview /
                                  sources / artifact); "" for the cards that are only controls of the chat view
    .src(file_id)     -> uri|None the data: URI of a stored image (an image the message's text shows by its
                                  /api/files/<id> address), counted in the same caps
"""

from __future__ import annotations

import base64
import mimetypes
import re
from collections.abc import Callable
from html import escape
from pathlib import Path

from engine.formats.chat_export import words as w

FILE_CAP = 8 * 1024 * 1024               # one file embedded at most this big
TOTAL_CAP = 48 * 1024 * 1024             # every embedded file of one export together
SKIPPED_KINDS = frozenset({"speaker", "suggestions", "choices"})   # drawn as the label / controls of the chat view
FILE_KINDS = frozenset({"image", "video", "audio", "text", "file", "document", "pdf", "code", "data"})

SAFE_MIME = re.compile(r"^[\w.+-]+/[\w.+-]+$")
Resolver = Callable[[str], Path | None]


class Embedder:
    def __init__(self, resolve: Resolver, words: w.Words, file_cap: int = FILE_CAP, total_cap: int = TOTAL_CAP):
        self.resolve, self.words = resolve, words
        self.file_cap, self.total_cap = file_cap, total_cap
        self.used = 0
        self._uris: dict[str, tuple[str, int]] = {}      # one file shown twice is read and counted once
        self.listed: list[str] = []                       # the names left out (the page's footer counts them)

    # ------------------------------------------------------------------ data URIs

    def _uri(self, file_id: str, mime: str = "") -> tuple[str | None, int, int]:
        """(data URI or None, the file's size, the cap it is over: 0 = none; for None with no cap: missing)."""
        if file_id in self._uris:
            uri, size = self._uris[file_id]
            return uri, size, 0
        path = self.resolve(file_id) if file_id else None
        try:
            size = path.stat().st_size if path is not None else -1
        except OSError:
            size = -1
        if size < 0:
            return None, 0, 0
        if size > self.file_cap or self.used + size > self.total_cap:
            return None, size, self.file_cap if size > self.file_cap else self.total_cap
        try:
            data = path.read_bytes()
        except OSError:
            return None, 0, 0
        self.used += size
        kind = mime if SAFE_MIME.match(mime) else mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        uri = f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}"
        self._uris[file_id] = (uri, size)
        return uri, size, 0

    def src(self, file_id: str) -> str | None:
        uri, _, _ = self._uri(file_id)
        return uri if uri and uri.startswith("data:image/") else None

    # ------------------------------------------------------------------ cards

    def _left_out(self, name: str, size: int, cap: int) -> str:
        self.listed.append(name)
        text = self.words(w.OVER_CAP, name=name, size=w.file_size(size), limit=w.file_size(cap)) if cap else \
            self.words(w.UNAVAILABLE, name=name)
        return f'<li class="file left-out">{escape(text)}</li>'

    def _file(self, card: dict) -> str:
        name = str(card.get("name") or card.get("title") or "file")
        mime = str(card.get("mime") or mimetypes.guess_type(name)[0] or "")
        uri, size, cap = self._uri(str(card.get("id") or ""), mime)
        if uri is None:
            return self._left_out(name, size, cap)
        label = escape(name)
        if mime.startswith("image/"):
            return f'<li class="file"><figure><img src="{uri}" alt="{label}"><figcaption>{label}</figcaption></figure></li>'
        if mime.startswith("video/"):
            return f'<li class="file"><video controls preload="metadata" src="{uri}"></video><span>{label}</span></li>'
        if mime.startswith("audio/"):
            return f'<li class="file"><audio controls preload="metadata" src="{uri}"></audio><span>{label}</span></li>'
        text = escape(self.words(w.DOWNLOAD, name=name, size=w.file_size(size)))
        return f'<li class="file"><a download="{label}" href="{uri}">{text}</a></li>'

    def _sources(self, card: dict) -> str:
        links = []
        for item in card.get("items") or []:
            url = str((item or {}).get("url") or "")
            if not url.startswith(("http://", "https://")):
                continue
            title = escape(str(item.get("title") or url))
            links.append(f'<li><a href="{escape(url, quote=True)}" rel="noopener noreferrer">{title}</a></li>')
        if not links:
            return ""
        return f'<li class="sources"><span>{escape(self.words(w.SOURCES))}</span><ol>{"".join(links)}</ol></li>'

    def attachment(self, card: dict) -> str:
        if not isinstance(card, dict):
            return ""
        kind = str(card.get("kind") or "")
        if kind in SKIPPED_KINDS:
            return ""
        if kind == "sources":
            return self._sources(card)
        if kind == "artifact":
            title = str(card.get("title") or card.get("artifact_kind") or "")
            named = w.artifact_words(card.get("artifact_kind"))
            return f'<li class="artifact">{escape(self.words(named, title=title))}</li>'
        if kind == "preview":
            if isinstance(card.get("file"), dict):
                return self._file(card["file"])
            url = str(card.get("source_url") or "")
            label = escape(str(card.get("title") or card.get("name") or url))
            if url.startswith(("http://", "https://")):
                return f'<li class="link"><a href="{escape(url, quote=True)}" rel="noopener noreferrer">{label}</a></li>'
            return f'<li class="link">{label}</li>'
        if card.get("id") and (kind in FILE_KINDS or card.get("mime")):
            return self._file(card)
        name = card.get("name") or card.get("title")
        return f'<li class="link">{escape(str(name))}</li>' if name else ""
