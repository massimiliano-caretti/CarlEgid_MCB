"""
Society: the missing topics of the review — the weekly summary (news_digest period=week: the stories ranked by how
many outlets told them), podcast episodes (feed enclosures -> topic "podcasts" with the audio link), events and
matches written as .ics through calendar_contacts (the agent's tools).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.domains.humanities.society.digest import build_items, is_audio, make_digest, render_markdown, render_weekly
from engine.domains.humanities.society.fetch import parse_with_fallback
from engine.domains.humanities.society.sources import Source

NOW = datetime(2026, 10, 10, 15, 0, tzinfo=timezone.utc)

PODCAST = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Il Podcast</title><link>https://podcast.example.it</link>
<item><title>Episodio 12: la manovra spiegata</title><link>https://podcast.example.it/12</link>
<pubDate>Fri, 09 Oct 2026 06:00:00 +0000</pubDate>
<enclosure url="https://cdn.example.it/ep12.mp3" length="1000" type="audio/mpeg"/></item>
<item><title>Trascrizione della puntata</title><link>https://podcast.example.it/t</link>
<pubDate>Fri, 09 Oct 2026 07:00:00 +0000</pubDate></item>
</channel></rss>"""


def _feed(outlet: str, items: list[tuple[str, datetime]]) -> str:
    body = "".join(f"<item><title>{title}</title><link>https://{outlet}.example.it/{n}</link>"
                   f"<pubDate>{when:%a, %d %b %Y %H:%M:%S} +0000</pubDate></item>"
                   for n, (title, when) in enumerate(items))
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>{outlet}</title>{body}</channel></rss>'


def test_audio_detection():
    assert is_audio("https://x/ep.mp3") and is_audio("https://x/stream?id=1", "audio/mpeg")
    assert not is_audio("https://x/video.mp4", "video/mp4") and not is_audio("")


def test_podcast_episodes_become_their_own_topic():
    source = Source("podcast", "Il Podcast", "Il Podcast", "https://podcast.example.it/feed", [])
    items = build_items([(source, parse_with_fallback(PODCAST.encode()))], hours=0, now=NOW)
    episode = next(i for i in items if i.title.startswith("Episodio"))
    other = next(i for i in items if i.title.startswith("Trascrizione"))
    assert episode.topic == "podcasts" and episode.audio == "https://cdn.example.it/ep12.mp3"
    assert other.topic != "podcasts" and other.audio == ""
    text = render_markdown(make_digest(items, ["Il Podcast"], []))
    assert "## Podcasts (1)" in text and "audio: https://cdn.example.it/ep12.mp3" in text


def test_weekly_summary_ranks_stories_by_outlets():
    day = timedelta(days=1)
    big = "Manovra economica approvata dal Consiglio dei ministri"
    small = "Nuovo stadio di Bologna presentato in Comune"
    feeds = []
    for outlet in ("corriere", "repubblica", "fatto"):
        feeds.append((Source(outlet, outlet.title(), outlet.title(), f"https://{outlet}.example.it/rss", []),
                      parse_with_fallback(_feed(outlet, [(big, NOW - 3 * day), (small + f" {outlet}", NOW - day)])
                                          .encode())))
    feeds.append((Source("domani", "Domani", "Domani", "https://domani.example.it/rss", []),
                  parse_with_fallback(_feed("domani", [(small, NOW - 2 * day)]).encode())))
    items = build_items(feeds, hours=168, now=NOW)
    assert len(items) == 7
    digest = make_digest(items, [s.name for s, _ in feeds], [("La Nazione", "HTTP 403")], hours=168)
    text = render_weekly(digest)
    assert text.startswith("# Week in review") and "last 168 hours" in text and "NOT READ: La Nazione" in text
    first = next(line for line in text.splitlines() if line.startswith("1. "))
    assert "3 outlets" in first or "4 outlets" in first
    assert "Articles per topic:" in text


def test_digest_tool_period_week(monkeypatch, services):
    import asyncio

    from engine.domains.humanities.society import tools as society_tools
    from tests.unit.domains.humanities.geography.test_geography_agent import context_for

    seen = {}

    async def collect(context, names=None, hours=None, local_only=False, per_source_factor=1):
        seen.update(hours=hours, factor=per_source_factor)
        return [], ["Corriere"], [], hours

    monkeypatch.setattr(society_tools, "collect", collect)
    result = asyncio.run(society_tools.NewsDigestTool().run({"period": "week"}, context_for(services)))
    assert result.ok and result.output.startswith("# Week in review") and seen == {"hours": 168, "factor": 5}
    daily = asyncio.run(society_tools.NewsDigestTool().run({}, context_for(services)))
    assert daily.output.startswith("# News digest") and seen["factor"] == 1


def test_calendar_tool_in_the_agent():
    from engine.domains.framework import registry

    agent = registry.get("society")
    assert registry.validate(agent) == [] and "calendar_contacts" in agent.tools
