"""
The news sources the user follows: an editable list of public RSS / Atom feeds, kept in data/society/sources.json.

A source is ONE feed of an outlet (Corriere della Sera publishes one feed per section, so it is several sources with
the same `outlet`): the digest groups and compares stories by outlet. The defaults are the outlets the user chose; a
source is added only when the user adds it (tool news_sources, Settings > News sources, or an OPML import), and every
source is always shown with its name. Removing a source only edits this list: it never touches a user file.

OPML (the standard exchange format of feed readers): import_opml() reads <outline xmlUrl=...> entries (a parent
outline without xmlUrl names the outlet, the `category` attribute gives topic hints) with the same safety rules as the
feed parser (no DTD / entities); export_opml() writes OPML 2.0 with one folder per outlet.
"""

from __future__ import annotations

import json
import re
import threading
import xml.etree.ElementTree as ElementTree
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import quoteattr

from engine.tools.web.rss import DTD_MARKUP, PLAIN_DOCTYPE

MAX_SOURCES = 200
MAX_OPML_BYTES = 2 * 1024 * 1024
SOURCES_FILE = "sources.json"


class SourceError(ValueError):
    """A source or an OPML document that cannot be used."""


@dataclass
class Source:
    id: str                                   # slug, unique: "corriere-politica"
    name: str                                 # shown everywhere: "Corriere della Sera — Politica"
    outlet: str                               # the newspaper: stories are compared across outlets
    url: str                                  # the public feed
    topics: list[str] = field(default_factory=list)   # topic hints (engine/domains/humanities/society/topics.py names)
    local: bool = False                       # local news of the user's area
    enabled: bool = True
    note: str = ""                            # e.g. "may refuse automated readers"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Source":
        url = str(data.get("url") or "").strip()
        name = " ".join(str(data.get("name") or url).split())[:120]
        outlet = " ".join(str(data.get("outlet") or name).split())[:80]
        topics = [str(t).strip().lower()[:40] for t in (data.get("topics") or []) if str(t).strip()][:10]
        return cls(slug(str(data.get("id") or name)), name, outlet, url, topics, bool(data.get("local")),
                   bool(data.get("enabled", True)), str(data.get("note") or "")[:200])


def slug(text: str) -> str:
    import unicodedata

    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:60] or "source"


def _check_url(url: str) -> str:
    url = url.strip()
    if not re.match(r"^https?://[^\s/]+\.[^\s]+$", url):
        raise SourceError(f"not a feed address (it must start with http:// or https://): {url[:200]!r}")
    return url


# National outlets (public feeds, checked on 2026-10-10). Corriere della Sera publishes per-section feeds (its old
# homepage feed is no longer updated); Fanpage may answer HTTP 403 to automated readers. The user's LOCAL newspapers
# are personal (D83): they come from society.local_sources in config/settings.local.yaml (local_sources()).
DEFAULT_SOURCES: tuple[Source, ...] = (
    Source("il-fatto-quotidiano", "Il Fatto Quotidiano", "Il Fatto Quotidiano", "https://www.ilfattoquotidiano.it/feed/"),
    Source("domani", "Domani", "Domani", "https://www.editorialedomani.it/rss"),
    Source("fanpage", "Fanpage", "Fanpage", "https://www.fanpage.it/feed/",
           note="may refuse automated readers (HTTP 403): then search its site with web_search"),
    Source("corriere-politica", "Corriere della Sera — Politica", "Corriere della Sera",
           "https://www.corriere.it/dynamic-feed/rss/section/Politica.xml", ["politics"]),
    Source("corriere-cronache", "Corriere della Sera — Cronache", "Corriere della Sera",
           "https://www.corriere.it/dynamic-feed/rss/section/Cronache.xml", ["crime"]),
    Source("corriere-esteri", "Corriere della Sera — Esteri", "Corriere della Sera",
           "https://www.corriere.it/dynamic-feed/rss/section/Esteri.xml", ["world"]),
    Source("corriere-economia", "Corriere della Sera — Economia", "Corriere della Sera",
           "https://www.corriere.it/dynamic-feed/rss/section/Economia.xml", ["economy"]),
    Source("la-repubblica", "la Repubblica", "la Repubblica", "https://www.repubblica.it/rss/homepage/rss2.0.xml"),
    Source("gazzetta-dello-sport", "La Gazzetta dello Sport", "La Gazzetta dello Sport",
           "https://www.gazzetta.it/dynamic-feed/rss/section/last.xml", ["sport"]),
    Source("rolling-stone-italia", "Rolling Stone Italia", "Rolling Stone Italia", "https://www.rollingstone.it/feed/",
           ["music", "culture"]),
)


def local_sources(society_settings: Any) -> list[Source]:
    """The user's local newspapers from society.local_sources ([{name, url}]), as local sources (bad entries skipped)."""
    found = []
    for row in getattr(society_settings, "local_sources", None) or []:
        if not isinstance(row, dict) or not str(row.get("url") or "").strip():
            continue
        try:
            url = _check_url(str(row["url"]))
        except SourceError:
            continue
        found.append(Source.from_dict({**row, "url": url, "local": True, "topics": row.get("topics") or ["local"]}))
    return found


class SourceStore:
    """data/society/sources.json (the defaults until the user changes something)."""

    def __init__(self, folder: Path, local_defaults: list[Source] | tuple[Source, ...] = ()):
        self._path = folder / SOURCES_FILE
        self._lock = threading.Lock()
        self._local_defaults = list(local_defaults)          # the user's local newspapers (society.local_sources)

    @property
    def path(self) -> Path:
        return self._path

    def list(self) -> list[Source]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            rows = data.get("sources") if isinstance(data, dict) else None
        except (OSError, ValueError):
            rows = None
        if not isinstance(rows, list):
            return self.defaults()
        found = []
        for row in rows:
            if isinstance(row, dict) and row.get("url"):
                found.append(Source.from_dict(row))
        return found

    def save(self, sources: list[Source]) -> list[Source]:
        unique: dict[str, Source] = {}
        urls = set()
        for source in sources[:MAX_SOURCES]:
            _check_url(source.url)
            if source.url in urls:
                continue
            base, number = source.id, 2
            while source.id in unique:
                source.id = f"{base}-{number}"
                number += 1
            unique[source.id] = source
            urls.add(source.url)
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._path.with_name(self._path.name + ".tmp")
            temporary.write_text(json.dumps({"version": 1, "sources": [s.to_dict() for s in unique.values()]},
                                            ensure_ascii=False, indent=1), encoding="utf-8")
            temporary.replace(self._path)
        return list(unique.values())

    def add(self, name: str, url: str, outlet: str = "", topics: list[str] | None = None,
            local: bool = False) -> Source:
        sources = self.list()
        url = _check_url(url)
        if any(s.url == url for s in sources):
            raise SourceError(f"this feed is already in the list: {url}")
        if len(sources) >= MAX_SOURCES:
            raise SourceError(f"at most {MAX_SOURCES} sources")
        source = Source.from_dict({"name": name or url, "url": url, "outlet": outlet or name, "topics": topics or [],
                                   "local": local})
        saved = self.save(sources + [source])
        return saved[-1]

    def find(self, wanted: str, sources: list[Source] | None = None) -> list[Source]:
        """Sources whose id, name or outlet matches `wanted` (case-insensitive, accents ignored)."""
        key = slug(wanted)
        sources = self.list() if sources is None else sources
        exact = [s for s in sources if key in (s.id, slug(s.name), slug(s.outlet))]
        return exact or [s for s in sources if key and (key in s.id or key in slug(s.outlet))]

    def remove(self, wanted: str) -> list[Source]:
        sources = self.list()
        gone = self.find(wanted, sources)
        if not gone:
            raise SourceError(f"no source called {wanted!r}")
        self.save([s for s in sources if s not in gone])
        return gone

    def set_enabled(self, wanted: str, enabled: bool) -> list[Source]:
        sources = self.list()
        changed = self.find(wanted, sources)
        if not changed:
            raise SourceError(f"no source called {wanted!r}")
        for source in changed:
            source.enabled = enabled
        self.save(sources)
        return changed

    def defaults(self) -> list[Source]:
        """The default sources: the national outlets with the user's local newspapers (society.local_sources)."""
        urls = {s.url for s in DEFAULT_SOURCES}
        local = [s for s in self._local_defaults if s.url not in urls]
        return [Source(**asdict(s)) for s in (*DEFAULT_SOURCES[:1], *local, *DEFAULT_SOURCES[1:])]

    def reset(self) -> list[Source]:
        return self.save(self.defaults())


# --------------------------------------------------------------------------- #
# OPML
# --------------------------------------------------------------------------- #

def parse_opml(document: str | bytes) -> list[Source]:
    """The feeds of an OPML document (nested folders name the outlet). SourceError when it is not OPML."""
    data = document.encode("utf-8") if isinstance(document, str) else document
    if len(data) > MAX_OPML_BYTES:
        raise SourceError("OPML file too large")
    if b"\x00" in data:
        raise SourceError("OPML files encoded in UTF-16/32 are not accepted")
    data = PLAIN_DOCTYPE.sub(b"", data, count=1)
    if DTD_MARKUP.search(data):
        raise SourceError("OPML files that declare a DTD or XML entities are not accepted")
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise SourceError(f"not a valid OPML file (XML error: {exc})") from exc
    if root.tag.rsplit("}", 1)[-1].lower() != "opml":
        raise SourceError("not an OPML file (no <opml> root)")
    body = next((c for c in root if c.tag.rsplit("}", 1)[-1] == "body"), None)
    found: list[Source] = []

    def walk(element, folder: str) -> None:
        for outline in element:
            if outline.tag.rsplit("}", 1)[-1] != "outline":
                continue
            title = (outline.get("title") or outline.get("text") or "").strip()
            url = (outline.get("xmlUrl") or outline.get("xmlurl") or "").strip()
            if url:
                topics = [t.strip().strip("/").lower() for t in re.split(r"[,]", outline.get("category") or "")
                          if t.strip().strip("/")]
                local = "local" in topics or (outline.get("local") or "").lower() == "true"
                try:
                    _check_url(url)
                except SourceError:
                    continue
                found.append(Source.from_dict({"name": title or url, "url": url,
                                               "outlet": outline.get("outlet") or folder or title, "topics": topics,
                                               "local": local,
                                               "enabled": outline.get("carlegidEnabled") != "false"}))
            walk(outline, title if not url else folder)

    walk(body if body is not None else root, "")
    if not found:
        raise SourceError("the OPML file lists no feed (<outline xmlUrl=...>)")
    return found[:MAX_SOURCES]


def merge(current: list[Source], incoming: list[Source]) -> tuple[list[Source], list[Source]]:
    """current + the incoming feeds not already there (by address): (the merged list, the ones added)."""
    urls = {s.url for s in current}
    added = []
    for source in incoming:
        if source.url not in urls:
            urls.add(source.url)
            added.append(source)
    return current + added, added


def export_opml(sources: list[Source], title: str = "CarlEgid news sources") -> str:
    """OPML 2.0, one folder per outlet (the topics in the category attribute)."""
    now = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<opml version="2.0">', "  <head>",
             f"    <title>{_escape(title)}</title>", f"    <dateCreated>{now}</dateCreated>", "  </head>", "  <body>"]
    outlets: dict[str, list[Source]] = {}
    for source in sources:
        outlets.setdefault(source.outlet or source.name, []).append(source)
    for outlet, feeds in outlets.items():
        lines.append(f"    <outline text={quoteattr(outlet)} title={quoteattr(outlet)}>")
        for source in feeds:
            topics = ",".join(source.topics + (["local"] if source.local and "local" not in source.topics else []))
            attributes = (f'type="rss" text={quoteattr(source.name)} title={quoteattr(source.name)} '
                          f"xmlUrl={quoteattr(source.url)}")
            if topics:
                attributes += f" category={quoteattr(topics)}"
            if not source.enabled:
                attributes += ' carlegidEnabled="false"'
            lines.append(f"      <outline {attributes}/>")
        lines.append("    </outline>")
    lines += ["  </body>", "</opml>", ""]
    return "\n".join(lines)


def _escape(text: str) -> str:
    return quoteattr(text)[1:-1]
