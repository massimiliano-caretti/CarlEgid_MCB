"""web_search fallbacks: a news search that the news engines cannot answer falls back to web results."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.tools.web import web as web_tools


def context():
    async def status(*args, **kwargs):
        pass
    sources = SimpleNamespace(for_conversation=lambda cid: SimpleNamespace(register=lambda url, title: 1))
    return SimpleNamespace(status=status, services=SimpleNamespace(sources=sources), conversation_id="c", language="it")


def test_news_without_results_falls_back_to_web_results(monkeypatch):
    kinds = []

    def fake_ddgs(query, kind, limit, region="us-en"):
        kinds.append(kind)
        if kind == "news":
            raise RuntimeError("No results found.")
        return [{"title": "Notizie Bologna di oggi", "url": "https://example.org/bologna", "snippet": "cronaca"}]

    monkeypatch.setattr(web_tools, "search_with_ddgs", fake_ddgs)
    result = asyncio.run(web_tools.WebSearchTool().run({"query": "notizie Bologna oggi", "kind": "news"}, context()))
    # news: the language's region, then us-en; then the web results (found at the first region)
    assert result.ok and kinds == ["news", "news", "text"]
    assert "No news-engine results" in result.output and "https://example.org/bologna" in result.output


def test_news_falls_back_to_the_html_page_last(monkeypatch):
    def nothing(query, kind, limit, region="us-en"):
        return []

    async def html(query, limit):
        return [{"title": "Bologna", "url": "https://example.org/html", "snippet": ""}]

    monkeypatch.setattr(web_tools, "search_with_ddgs", nothing)
    monkeypatch.setattr(web_tools, "search_with_duckduckgo_html", html)
    result = asyncio.run(web_tools.WebSearchTool().run({"query": "Bologna", "kind": "news"}, context()))
    assert result.ok and "https://example.org/html" in result.output
