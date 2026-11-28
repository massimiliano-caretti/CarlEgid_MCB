"""
UNS-14: the allowed and blocked sites of a research (engine/tools/web/site_rules.py): the patterns, the matching, the
verdict (blocked always wins), the trace of what was dropped and the httpx hook that refuses a request (a redirect
too) before it leaves; no rules = every check passes and nothing is recorded.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from engine.tools.web.site_rules import (MAX_PATTERNS, SiteRefused, SiteRules, matches, merged_hooks, normalize_pattern,
                                         parse_patterns)


@pytest.mark.parametrize("raw, pattern", [
    ("example.com", "example.com"), ("https://www.Example.com/", "example.com"), ("*.example.com", "*.example.com"),
    ("example.com/blog/", "example.com/blog"), ("gov", ".gov"), (".edu", ".edu"), ("bücher.de", "xn--bcher-kva.de"),
])
def test_patterns_are_normalized(raw, pattern):
    assert normalize_pattern(raw) == pattern


@pytest.mark.parametrize("raw", ["", "exa mple.com", "example.com:8080", "example.com/?q=1", "http://", "*", "x" * 300])
def test_what_is_not_a_pattern(raw):
    assert normalize_pattern(raw) is None


def test_parse_patterns_from_text_or_list():
    assert parse_patterns("a.com, b.org\nexample.com/news  a.com") == (["a.com", "b.org", "example.com/news"], [])
    assert parse_patterns(["a.com", "bad pattern?"]) == (["a.com"], ["bad pattern?"])
    assert parse_patterns(None) == ([], [])
    assert len(parse_patterns([f"s{n}.com" for n in range(80)])[0]) == MAX_PATTERNS


def test_matching_sites_subdomains_paths_and_top_level_domains():
    assert matches("news.example.com", "/", "example.com") and matches("www.example.com", "/x", "example.com")
    assert not matches("badexample.com", "/", "example.com")
    assert matches("a.example.com", "/", "*.example.com") and not matches("example.com", "/", "*.example.com")
    assert matches("example.com", "/blog", "example.com/blog") and matches("example.com", "/blog/post", "example.com/blog")
    assert not matches("example.com", "/blogger", "example.com/blog") and not matches("example.com", "/", "example.com/blog")
    assert matches("data.census.gov", "/", ".gov") and not matches("gov.example.com", "/", ".gov")


def test_verdict_blocked_wins_and_the_trace():
    rules = SiteRules(allow=["example.com"], block=["ads.example.com"])
    assert rules.verdict("https://example.com/a") is None
    assert rules.verdict("https://ads.example.com/a") == "blocked: ads.example.com"
    assert rules.verdict("https://other.org/") == "not in the allowed sites"
    assert rules.keep("https://example.com/a", "search") and not rules.keep("https://other.org/x", "search")
    assert rules.dropped == [{"url": "https://other.org/x", "stage": "search", "reason": "not in the allowed sites"}]
    assert rules.summary()["dropped_count"] == 1


def test_no_rules_pass_everything_and_record_nothing():
    rules = SiteRules()
    assert rules.empty and rules.verdict("http://anything.example/") is None and rules.keep("x", "search")
    assert rules.dropped == [] and rules.dropped_count == 0 and rules.search_sites() == []


def test_search_sites_are_the_plain_allowed_domains():
    assert SiteRules(allow=["a.com", "*.b.com", "c.com/docs", ".gov"]).search_sites() == ["a.com"]


def test_the_hook_refuses_a_redirect_to_a_blocked_site():
    rules = SiteRules(block=["blocked.example"])

    def handler(request):
        if request.url.host == "start.example":
            return httpx.Response(302, headers={"location": "https://blocked.example/page"})
        return httpx.Response(200, text="never reached")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True,
                                     event_hooks=merged_hooks({"request": []}, rules.hooks())) as client:
            with pytest.raises(SiteRefused):
                await client.get("https://start.example/")

    asyncio.run(go())
    assert rules.dropped == [{"url": "https://blocked.example/page", "stage": "page", "reason": "blocked: blocked.example"}]


def test_merged_hooks_keep_every_check_in_order():
    first, second = object(), object()
    assert merged_hooks({"request": [first]}, {"request": [second], "response": [first]}) == \
        {"request": [first, second], "response": [first]}
