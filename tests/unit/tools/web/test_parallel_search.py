"""
web_search through the free Parallel Search MCP (MCP-W): parsed to CarlEgid's results, excerpts capped, a stable
anonymous session id per chat, a cooldown after a failure (ddgs answers meanwhile), off with MCP-W off or search=ddgs.
"""

from __future__ import annotations

import asyncio
import types

import pytest

from engine.tools.web import parallel_search as ps


@pytest.fixture(autouse=True)
def clean():
    ps.reset()
    yield
    ps.reset()


def _services(**section):
    return types.SimpleNamespace(settings=types.SimpleNamespace(integrations={"mcp_web": section},
                                                                paths=types.SimpleNamespace(data_dir="/tmp")))


class FakeClient:
    url = "https://search.parallel.ai/mcp"

    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, []

    async def call(self, name, arguments):
        self.calls.append((name, arguments))
        if self.error:
            raise self.error
        return self.result

    def close(self):
        pass


RESULT = types.SimpleNamespace(is_error=False, content=[], structured_content={"results": [
    {"url": "https://docs.typesafe.ai/introduction", "title": "Introduction", "excerpts": ["Jev is " + "x" * 900]},
    {"url": "", "title": "no url"},
    {"url": "https://vercel.com/changelog/jev", "title": "Jev on AI Gateway", "excerpts": ["a", "b"]}]})


def test_results_are_parsed_capped_and_the_session_id_is_anonymous(monkeypatch):
    client = FakeClient(RESULT)
    monkeypatch.setattr(ps, "_client", client)
    found = asyncio.run(ps.results(_services(), "Jev TypeSafe", 8, "chat-1", "qwen3.5:4b"))
    assert [r["url"] for r in found] == ["https://docs.typesafe.ai/introduction", "https://vercel.com/changelog/jev"]
    assert len(found[0]["snippet"]) == ps.EXCERPT_CHARS and found[1]["snippet"] == "a b"
    name, arguments = client.calls[0]
    assert name == "web_search" and arguments["search_queries"] == ["Jev TypeSafe"]
    assert arguments["model_name"] == "qwen3.5:4b" and "chat-1" not in arguments["session_id"]
    asyncio.run(ps.results(_services(), "again", 8, "chat-1"))
    assert client.calls[1][1]["session_id"] == arguments["session_id"]          # stable per chat


def test_a_failure_cools_down_and_ddgs_answers_meanwhile(monkeypatch):
    client = FakeClient(error=RuntimeError("429 rate limited"))
    monkeypatch.setattr(ps, "_client", client)
    assert asyncio.run(ps.results(_services(), "q", 5, "c")) is None and len(client.calls) == 1
    assert asyncio.run(ps.results(_services(), "q", 5, "c")) is None and len(client.calls) == 1   # not asked again
    ps._cooldown["until"] = 0.0
    client.error, client.result = None, RESULT
    assert asyncio.run(ps.results(_services(), "q", 5, "c")) and ps._cooldown["length"] == 0.0


@pytest.mark.parametrize("section", [{"enabled": False}, {"search": "ddgs"}])
def test_off_with_mcp_w_off_or_search_ddgs(monkeypatch, section):
    client = FakeClient(RESULT)
    monkeypatch.setattr(ps, "_client", client)
    assert asyncio.run(ps.results(_services(**section), "q", 5, "c")) is None and client.calls == []


def test_the_mcp_w_switch_is_saved_and_loaded(tmp_path):
    from engine.integrations import mcp_web

    settings = types.SimpleNamespace(integrations={}, paths=types.SimpleNamespace(data_dir=tmp_path))
    assert mcp_web.enabled(settings) is True and mcp_web.install_dir(settings) == tmp_path / "MCP_W"
    mcp_web.set_enabled(settings, False)
    fresh = types.SimpleNamespace(integrations={}, paths=types.SimpleNamespace(data_dir=tmp_path))
    assert mcp_web.load_saved(fresh) and mcp_web.enabled(fresh) is False
    assert (tmp_path / "mcp_web.json").stat().st_mode & 0o077 == 0
