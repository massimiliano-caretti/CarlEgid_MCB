"""
The computations of the "Society & Culture" agent (engine/domains/humanities/society), on saved fixtures (tests/support/samples/society_samples.py):

  - feeds: categories and authors read by CarlEgid's parser (RSS CDATA / Atom term, dc:creator / Atom author);
    feedparser used only when installed and only for a malformed feed (never for one that declares a DTD);
  - sources: defaults, add / remove / enable, OPML import (folders = outlets, duplicates and bad addresses skipped,
    DTD refused) and export round trip;
  - topics and opinion pieces; the digest (window, muted / followed, opinions apart, feed trailer removed, Markdown /
    JSON / CSV / spoken text);
  - the same story grouped across three outlets and compared (distinctive terms, numbers, loaded words, first);
  - articles: free text extracted, paywalled text never read (only the public summary);
  - strikes: fields, place / national / period filters, .ics events;
  - media checks: lookalike domains, shorteners, clickbait, scam messages;
  - personal store: follow / mute, reading list, history cap and clear.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timezone

import pytest

from tests.support.samples import society_samples as samples

NOW = datetime(2026, 10, 10, 15, 0, tzinfo=timezone.utc)


def _pairs():
    from engine.domains.humanities.society.fetch import parse_with_fallback
    from engine.domains.humanities.society.sources import DEFAULT_SOURCES, Source

    by_id = {s.id: s for s in DEFAULT_SOURCES}
    by_id["bologna-notizie"] = Source("bologna-notizie", "Bologna Notizie", "Bologna Notizie",
                                       "https://news.example.org/bologna/feed/", ["local"], local=True)
    corriere = Source("corriere-esteri", "Corriere della Sera — Esteri", "Corriere della Sera",
                      "https://www.corriere.it/dynamic-feed/rss/section/Esteri.xml", ["world"])
    return [(by_id["il-fatto-quotidiano"], parse_with_fallback(samples.FATTO.encode())),
            (corriere, parse_with_fallback(samples.CORRIERE.encode())),
            (by_id["domani"], parse_with_fallback(samples.DOMANI.encode())),
            (by_id["bologna-notizie"], parse_with_fallback(samples.BOLOGNA.encode()))]


# --------------------------------------------------------------------------- #
# Feeds
# --------------------------------------------------------------------------- #

def test_parser_reads_categories_and_authors():
    from engine.tools.web.rss import format_items, parse_feed

    fatto = parse_feed(samples.FATTO)
    assert fatto.items[0].categories == ["Mondo"] and fatto.items[0].author == "Redazione Esteri"
    corriere = parse_feed(samples.CORRIERE)
    assert corriere.items[0].categories == ["Esteri"] and corriere.items[0].author == "Giulia Bianchi"
    assert "Mondo" not in format_items(fatto, "u", 10)                 # read_feed's output is unchanged


def test_feedparser_only_for_malformed_feeds(monkeypatch):
    from engine.domains.humanities.society import fetch
    from engine.tools.web.rss import FeedError

    broken = b"<rss><channel><title>x</title><item><title>a & b</title></item></channel></rss>"
    monkeypatch.setattr(fetch, "has_feedparser", lambda: False)
    with pytest.raises(FeedError):
        fetch.parse_with_fallback(broken)
    used = []
    monkeypatch.setattr(fetch, "has_feedparser", lambda: True)
    monkeypatch.setattr(fetch, "feedparser_feed", lambda data: used.append(data) or "parsed")
    assert fetch.parse_with_fallback(broken) == "parsed" and used == [broken]
    with pytest.raises(FeedError):                                       # a DTD never reaches feedparser
        fetch.parse_with_fallback(b'<!DOCTYPE x [<!ENTITY a "b">]><rss>&a;</rss>')
    assert len(used) == 1


# --------------------------------------------------------------------------- #
# Sources and OPML
# --------------------------------------------------------------------------- #

def test_default_sources_and_editing(tmp_path):
    from engine.domains.humanities.society.sources import SourceError, SourceStore

    # D83: no personal (local) source in the defaults; the user's local newspapers come from society.local_sources
    assert {s.outlet for s in SourceStore(tmp_path).list()} == {
        "Il Fatto Quotidiano", "Domani", "Fanpage", "Corriere della Sera", "la Repubblica", "La Gazzetta dello Sport",
        "Rolling Stone Italia"}
    assert not [s for s in SourceStore(tmp_path).list() if s.local]
    from types import SimpleNamespace

    from engine.domains.humanities.society.sources import local_sources

    society = SimpleNamespace(local_sources=[{"name": "Bologna Notizie",
                                              "url": "https://news.example.org/bologna/feed/"},
                                             {"name": "broken", "url": "javascript:alert(1)"}, "not a dict"])
    store = SourceStore(tmp_path, local_sources(society))
    outlets = {s.outlet for s in store.list()}
    assert outlets == {"Il Fatto Quotidiano", "Bologna Notizie", "Domani", "Fanpage", "Corriere della Sera",
                       "la Repubblica", "La Gazzetta dello Sport", "Rolling Stone Italia"}
    assert all(s.url.startswith("https://") for s in store.list())
    assert [s.name for s in store.list() if s.local] == ["Bologna Notizie"]
    assert not store.path.exists()                                       # defaults until something changes
    added = store.add("ANSA", "https://www.ansa.it/sito/notizie/topnews/topnews_rss.xml", topics=["world"])
    assert added.id == "ansa" and store.path.exists()
    with pytest.raises(SourceError):
        store.add("ANSA again", "https://www.ansa.it/sito/notizie/topnews/topnews_rss.xml")
    with pytest.raises(SourceError):
        store.add("bad", "ftp://example.org/feed")
    assert [s.name for s in store.set_enabled("corriere", False)] == [
        "Corriere della Sera — Politica", "Corriere della Sera — Cronache", "Corriere della Sera — Esteri",
        "Corriere della Sera — Economia"]
    assert [s.name for s in store.remove("fanpage")] == ["Fanpage"]
    assert "Fanpage" not in {s.name for s in store.list()} and len(store.list()) == 11
    assert len(store.reset()) == 11


def test_opml_import_and_export_round_trip(tmp_path):
    from engine.domains.humanities.society.sources import SourceError, SourceStore, export_opml, merge, parse_opml

    incoming = parse_opml(samples.OPML)
    assert [(s.name, s.outlet, s.local) for s in incoming] == [
        ("ANSA - Top news", "ANSA", False), ("Cronaca Bologna", "Cronaca Bologna", True),
        ("Duplicate Fatto", "Duplicate Fatto", False)]                    # the javascript: address is skipped
    store = SourceStore(tmp_path)
    merged, added = merge(store.list(), incoming)
    assert [s.name for s in added] == ["ANSA - Top news", "Cronaca Bologna"]   # the Fatto feed is already there
    store.save(merged)
    store.set_enabled("domani", False)
    exported = export_opml(store.list())
    again = parse_opml(exported)
    assert [(s.url, s.outlet, s.enabled) for s in again] == [(s.url, s.outlet, s.enabled) for s in store.list()]
    assert '<outline text="Corriere della Sera" title="Corriere della Sera">' in exported
    with pytest.raises(SourceError):
        parse_opml('<?xml version="1.0"?><!DOCTYPE opml [<!ENTITY x "y">]><opml><body/></opml>')
    with pytest.raises(SourceError):
        parse_opml("<rss/>")


# --------------------------------------------------------------------------- #
# Topics, digest
# --------------------------------------------------------------------------- #

def test_topics_and_opinions():
    from engine.domains.humanities.society.topics import classify, is_opinion, topic_id

    assert classify("Fiorentina batte il Napoli", "", "https://x.it/sport/calcio/2026/a/1/") == "sport"
    assert classify("Il governo e la legge di bilancio", "", "https://x.it/2026/10/10/x/1/") == "politics"
    assert classify("Nuovo album della band", "", "", ["Musica"]) == "music"
    assert classify("Una giornata qualunque") == "other"
    assert is_opinion("Il commento: la pace") and is_opinion("Europa", "https://x.it/commenti/europa-1")
    assert is_opinion("Europa", "", ["Commenti"]) and not is_opinion("Nobel a Pillay", "https://x.it/mondo/a")
    assert topic_id("Sport") == "sport" and topic_id("politica") == "politics" and topic_id("cinema") == "entertainment"


def test_digest_groups_by_topic_with_preferences():
    from engine.domains.humanities.society.digest import (Preferences, apply_preferences, build_items, make_digest, render_csv,
                                       render_json, render_markdown, spoken_text)

    items = build_items(_pairs(), hours=24, now=NOW)
    titles = {i.title for i in items}
    assert "A Navi Pillay il Nobel per la pace. Vendetta Usa: sanzioni alla Corte penale" in titles   # 20 h old
    assert len(build_items(_pairs(), hours=6, now=NOW)) == 5             # older than 6 hours dropped
    fatto = next(i for i in items if i.title.startswith("Nobel per la Pace"))
    assert fatto.summary.endswith("[…]") and "proviene da" not in fatto.summary and fatto.topic == "world"
    local = next(i for i in items if i.local)
    assert local.topic == "local" and local.subtopic == "crime"
    opinions = sorted(i.title for i in items if i.opinion)
    assert opinions == ["Il commento: la pace non si decide a Washington", "Perché l'Europa deve difendere la Corte"]

    kept, muted = apply_preferences(items, Preferences(followed_words=["Pillay"], muted_topics=["sport"]))
    assert muted == 1 and not any(i.topic == "sport" for i in kept)
    assert sorted(i.outlet for i in kept if i.followed) == ["Corriere della Sera", "Domani", "Il Fatto Quotidiano"]
    digest = make_digest(kept, ["Il Fatto Quotidiano", "Domani"], [("Fanpage", "the site answered HTTP 403")],
                         muted, 24, now=NOW)
    text = render_markdown(digest)
    assert "NOT READ: Fanpage (the site answered HTTP 403)" in text and "1 item(s) hidden" in text
    assert text.index("## Followed by you") < text.index("## Same story in several outlets") < text.index("## World")
    assert "## Opinions and columns (2) — not news" in text
    assert "3 outlets: Corriere della Sera, Domani, Il Fatto Quotidiano" in text
    assert "https://news.example.org/bologna/cronaca/2026/10/10/lavori-via-rizzoli/9001/" in text
    data = json.loads(render_json(digest))
    assert data["sources_not_read"] == [{"source": "Fanpage", "reason": "the site answered HTTP 403"}]
    assert len(data["stories"]) == 1 and len(data["stories"][0]["links"]) == 3
    rows = list(csv.reader(io.StringIO(render_csv(digest))))
    assert rows[0][:4] == ["date", "topic", "subtopic", "opinion"] and len(rows) == len(kept) + 1
    spoken = spoken_text(digest, "it")
    assert spoken.startswith("Ecco le notizie.") and "http" not in spoken and "da Corriere della Sera." in spoken
    assert spoken.endswith("Fine delle notizie.") and "Commenti e opinioni." in spoken


# --------------------------------------------------------------------------- #
# Same story across outlets
# --------------------------------------------------------------------------- #

def test_same_story_grouped_and_compared():
    from engine.domains.humanities.society.digest import build_items
    from engine.domains.humanities.society.stories import compare_story, group_stories, matching, render_comparison

    news = [i for i in build_items(_pairs(), hours=0, now=NOW) if not i.opinion]
    stories = group_stories(news)
    assert len(stories) == 1
    assert sorted(i.outlet for i in stories[0]) == ["Corriere della Sera", "Domani", "Il Fatto Quotidiano"]
    comparison = compare_story(stories[0])
    assert {"pillay", "nobel", "sanzioni", "corte"} <= set(comparison["shared_terms"])
    by_outlet = {entry["outlet"]: entry for entry in comparison["outlets"]}
    assert by_outlet["Il Fatto Quotidiano"]["numbers"] == ["120"]
    assert by_outlet["Corriere della Sera"]["numbers"] == ["9"]
    assert by_outlet["Corriere della Sera"]["loaded_words"] == ["shock"]
    assert "sudafricana" in by_outlet["Corriere della Sera"]["distinctive_terms"]
    assert "casa" in by_outlet["Domani"]["distinctive_terms"]
    assert by_outlet["Il Fatto Quotidiano"]["quotes"] == ["Inaccettabili"]
    assert comparison["first"] == {"outlet": "Domani", "date": "2026-10-09T18:20+00:00"}
    assert sorted(comparison["missing_numbers"]) == ["Corriere della Sera: 9", "Il Fatto Quotidiano: 120"]
    text = render_comparison(comparison)
    assert "## Domani" in text and "loaded / sensational words: shock" in text
    assert [i.outlet for i in matching(news, "Fiorentina Napoli")] == ["Il Fatto Quotidiano"]


# --------------------------------------------------------------------------- #
# Articles
# --------------------------------------------------------------------------- #

def test_free_article_text_and_paywalled_article_never_read(monkeypatch):
    from engine.domains.humanities.society import articles

    monkeypatch.setattr(articles, "has_trafilatura", lambda: False)
    free = articles.extract(samples.FREE_ARTICLE, "https://www.ilfattoquotidiano.it/a")
    assert not free.paywalled and free.site == "Il Fatto Quotidiano" and free.author == "Redazione Esteri"
    assert "Nobel per la Pace, Pillay contro le sanzioni Usa" in free.text[:60] and "Menu" not in free.text
    assert free.extractor == "CarlEgid's HTML reader" and "Copyright" not in free.text
    shown = articles.render(free, 500)
    assert "first part only" in shown and "Ultima frase" not in shown
    locked = articles.extract(samples.PAYWALLED_ARTICLE, "https://www.corriere.it/esteri/analisi-riservata.shtml")
    assert locked.paywalled and locked.text == "" and locked.author == "Luca Verdi"
    assert "isAccessibleForFree" in locked.paywall_reason
    shown = articles.render(locked, 4000)
    assert "SECRET" not in shown and "PUBLIC SUMMARY: Il riassunto pubblico" in shown and "PAYWALL" in shown
    saved = articles.to_markdown(locked, "2026-10-10 15:00")
    assert "SECRET" not in saved and "Original: https://www.corriere.it/esteri/analisi-riservata.shtml" in saved
    teaser = '<html><body><div class="paywall">x</div><article><p>Short teaser.</p></article></body></html>'
    assert articles.paywall_state(teaser, 20)[0] and not articles.paywall_state(teaser, 5000)[0]


# --------------------------------------------------------------------------- #
# Strikes
# --------------------------------------------------------------------------- #

def test_strikes_parsed_filtered_and_exported():
    from engine.formats.pim.ics import has_icalendar, parse_calendar, write_calendar
    from engine.domains.humanities.society import strikes

    found = strikes.parse_strikes(samples.STRIKES)
    assert len(found) == 4
    bologna = found[0]
    assert (bologna.start, bologna.end, bologna.sector, bologna.province) == (date(2026, 10, 12), date(2026, 10, 12),
                                                                       "Trasporto pubblico locale", "Bologna")
    assert bologna.mode == "4 ORE: DALLE 8.30 ALLE 12.30" and bologna.unions == "USB"
    kept = strikes.filter_strikes(found, "Emilia-Romagna", "Bologna", start=date(2026, 10, 10), end=date(2026, 11, 9))
    assert [s.category for s in kept] == ["PERSONALE TPER BOLOGNA", "PERSONALE GRUPPO FS"]
    assert [s.sector for s in strikes.filter_strikes(found, "Emilia-Romagna", "", "scuola")] == ["Scuola"]
    assert strikes.filter_strikes(found, "Emilia-Romagna", "Bologna", include_national=False) == [bologna]
    events = strikes.ics_events(kept)
    assert events[1]["start"] == "2026-10-13" and events[1]["end"] == "2026-10-15"   # end exclusive
    # a strike without a guid keeps the same uid at every export (a calendar re-import updates, never duplicates)
    without_id = [strikes.Strike(**{**s.__dict__, "id": ""}) for s in kept]
    import copy
    assert [e["uid"] for e in strikes.ics_events(without_id)] == \
        [e["uid"] for e in strikes.ics_events(copy.deepcopy(without_id))]
    if has_icalendar():
        items, _ = parse_calendar(write_calendar(events, "Scioperi"))
        assert [i.summary for i in items] == ["Sciopero Trasporto pubblico locale (Locale)",
                                              "Sciopero Ferroviario (Nazionale)"]


# --------------------------------------------------------------------------- #
# Media checks
# --------------------------------------------------------------------------- #

def test_media_checks():
    from engine.domains.humanities.society.media_check import check_headline, check_message, check_url, distance

    assert distance("corriere", "corierre") == 2
    assert check_url("https://www.corriere.it/esteri/a.shtml").level == "low"
    assert check_url("https://www.corriere-news.it/x").level == "high"
    assert check_url("https://corriere.it.notizie-oggi.xyz/a").level == "high"
    assert check_url("https://www.repubblica.com/x").level == "medium"
    assert check_url("https://reppubblica.it/x").level == "high"
    assert check_url("http://bit.ly/abc").level == "medium"
    assert check_url("https://xn--corrire-6xa.it").level == "high"               # corrière.it
    assert check_headline("Il governo approva la legge di bilancio").level == "low"
    bait = check_headline("NON CREDERAI a cosa è successo!!! Ecco perché tutti ne parlano")
    assert bait.level == "high" and "teasing phrase" in bait.reasons
    scam, links = check_message("Gentile cliente, il suo pacco è in giacenza. Paghi 1,99 euro di spese di spedizione "
                                "entro 24 ore: clicca qui https://poste-italiane-consegne.top/pay")
    assert scam.level == "high" and "parcel on hold" in scam.reasons and "urgency" in scam.reasons
    assert links and links[0].level == "high"
    family, _ = check_message("Ciao mamma, ho cambiato numero, il telefono è rotto. Mi fai un bonifico istantaneo?")
    assert family.level == "high" and "'ciao mamma / papà' new number" in family.reasons
    assert check_message("Ci vediamo domani alle 8 al bar?")[0].level == "low"


# --------------------------------------------------------------------------- #
# Personal store
# --------------------------------------------------------------------------- #

def test_personal_store(tmp_path, monkeypatch):
    from engine.domains.humanities.society import personal

    store = personal.PersonalStore(tmp_path)
    assert store.change_interest("follow", "Sport") == "follow topic: Sport"
    assert store.change_interest("mute", "gossip") == "mute topic: Celebrities"
    assert store.change_interest("follow", "Lucchese") == "follow word: lucchese"
    assert store.change_interest("mute", "sport") == "mute topic: Sport"       # moved from followed to muted
    prefs = store.preferences()
    assert prefs.followed_topics == [] and prefs.muted_topics == ["gossip", "sport"]
    assert prefs.followed_words == ["lucchese"]
    with pytest.raises(ValueError):
        store.change_interest("unfollow", "never followed")
    store.save_article("A", "https://a")
    store.save_article("B", "https://b")
    store.save_article("A again", "https://a")
    assert [e["title"] for e in store.snapshot()["reading_list"]] == ["A again", "B"]
    assert store.mark_read("https://b") and not store.mark_read("https://zzz")
    assert store.unsave("https://a") and not store.unsave("https://a")
    monkeypatch.setattr(personal, "MAX_HISTORY", 3)
    for number in range(5):
        store.record_reading(f"T{number}", f"https://t/{number}")
    assert [e["title"] for e in store.snapshot()["history"]] == ["T4", "T3", "T2"]
    assert store.clear_history() == 3 and store.snapshot()["history"] == []
    assert (tmp_path / "personal.json").exists()
