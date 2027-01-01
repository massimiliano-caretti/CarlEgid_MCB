"""
The wiki through `carlegid mcp-serve` in process (tests/support/examples/mcp_example.py: the CLI's real McpServer
over the engine's own mcp_server functions, on the real engine services): with llm_wiki.enabled the client lists
the four wiki tools and calls them through the permission path; off, the list holds none of them.
"""

from __future__ import annotations

import pytest

from engine.assistant.llm_wiki import layout
from engine.core.settings.llm_wiki import LlmWikiSettings
from tests.support.examples import mcp_example


@pytest.fixture(autouse=True)
def _fresh_wikis():
    layout.forget_all()
    yield
    layout.forget_all()


def _listed(services) -> list[str]:
    server, written = mcp_example.session(services)
    return [tool["name"] for tool in mcp_example.request(server, written, 1, "tools/list")["result"]["tools"]]


def test_off_the_client_lists_no_wiki_tool(services):
    assert not any(name.startswith("wiki_") for name in _listed(services))


def test_wiki_add_needs_allow_modifying_like_every_tool_that_writes(services):
    services.settings.llm_wiki = LlmWikiSettings(enabled=True)
    assert [name for name in _listed(services) if name.startswith("wiki_")] == ["wiki_read", "wiki_search",
                                                                                "wiki_check"]


def test_on_the_client_lists_and_calls_the_wiki_tools(services):
    services.settings.llm_wiki = LlmWikiSettings(enabled=True)
    serve = dict(services.settings.integrations.get("mcp_serve") or {})
    services.settings.integrations["mcp_serve"] = {**serve, "allow_modifying": ["wiki_add"]}
    assert [name for name in _listed(services) if name.startswith("wiki_")] == ["wiki_read", "wiki_search",
                                                                                "wiki_check", "wiki_add"]
    server, written = mcp_example.session(services)
    call = lambda number, name, arguments: mcp_example.request(  # noqa: E731
        server, written, number, "tools/call", {"name": name, "arguments": arguments})["result"]
    added = call(2, "wiki_add", {"kind": "source", "title": "Field notes", "text": "Finches differ by island."})
    assert not added.get("isError") and "field-notes" in added["content"][0]["text"]
    page = call(3, "wiki_add", {"kind": "concept", "title": "Finches", "text": "Beaks vary by island.",
                                "sources": ["field-notes"], "model": "an-mcp-client-model"})
    assert not page.get("isError"), page
    found = call(4, "wiki_search", {"query": "beaks island"})
    assert "`finches`" in found["content"][0]["text"]
    invalid = call(5, "wiki_add", {"kind": "concept"})
    assert invalid["isError"] is True and "title" in invalid["content"][0]["text"]
    record = (layout.root_of(services.settings.paths.data_dir) / "pages" / "finches.md").read_text()
    assert "model: an-mcp-client-model" in record
