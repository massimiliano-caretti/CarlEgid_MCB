"""
Agent review I181 (society, medium and low findings): an undeclared HTML entity (&nbsp;) no longer makes a whole feed
unreadable; an item whose date cannot be read never enters a time window; "Partita IVA" is economy, not sport; the
comparison does not reuse a digest that read a shorter window than asked; strike dates in more formats.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

NOW = datetime(2026, 10, 10, 15, 0, tzinfo=timezone.utc)


def _feed(*items: tuple[str, str]) -> str:
    body = "".join(f"<item><title>{title}</title><link>https://news.example.org/{n}</link><pubDate>{when}</pubDate>"
                   f"</item>" for n, (title, when) in enumerate(items))
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>{body}</channel></rss>'


def test_html_entities_no_longer_drop_the_feed():
    from engine.tools.web.rss import parse_feed

    feed = parse_feed(_feed(("Prima&nbsp;pagina &egrave; &amp; altro", "Sat, 10 Oct 2026 12:00:00 +0200")))
    assert feed.items[0].title.replace("\xa0", " ") == "Prima pagina è & altro"


def test_a_declared_entity_is_still_refused():
    from engine.tools.web.rss import FeedError, parse_feed

    with pytest.raises(FeedError):
        parse_feed('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x "y">]><rss><channel><title>&x;</title></channel></rss>')


def test_an_unreadable_date_stays_out_of_a_time_window():
    from engine.domains.humanities.society.digest import build_items
    from engine.domains.humanities.society.sources import Source
    from engine.tools.web.rss import parse_feed

    feed = parse_feed(_feed(("Fresh news", "Sat, 10 Oct 2026 12:00:00 +0000"), ("Odd date", "la settimana scorsa"),
                            ("Undated", "")))
    source = Source("s", "S", "S", "https://news.example.org/feed")
    titles = [i.title for i in build_items([(source, feed)], hours=24, now=NOW)]
    assert titles == ["Fresh news", "Undated"]
    assert "Odd date" in [i.title for i in build_items([(source, feed)], hours=0, now=NOW)]


def test_partita_iva_is_not_sport():
    from engine.domains.humanities.society.topics import classify

    assert classify("Partita IVA, nuove regole per i forfettari") == "economy"
    assert classify("La partita di stasera allo stadio") == "sport"


def test_compare_cache_needs_a_wide_enough_window():
    from engine.domains.humanities.society import fetch

    fetch.remember("chat-i181", ["a"], [], ["a", "b"], hours=24)
    assert fetch.recalled("chat-i181") == (["a"], [])
    assert fetch.recalled("chat-i181", hours=12) == (["a"], [])
    assert fetch.recalled("chat-i181", hours=48) is None
    fetch.remember("chat-i181", ["a"], [], hours=0)                         # no limit: covers every window
    assert fetch.recalled("chat-i181", hours=168) == (["a"], [])
    fetch._recent.pop("chat-i181", None)


@pytest.mark.parametrize("text, expected", [("12/03/2027", date(2027, 3, 12)), ("12-03-2027", date(2027, 3, 12)),
                                            ("12.03.2027", date(2027, 3, 12)), ("2027-03-12", date(2027, 3, 12)),
                                            ("31/02/2027", None), ("domani", None)])
def test_strike_dates_in_several_formats(text, expected):
    from engine.domains.humanities.society.strikes import _date

    assert _date(text) == expected
