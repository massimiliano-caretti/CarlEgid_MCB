"""
Reading the user's news sources: every contact is DECLARED through the domain-agent online helper
(engine/domains/framework/online.py ensure_online) before it happens, with the name of the outlet.

The feeds are public, anonymous reads (consent=False: a status line, no dialog). Each feed is downloaded with a size
cap (network users' turns reach only public sites) and parsed by CarlEgid's own safe parser
(engine/tools/web/rss.py parse_feed: RSS 2.0 / 1.0 / Atom, no DTD or entities). When that parser refuses a malformed
feed and the optional `feedparser` library is installed in CarlEgid's environment, feedparser gets a second try (never
for a feed refused because it declares a DTD). A source that cannot be read is reported by name: never skipped
silently, never replaced by made-up items.
"""

from __future__ import annotations

import asyncio
import importlib.util
import time
from dataclasses import dataclass
from typing import Any

import httpx

from engine.domains.framework.spec import OnlineService
from engine.domains.humanities.society.sources import Source
from engine.tools.web.rss import (DTD_MARKUP, FEED_HEADERS, FEED_TIMEOUT_S, MAX_FEED_BYTES, Feed, FeedError,
                                    FeedItem, normalize_date, parse_feed, plain_text)

# The online services of the Society & Culture agent (declared in its AGENT and to the user at every use)
NEWS_FEEDS = OnlineService("news_feeds", "News feeds (the outlets you follow)",
                           "public RSS / Atom feeds of the newspapers in your source list", consent=False,
                           note="only public content; links to the originals")
NEWS_ARTICLES = OnlineService("news_articles", "News articles (public pages)",
                              "the public text of one article, to summarise it with a link to the original",
                              consent=False, note="paywalled content is never read: only its public summary")
STRIKES_FEED = OnlineService("mit_strikes", "Strikes calendar (Ministry of Infrastructure and Transport)",
                             "the official list of the announced strikes (scioperi.mit.gov.it)", consent=False)

PARALLEL_FEEDS = 4


@dataclass
class SourceResult:
    source: Source
    feed: Feed | None = None
    error: str = ""


def has_feedparser() -> bool:
    return importlib.util.find_spec("feedparser") is not None


async def download(url: str, public_only: bool, cap: int = MAX_FEED_BYTES, headers: dict | None = None) -> bytes:
    """The body of a public URL, at most `cap` bytes (FeedError on HTTP errors or when it is larger)."""
    from engine.core.platform.bounded_download import DownloadTooLarge, read_limited
    from engine.core.platform.network import public_only_hooks

    if not url.startswith(("http://", "https://")):
        raise FeedError("the address must start with http:// or https://")
    limits = {"event_hooks": public_only_hooks()} if public_only else {}
    async with httpx.AsyncClient(timeout=FEED_TIMEOUT_S, follow_redirects=True, headers=headers or FEED_HEADERS,
                                 **limits) as client:
        async with client.stream("GET", url) as response:
            if response.status_code >= 400:
                raise FeedError(f"the site answered HTTP {response.status_code}")
            try:
                return await read_limited(response, cap)
            except DownloadTooLarge:
                raise FeedError("document too large") from None


def parse_with_fallback(data: bytes) -> Feed:
    """CarlEgid's parser; feedparser (when installed) for a malformed feed CarlEgid's parser refuses."""
    try:
        return parse_feed(data)
    except FeedError:
        if DTD_MARKUP.search(data) or not has_feedparser():
            raise
    return feedparser_feed(data)


def feedparser_feed(data: bytes) -> Feed:
    import feedparser                                            # optional (dependency "feedparser")

    parsed = feedparser.parse(data)
    if not parsed.entries:
        raise FeedError("not a readable feed (feedparser found no items)")
    feed = Feed(str(parsed.feed.get("title", "")), str(parsed.feed.get("link", "")))
    for entry in parsed.entries:
        date = normalize_date(str(entry.get("published") or entry.get("updated") or ""))
        feed.items.append(FeedItem(str(entry.get("title", "")), str(entry.get("link", "")), date,
                                   plain_text(str(entry.get("summary", ""))), str(entry.get("id", "")),
                                   categories=[str(t.get("term", "")) for t in entry.get("tags", []) if t.get("term")],
                                   author=str(entry.get("author", ""))))
    return feed


async def read_source(context: Any, source: Source) -> SourceResult:
    from engine.domains.framework.online import ensure_online

    refusal = await ensure_online(context, NEWS_FEEDS, f"feed of {source.name}")
    if refusal:
        return SourceResult(source, error=refusal)
    try:
        data = await download(source.url, public_only=bool(getattr(context, "restricted", False)))
        return SourceResult(source, await asyncio.to_thread(parse_with_fallback, data))
    except FeedError as exc:
        return SourceResult(source, error=str(exc))
    except (httpx.HTTPError, PermissionError, OSError) as exc:
        return SourceResult(source, error=f"not reachable ({type(exc).__name__})")


async def read_sources(context: Any, sources: list[Source]) -> list[SourceResult]:
    """Every source, a few at a time, in the order given."""
    gate = asyncio.Semaphore(PARALLEL_FEEDS)

    async def one(source: Source) -> SourceResult:
        async with gate:
            return await read_source(context, source)
    return list(await asyncio.gather(*(one(source) for source in sources)))


# Items of the last digest of each chat, reused by the comparison for a while (no second download of every feed)
CACHE_SECONDS = 30 * 60
_recent: dict[str, tuple[float, list, list]] = {}


def remember(conversation_id: str, items: list, errors: list, everything: list | None = None,
             hours: float = 0) -> None:
    """items: what the digest showed (its story numbers); everything: all that was read, before the topic and
    preference filters (news_compare searches it, not a filtered digest) (review 2026-10-29)."""
    if len(_recent) > 50:
        for key in sorted(_recent, key=lambda k: _recent[k][0])[:25]:
            _recent.pop(key, None)
    _recent[conversation_id] = (time.time(), items, errors, items if everything is None else everything,
                                float(hours or 0))


def recalled(conversation_id: str, everything: bool = False, hours: float = 0) -> tuple[list, list] | None:
    """The last digest's items; None when there is none, it is old, or a wider window (hours) is asked than it read
    (0 = any window; a digest with no limit covers every window)."""
    entry = _recent.get(conversation_id)
    covered = not hours or not entry or not entry[4] or float(hours) <= entry[4]
    if entry and covered and time.time() - entry[0] < CACHE_SECONDS:
        return entry[3] if everything else entry[1], entry[2]
    return None
