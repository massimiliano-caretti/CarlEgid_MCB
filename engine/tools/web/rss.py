"""
RSS / Atom feeds.

  read_feed   the latest items of a feed (title, date, link, summary). Feed text is external content:
              the tool is in UNTRUSTED_TOOLS of engine/security/guards/injection_guard.py, so its output is fenced
              and scanned for injected instructions like a web page.

The parser (parse_feed) is shared with the "new item in feed" event trigger (engine/assistant/scheduler/event_triggers.py)
and with the morning briefing. It understands RSS 2.0, RSS 1.0 (RDF) and Atom with the standard library only.
No DTD ever reaches the parser: a plain legacy declaration (<!DOCTYPE rss PUBLIC "..." "...">, RSS 0.91) is removed,
any other DOCTYPE / ENTITY anywhere in the document is refused (and so are UTF-16/32 documents, where those words
would not be visible as bytes), so entity-expansion and external-entity tricks cannot be used against the parser.
Parsing runs in a worker thread, never on the event loop.
"""

from __future__ import annotations

import asyncio
import html
import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from engine.core.i18n import msg
from engine.core.platform.bounded_download import DownloadTooLarge, read_limited
from engine.core.platform.network import public_only_hooks
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

MAX_FEED_BYTES = 5 * 1024 * 1024
MAX_SUMMARY_CHARS = 400
DEFAULT_ITEMS = 10
MAX_ITEMS = 50
FEED_TIMEOUT_S = 30
# A DOCTYPE without an internal subset (no "["): only names an external DTD, which expat never loads
PLAIN_DOCTYPE = re.compile(rb"<!DOCTYPE[^\[>]*>", re.IGNORECASE)
DTD_MARKUP = re.compile(rb"<!(DOCTYPE|ENTITY)", re.IGNORECASE)
# HTML named entities many feeds write without declaring them (&nbsp;, &egrave;): each one becomes its numeric
# character reference, so one &nbsp; no longer makes the whole feed unreadable (nothing is expanded but one character)
HTML_ENTITY = re.compile(rb"&([A-Za-z][A-Za-z0-9]{1,31});")
XML_ENTITIES = {b"amp", b"lt", b"gt", b"quot", b"apos"}


def _numeric_entities(data: bytes) -> bytes:
    from html.entities import name2codepoint

    def replace(match: re.Match) -> bytes:
        name = match.group(1)
        code = name2codepoint.get(name.decode("ascii"))
        return match.group(0) if name in XML_ENTITIES or code is None else b"&#%d;" % code

    return HTML_ENTITY.sub(replace, data)
FEED_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) CarlEgid feed reader",
                "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5"}


class FeedError(ValueError):
    """The document is not a feed that can be read."""


@dataclass
class FeedItem:
    title: str
    link: str
    date: str = ""                  # ISO 8601 when the feed gives a readable date
    summary: str = ""
    id: str = ""                    # guid / id, or the link: identifies the item between checks
    enclosure: str = ""             # attached media file (podcast episode audio/video), "" when none
    enclosure_type: str = ""        # MIME type of the enclosure (audio/mpeg, video/mp4...)
    duration: str = ""              # itunes:duration of a podcast episode (seconds or h:mm:ss), as written
    categories: list[str] = field(default_factory=list)   # <category> / Atom category terms, as written
    author: str = ""                # dc:creator / author name, "" when none

    @property
    def key(self) -> str:
        return self.id or self.link or self.title


@dataclass
class Feed:
    title: str
    link: str = ""
    items: list[FeedItem] = field(default_factory=list)


def _local(tag: str) -> str:
    """Tag name without its XML namespace."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(element, *names: str):
    for child in element:
        if _local(child.tag) in names:
            return child
    return None


def _text(element, *names: str) -> str:
    child = _child(element, *names)
    return "".join(child.itertext()).strip() if child is not None else ""


def plain_text(markup: str, limit: int = MAX_SUMMARY_CHARS) -> str:
    """Readable text of an HTML fragment (summaries are often HTML), shortened."""
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", markup or "")
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


# Zone abbreviations that RSS dates use and Python's RFC 822 parser does not know (it reads them as "no zone")
ZONE_ABBREVIATIONS = {"CET": "+0100", "CEST": "+0200", "MET": "+0100", "MEST": "+0200", "WET": "+0000",
                      "WEST": "+0100", "BST": "+0100", "EET": "+0200", "EEST": "+0300", "MSK": "+0300",
                      "IST": "+0530", "JST": "+0900", "AEST": "+1000", "AEDT": "+1100", "NZST": "+1200",
                      "NZDT": "+1300", "UTC": "+0000", "Z": "+0000"}


def normalize_date(raw: str) -> str:
    """
    RFC 822 (RSS) or ISO 8601 (Atom) date -> ISO 8601 in UTC; the original text when unreadable. Zone abbreviations
    such as CEST are read with their offset; a date with no zone at all is the computer's local time (local feeds
    write local times), never UTC.
    """
    raw = (raw or "").strip()
    if not raw:
        return ""
    parsed = None
    text = re.sub(r"\s([A-Z]{1,4})$", lambda m: " " + ZONE_ABBREVIATIONS.get(m.group(1), m.group(1)), raw)
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return raw[:40]
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()             # naive = local time of this computer
    return parsed.astimezone(timezone.utc).isoformat(timespec="minutes")


def _categories(entry) -> list[str]:
    """RSS <category>text</category> and Atom <category term="..."/> of an item, without duplicates."""
    found = []
    for child in entry:
        if _local(child.tag) == "category":
            value = (child.get("term") or child.get("label") or "".join(child.itertext())).strip()
            value = value[:80]
            if value and value not in found:
                found.append(value)
    return found[:20]


def _author(entry) -> str:
    """dc:creator, RSS <author> or Atom <author><name>."""
    for child in entry:
        if _local(child.tag) in ("creator", "author"):
            name = _text(child, "name") or "".join(child.itertext()).strip()
            if name:
                return " ".join(name.split())[:120]
    return ""


def _atom_link(entry) -> str:
    links = [child for child in entry if _local(child.tag) == "link"]
    for link in links:
        if link.get("rel", "alternate") == "alternate" and link.get("href"):
            return link.get("href")
    return links[0].get("href", "") if links else ""


def _enclosure(entry) -> tuple[str, str]:
    """(url, type) of the media file attached to an item: RSS <enclosure url type> or Atom <link rel="enclosure">."""
    for child in entry:
        name = _local(child.tag)
        if name == "enclosure" and child.get("url"):
            return child.get("url", ""), child.get("type", "")
        if name == "link" and child.get("rel") == "enclosure" and child.get("href"):
            return child.get("href", ""), child.get("type", "")
    return "", ""


def parse_feed(document: str | bytes) -> Feed:
    """Feed title and items (newest first when dates are known) of an RSS 2.0, RSS 1.0 or Atom document."""
    data = document.encode("utf-8") if isinstance(document, str) else document
    if len(data) > MAX_FEED_BYTES:
        raise FeedError("feed too large")
    if b"\x00" in data:
        raise FeedError("feeds encoded in UTF-16/32 are not accepted")
    data = PLAIN_DOCTYPE.sub(b"", data, count=1)
    if DTD_MARKUP.search(data):                              # the whole document, not only its start
        raise FeedError("feeds that declare a DTD or XML entities are not accepted")
    data = _numeric_entities(data)
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise FeedError(f"not a valid feed (XML error: {exc})") from exc

    kind = _local(root.tag)
    items: list[FeedItem] = []
    if kind == "feed":                                                   # Atom
        feed = Feed(_text(root, "title"), _atom_link(root))
        for entry in (child for child in root if _local(child.tag) == "entry"):
            summary = _text(entry, "summary") or _text(entry, "content")
            items.append(FeedItem(_text(entry, "title"), _atom_link(entry),
                                  normalize_date(_text(entry, "published") or _text(entry, "updated")),
                                  plain_text(summary), _text(entry, "id"), *_enclosure(entry),
                                  categories=_categories(entry), author=_author(entry)))
    elif kind in ("rss", "RDF"):                                         # RSS 2.0 / RSS 1.0
        channel = _child(root, "channel")
        if channel is None:
            raise FeedError("RSS document without a channel")
        feed = Feed(_text(channel, "title"), _text(channel, "link"))
        # RSS 2.0: items inside the channel; RSS 1.0: items are siblings of the channel
        entries = [child for child in channel if _local(child.tag) == "item"] + \
                  [child for child in root if _local(child.tag) == "item"]
        for entry in entries:
            summary = _text(entry, "description") or _text(entry, "encoded")
            link = _text(entry, "link") or (entry.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about") or "")
            items.append(FeedItem(_text(entry, "title") or plain_text(summary, 80), link,
                                  normalize_date(_text(entry, "pubDate") or _text(entry, "date")),
                                  plain_text(summary), _text(entry, "guid"), *_enclosure(entry),
                                  duration=_text(entry, "duration"), categories=_categories(entry),
                                  author=_author(entry)))
    else:
        raise FeedError(f"not an RSS or Atom feed (root element <{kind}>)")
    if all(item.date and item.date[:4].isdigit() for item in items):
        items.sort(key=lambda item: item.date, reverse=True)
    feed.items = items
    return feed


async def fetch_feed(url: str, public_only: bool = False) -> Feed:
    """Downloads and parses a feed. public_only: users connected from the network reach only public sites."""
    if not url.startswith(("http://", "https://")):
        raise FeedError("the feed address must start with http:// or https://")
    limits = {"event_hooks": public_only_hooks()} if public_only else {}
    async with httpx.AsyncClient(timeout=FEED_TIMEOUT_S, follow_redirects=True, headers=FEED_HEADERS, **limits) as client:
        async with client.stream("GET", url) as response:
            if response.status_code >= 400:
                raise FeedError(f"the feed answered HTTP {response.status_code}")
            try:
                body = await read_limited(response, MAX_FEED_BYTES)
            except DownloadTooLarge:
                raise FeedError("feed too large") from None
    return await asyncio.to_thread(parse_feed, body)     # CPU work off the event loop


def format_items(feed: Feed, url: str, limit: int) -> str:
    lines = [f"FEED: {feed.title or url}", f"URL: {url}", ""]
    for index, item in enumerate(feed.items[:limit], 1):
        date = f" ({item.date})" if item.date else ""
        lines.append(f"{index}. {item.title}{date}")
        if item.link:
            lines.append(f"   {item.link}")
        if item.summary:
            lines.append(f"   {item.summary}")
        if item.enclosure:                                   # podcast episode: play_media(url=...) plays it
            lines.append(f"   media: {item.enclosure}")
    if not feed.items:
        lines.append("(the feed has no items)")
    return "\n".join(lines)


class ReadFeedTool(Tool):
    name = "read_feed"
    read_only = True
    group = "web"
    description = (
        "Reads an RSS or Atom feed (news, blog, podcast, releases, YouTube channel): the latest items with title, "
        "date, link, summary and podcast media. A whole item: fetch_webpage on its link."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Feed URL (often /feed, /rss, .xml)"},
            "limit": {"type": "integer", "default": DEFAULT_ITEMS, "description": f"Items, clamped 1-{MAX_ITEMS}"},
        },
        "required": ["url"],
    }
    annotations = ToolAnnotations(open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        url = str(arguments.get("url", "")).strip()
        try:
            limit = max(1, min(MAX_ITEMS, int(arguments.get("limit") or DEFAULT_ITEMS)))
        except (TypeError, ValueError):
            limit = DEFAULT_ITEMS
        await context.status(msg("Reading feed: {url}", url=url))
        try:
            feed = await fetch_feed(url, public_only=context.restricted)
        except FeedError as exc:
            return ToolResult.failure(str(exc))
        except (httpx.HTTPError, PermissionError) as exc:
            return ToolResult.failure(f"feed not reachable: {type(exc).__name__}: {exc}")
        services: SettingsView = context.services
        return ToolResult(truncate(format_items(feed, url, limit), services.settings.agent.max_tool_output_chars))
