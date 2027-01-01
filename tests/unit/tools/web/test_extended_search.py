"""
web_search kind "deep" (RG-3, extended_search.py): several phrasings searched at once, merged by page, each result
saying how many searches found it; the phrasings made by rules (no model call), cached, a failing phrasing not counted.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.tools.web import extended_search as deep
from engine.tools.web import web as web_tools


@pytest.fixture(autouse=True)
def _fresh_cache():
    deep.reset()
    yield
    deep.reset()


# ----- the phrasings ------------------------------------------------------------------------------------------

def test_the_query_comes_first_then_its_keywords_and_its_quoted_names():
    planned = deep.variants("Quando è nata Ada Lovelace e dove ha studiato?")
    assert planned[0] == ("Quando è nata Ada Lovelace e dove ha studiato?", "text")
    assert ("nata Ada Lovelace dove ha studiato", "text") in planned          # without the empty words
    assert any(text.startswith('"Ada Lovelace"') for text, _ in planned)
    assert all(kind == "text" for _, kind in planned)                # nothing recent asked: no news engine


def test_a_recent_question_also_asks_the_news_engines():
    planned = deep.variants("ultime notizie sullo sciopero dei treni oggi")
    assert ("ultime notizie sullo sciopero dei treni oggi", "news") in planned
    assert len(planned) <= deep.MAX_VARIANTS


def test_a_short_query_is_not_repeated():
    assert deep.variants("Python") == [("Python", "text")]


# ----- the merge ------------------------------------------------------------------------------------------------

def test_the_same_page_under_different_addresses_is_one_result():
    assert deep.canonical("http://www.Example.org/a/?utm_source=x&id=3#top") == "https://example.org/a?id=3"
    assert deep.canonical("https://example.org/a") == deep.canonical("https://www.example.org/a/")


def test_pages_found_by_more_searches_come_first():
    runs = [
        [{"title": "A", "url": "https://a.org/x", "snippet": "a"}, {"title": "B", "url": "https://b.org", "snippet": ""}],
        [{"title": "B", "url": "https://www.b.org/", "snippet": "the longer excerpt"}],
        [{"title": "C", "url": "https://c.org", "snippet": "c"}, {"title": "B", "url": "http://b.org", "snippet": "b"}],
    ]
    merged = deep.merge(runs, 10)
    assert [page["title"] for page in merged] == ["B", "A", "C"]
    assert merged[0]["found"] == 3 and merged[0]["snippet"] == "the longer excerpt"
    assert merged[1]["found"] == 1


# ----- the searches together --------------------------------------------------------------------------------

def test_the_searches_run_together_and_a_failing_one_is_not_counted():
    calls = []

    async def run_one(phrasing, kind):
        calls.append((phrasing, kind))
        if kind == "news":
            raise RuntimeError("engine down")
        await asyncio.sleep(0.2)
        return [{"title": "Page", "url": "https://example.org/p", "snippet": phrasing}]

    started = time.perf_counter()
    results, header = asyncio.run(deep.search(run_one, "Ada Lovelace ultime notizie oggi", 5))
    elapsed = time.perf_counter() - started
    assert elapsed < 0.6                                        # together: about one search's time, not the sum
    answered = len(calls) - 1
    assert results[0]["found"] == answered and results[0]["runs"] == answered
    assert f"{answered} of {len(calls)} searches answered" in header and "single source" in header


def test_the_same_deep_search_within_the_cache_time_does_not_search_again():
    calls = []

    async def run_one(phrasing, kind):
        calls.append(phrasing)
        return [{"title": "Page", "url": "https://example.org/p", "snippet": ""}]

    asyncio.run(deep.search(run_one, "rare fact", 5))
    first = len(calls)
    asyncio.run(deep.search(run_one, "  Rare   FACT ", 5))
    assert len(calls) == first


# ----- through the tool ---------------------------------------------------------------------------------------

def _context():
    async def status(*args, **kwargs):
        pass
    numbers = iter(range(1, 100))
    sources = SimpleNamespace(for_conversation=lambda cid: SimpleNamespace(register=lambda url, title: next(numbers)))
    return SimpleNamespace(status=status, services=SimpleNamespace(sources=sources), conversation_id="c", language="it")


def test_web_search_kind_deep_marks_how_many_searches_found_each_page(monkeypatch):
    async def no_parallel(*args, **kwargs):
        return None

    def fake_ddgs(query, kind, limit, region="us-en"):
        pages = [{"title": "Shared", "url": "https://shared.org/", "snippet": "agreed"}]
        if "Lovelace" in query and '"' in query:
            pages.append({"title": "Only here", "url": "https://once.org", "snippet": "single"})
        return pages

    from engine.tools.web import parallel_search
    monkeypatch.setattr(parallel_search, "results", no_parallel)
    monkeypatch.setattr(web_tools, "search_with_ddgs", fake_ddgs)
    result = asyncio.run(web_tools.WebSearchTool().run(
        {"query": "Dove ha studiato la matematica Ada Lovelace", "kind": "deep"}, _context()))
    assert result.ok
    lines = result.output.splitlines()
    assert lines[0].startswith("Deep search: 3 of 3 searches answered")
    assert "[1] (3/3) Shared" in result.output and "[2] (1/3) Only here" in result.output


def test_an_ordinary_search_is_unchanged(monkeypatch):
    async def no_parallel(*args, **kwargs):
        return None

    from engine.tools.web import parallel_search
    monkeypatch.setattr(parallel_search, "results", no_parallel)
    monkeypatch.setattr(web_tools, "search_with_ddgs",
                        lambda query, kind, limit, region="us-en": [{"title": "T", "url": "https://t.org", "snippet": "s"}])
    result = asyncio.run(web_tools.WebSearchTool().run({"query": "Bologna"}, _context()))
    assert result.output == "[1] T\n   https://t.org\n   s"
