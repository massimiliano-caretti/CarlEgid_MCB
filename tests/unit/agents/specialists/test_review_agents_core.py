"""
Fixes of the code review of the agent core (engine/agents a-l, loop, chat, intent, delegation, custom, recipes,
review, virtual context) that have no better home among the existing test files. No model is called.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace


def test_deep_research_never_follows_page_links_into_the_local_network():
    from engine.agents.specialists.deep_research import points_inside, relevant_links

    links = [("battery chemistry", "http://127.0.0.1:8770/api/battery-chemistry"),
             ("battery chemistry", "http://192.168.1.1/battery-chemistry"),
             ("battery chemistry", "http://localhost/battery-chemistry"),
             ("battery chemistry", "http://printer.local/battery-chemistry"),
             ("battery chemistry", "http://[::1]/battery-chemistry"),
             ("battery chemistry", "http://169.254.169.254/latest/battery-chemistry"),
             ("battery chemistry", "https://a.example/battery-chemistry"),
             ("battery chemistry", "https://8.8.8.8/battery-chemistry")]
    picked = [item["url"] for item in relevant_links("battery chemistry", links, set(), 10)]
    assert picked == ["https://a.example/battery-chemistry", "https://8.8.8.8/battery-chemistry"]
    assert not points_inside("https://docs.python.org/3/")


def test_long_document_reader_survives_a_damaged_cache(tmp_path, monkeypatch):
    from engine.agents.specialists import long_document

    document = tmp_path / "report.txt"
    document.write_text("text", encoding="utf-8")
    monkeypatch.setattr(long_document, "load_document",
                        lambda path: [SimpleNamespace(text="Revenue grew 12% in 2025.", location="page 1")])
    asked: list[str] = []

    class Client:
        async def chat(self, model, messages, think=False, options=None):
            asked.append(messages[0]["content"])
            return {"content": "- revenue +12% (2025)"}

    reader = long_document.LongDocumentReader(Client(), "m", tmp_path / "cache")

    async def progress(text):
        pass

    for damaged in ([1, 2, 3], {"1": 42}):                       # another shape; a note that is not text
        reader._cache_file(document, "").write_text(json.dumps(damaged), encoding="utf-8")
        asked.clear()
        answer, stats = asyncio.run(reader.read(document, "", "short", "English", progress))
        assert answer == "- revenue +12% (2025)" and stats["useful"] == 1
        assert len(asked) == 2                                      # the block read again, then the final summary


def test_a_document_beyond_the_block_limit_says_what_was_not_read(tmp_path, monkeypatch):
    # Review 2026-10-29: the blocks beyond MAX_BLOCKS were cut silently and the prompt said "the whole document"
    import asyncio
    from types import SimpleNamespace

    from engine.agents.specialists import long_document

    document = tmp_path / "book.txt"
    document.write_text("text", encoding="utf-8")
    monkeypatch.setattr(long_document, "MAX_BLOCKS", 2)
    monkeypatch.setattr(long_document, "load_document", lambda path: [
        SimpleNamespace(text="x" * long_document.BLOCK_CHARS, location=f"page {n}") for n in range(1, 5)])
    asked: list[str] = []

    class Client:
        async def chat(self, model, messages, think=False, options=None):
            asked.append(messages[0]["content"])
            return {"content": "- a note"}

    async def progress(text):
        pass
    _, stats = asyncio.run(long_document.LongDocumentReader(Client(), "m", tmp_path / "cache").read(
        document, "", "short", "English", progress))
    assert stats["blocks"] == 2 and stats["blocks_not_read"] == 2
    assert "ONLY THE FIRST 2 OF 4 BLOCKS" in asked[-1] and len(asked) == 3
