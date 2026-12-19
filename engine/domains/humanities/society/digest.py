"""
The news DIGEST: the items of the user's sources grouped by topic, each with its outlet, date and link.

build_items() turns the feeds into NewsItems (topic and opinion computed by engine/domains/humanities/society/topics.py, items older
than the window dropped, items without a date kept); apply_preferences() drops the muted topics / words and marks the
followed ones; make_digest() adds the stories told by several outlets (engine/domains/humanities/society/stories.py). The renderers
write it as Markdown (the chat), JSON / CSV (files) and as plain spoken text (the audio digest: no links, no
markup, the outlet named for every headline). Opinion pieces are always listed apart from the news.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from engine.domains.humanities.society.sources import Source
from engine.domains.humanities.society.stories import NewsItem, group_stories, story_label
from engine.domains.humanities.society.topics import TOPICS, classify, is_opinion, mentions, topic_id
from engine.tools.web.rss import Feed

MAX_PER_TOPIC = 12
# The trailer some WordPress feeds append to every summary ("[…] L'articolo X proviene da Y.")
TRAILER = re.compile(r"\s*(\[(…|\.\.\.)\]\s*L['’]articolo\s.*|L['’]articolo\s.{0,400}?\sproviene da\s.*)$", re.DOTALL)

# Spoken headings of the audio digest (the feeds of the default sources are Italian)
SPOKEN = {
    "it": {"intro": "Ecco le notizie", "from": "da", "opinions": "Commenti e opinioni", "end": "Fine delle notizie.",
           "topics": {"local": "Notizie locali", "politics": "Politica", "world": "Esteri", "economy": "Economia e lavoro",
                      "crime": "Cronaca e giustizia", "consumer": "Consumatori", "health": "Salute",
                      "science_tech": "Scienza e tecnologia", "environment": "Ambiente", "school": "Scuola",
                      "rights": "Diritti e società", "sport": "Sport", "culture": "Cultura",
                      "entertainment": "Cinema e TV", "music": "Musica", "games": "Fumetti e giochi",
                      "lifestyle": "Stili di vita", "gossip": "Personaggi", "podcasts": "Podcast",
                      "other": "Altre notizie"}},
    "en": {"intro": "Here is the news", "from": "from", "opinions": "Comment and opinion", "end": "End of the news.",
           "topics": dict(TOPICS)},
}


@dataclass
class Preferences:
    followed_topics: list[str] = field(default_factory=list)
    followed_words: list[str] = field(default_factory=list)
    muted_topics: list[str] = field(default_factory=list)
    muted_words: list[str] = field(default_factory=list)


@dataclass
class Digest:
    items: list[NewsItem]
    stories: list[list[NewsItem]]
    read: list[str]                       # the sources read
    failed: list[tuple[str, str]]         # (source, why) that could not be read
    muted: int = 0                        # items hidden by the muted topics / words
    generated_at: str = ""
    hours: float = 0


def _parse_date(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


AUDIO_SUFFIXES = (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".oga", ".wav", ".flac")
WEEK_HOURS = 168


def is_audio(url: str, mime: str = "") -> bool:
    """A feed enclosure that is an audio file (a podcast episode)."""
    if not url:
        return False
    if str(mime or "").lower().startswith("audio/"):
        return True
    return str(url).lower().split("?", 1)[0].endswith(AUDIO_SUFFIXES)


def build_items(pairs: list[tuple[Source, Feed]], hours: float = 24, per_source: int = 20,
                now: datetime | None = None) -> list[NewsItem]:
    """NewsItems of the feeds: the newest `per_source` of each, within the last `hours` (0 = no limit)."""
    from engine.tools.web.extended_search import canonical

    now = now or datetime.now(timezone.utc)
    since = now - timedelta(hours=hours) if hours else None
    found: list[NewsItem] = []
    seen_links: set[str] = set()
    for source, feed in pairs:
        taken = 0
        for entry in feed.items:
            if taken >= per_source:
                break
            when = _parse_date(entry.date)
            if since and when and when < since:
                continue
            if since and when is None and entry.date.strip():
                continue                  # an unreadable date: its age is unknown, never inside a time window
            # one article, one item: the same link with tracking parameters (utm_*, fbclid...), "www." or a fragment
            # is the same page (extended_search.canonical)
            key = canonical(entry.link) if entry.link else ""
            if not entry.title.strip() or (key and key in seen_links):
                continue
            seen_links.add(key)
            summary = TRAILER.sub(" […]", entry.summary).strip()
            topic = classify(entry.title, summary, entry.link, entry.categories, source.topics)
            item = NewsItem(source.name, source.outlet, " ".join(entry.title.split()), entry.link, entry.date,
                            summary, topic, opinion=is_opinion(entry.title, entry.link, entry.categories),
                            categories=list(entry.categories), author=entry.author)
            if is_audio(getattr(entry, "enclosure", ""), getattr(entry, "enclosure_type", "")):
                item.audio, item.topic = entry.enclosure, "podcasts"     # an episode, whatever its subject
            if source.local:
                item.local, item.subtopic, item.topic = True, item.topic, "local"
            found.append(item)
            taken += 1
    return found


def apply_preferences(items: list[NewsItem], preferences: Preferences) -> tuple[list[NewsItem], int]:
    """(the items kept, how many were muted); followed items carry what they match."""
    muted_topics = {topic_id(t) or t for t in preferences.muted_topics}
    followed_topics = {topic_id(t) or t for t in preferences.followed_topics}
    kept, muted = [], 0
    for item in items:
        text = f"{item.title} {item.summary}"
        if item.topic in muted_topics or item.subtopic in muted_topics or mentions(text, preferences.muted_words):
            muted += 1
            continue
        item.followed = sorted({t for t in (item.topic, item.subtopic) if t in followed_topics}
                               | set(mentions(text, preferences.followed_words)))
        kept.append(item)
    return kept, muted


def make_digest(items: list[NewsItem], read: list[str], failed: list[tuple[str, str]], muted: int = 0,
                hours: float = 0, now: datetime | None = None) -> Digest:
    news = [item for item in items if not item.opinion]
    return Digest(items, group_stories(news), read, failed, muted,
                  (now or datetime.now(timezone.utc)).isoformat(timespec="minutes"), hours)


def _by_topic(items: list[NewsItem]) -> list[tuple[str, list[NewsItem]]]:
    groups: dict[str, list[NewsItem]] = {}
    for item in items:
        groups.setdefault(item.topic, []).append(item)
    return [(topic, sorted(groups[topic], key=lambda i: i.date, reverse=True)) for topic in TOPICS if topic in groups]


def _line(item: NewsItem) -> str:
    date = item.date.replace("T", " ").replace("+00:00", " UTC") if item.date else "no date"
    extra = f" [{TOPICS.get(item.subtopic, item.subtopic)}]" if item.local and item.subtopic not in ("", "other") else ""
    audio = f"\n  audio: {item.audio}" if item.audio and item.audio != item.link else ""
    return f"- {item.title} — {item.source}, {date}{extra}\n  {item.link}{audio}"


def render_markdown(digest: Digest, title: str = "News digest", per_topic: int = MAX_PER_TOPIC) -> str:
    news = [item for item in digest.items if not item.opinion]
    opinions = [item for item in digest.items if item.opinion]
    window = f", last {digest.hours:g} hours" if digest.hours else ""
    lines = [f"# {title}", f"Generated {digest.generated_at}{window}. Sources read: {', '.join(digest.read) or 'none'}."]
    for source, why in digest.failed:
        lines.append(f"NOT READ: {source} ({why})")
    if digest.muted:
        lines.append(f"{digest.muted} item(s) hidden by your muted topics / words.")
    followed = [item for item in news if item.followed]
    if followed:
        lines += ["", "## Followed by you"]
        lines += [_line(item) + f"\n  matches: {', '.join(item.followed)}" for item in followed[:per_topic]]
    if digest.stories:
        lines += ["", "## Same story in several outlets"]
        for number, group in enumerate(digest.stories[:10], 1):
            outlets = sorted({item.outlet for item in group})
            lines.append(f"{number}. {story_label(group)} — {len(outlets)} outlets: {', '.join(outlets)}")
    for topic, items in _by_topic(news):
        lines += ["", f"## {TOPICS[topic]} ({len(items)})"]
        lines += [_line(item) for item in items[:per_topic]]
        if len(items) > per_topic:
            lines.append(f"  … {len(items) - per_topic} more")
    if opinions:
        lines += ["", f"## Opinions and columns ({len(opinions)}) — not news"]
        lines += [_line(item) + (f" (by {item.author})" if item.author else "") for item in opinions[:per_topic]]
    if not digest.items:
        lines += ["", "No item in this window."]
    return "\n".join(lines)


def render_json(digest: Digest) -> str:
    return json.dumps({
        "generated_at": digest.generated_at, "hours": digest.hours, "sources_read": digest.read,
        "sources_not_read": [{"source": s, "reason": r} for s, r in digest.failed], "muted": digest.muted,
        "items": [item.to_dict() for item in digest.items],
        "stories": [{"label": story_label(group), "links": [item.link for item in group]} for group in digest.stories],
    }, ensure_ascii=False, indent=1)


def render_csv(digest: Digest) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["date", "topic", "subtopic", "opinion", "outlet", "source", "title", "link", "author", "followed"])
    for item in digest.items:
        writer.writerow([item.date, item.topic, item.subtopic, "yes" if item.opinion else "no", item.outlet,
                         item.source, item.title, item.link, item.author, "; ".join(item.followed)])
    return buffer.getvalue()


def spoken_text(digest: Digest, language: str = "it", per_topic: int = 4) -> str:
    """The digest as plain text to be read aloud (text_to_audio): headlines with their outlet, no links."""
    words = SPOKEN.get((language or "it")[:2], SPOKEN["en"])
    news = [item for item in digest.items if not item.opinion]
    parts = [f"{words['intro']}."]
    for topic, items in _by_topic(news):
        parts.append(f"{words['topics'].get(topic, topic)}.")
        for item in items[:per_topic]:
            parts.append(f"{item.title.rstrip('.')}, {words['from']} {item.outlet}.")
    opinions = [item for item in digest.items if item.opinion]
    if opinions:
        parts.append(f"{words['opinions']}.")
        parts += [f"{item.title.rstrip('.')}, {words['from']} {item.outlet}." for item in opinions[:per_topic]]
    parts.append(words["end"])
    return "\n".join(parts)


def render_weekly(digest: Digest, per_topic: int = 5) -> str:
    """The week in review: the stories most outlets told (ranked by outlets, then articles), then per topic the
    newest items, the podcast episodes and the opinion pieces counted apart."""
    news = [item for item in digest.items if not item.opinion]
    lines = ["# Week in review", f"Generated {digest.generated_at}, last {digest.hours:g} hours. "
             f"Sources read: {', '.join(digest.read) or 'none'}. {len(news)} news items, "
             f"{len(digest.items) - len(news)} opinion pieces."]
    for source, why in digest.failed:
        lines.append(f"NOT READ: {source} ({why})")
    ranked = sorted(digest.stories, key=lambda group: (-len({i.outlet for i in group}), -len(group)))
    if ranked:
        lines += ["", "## The stories of the week (told by several outlets)"]
        for number, group in enumerate(ranked[:15], 1):
            outlets = sorted({item.outlet for item in group})
            dates = sorted(item.date[:10] for item in group if item.date)
            span = f", {dates[0]}..{dates[-1]}" if dates and dates[0] != dates[-1] else (f", {dates[0]}" if dates else "")
            lines.append(f"{number}. {story_label(group)} — {len(outlets)} outlets, {len(group)} articles{span}: "
                         f"{', '.join(outlets)}")
    counts = [(TOPICS[topic], len(items)) for topic, items in _by_topic(news)]
    if counts:
        lines += ["", "Articles per topic: " + ", ".join(f"{name} {count}" for name, count in counts)]
    for topic, items in _by_topic(news):
        lines += ["", f"## {TOPICS[topic]} ({len(items)})"]
        lines += [_line(item) for item in items[:per_topic]]
    if not digest.items:
        lines += ["", "No item in this week."]
    return "\n".join(lines)
