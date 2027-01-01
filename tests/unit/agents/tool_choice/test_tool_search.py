"""find_tools' fused search (engine/agents/tool_choice/tool_search.py): BM25, the request patterns, the embeddings."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.tool_choice import tool_search
from engine.agents.tool_choice.tool_selector import ToolSelector

TOOLS = [("hardware_sensors", "Reads the computer's temperatures (CPU, GPU, disks)."),
         ("send_email", "Sends a plain-text email from the user's configured account."),
         ("read_email", "Reads the latest emails of the user's inbox."),
         ("weather", "Current weather and the forecast for a place."),
         ("extract_archive", "Extracts an archive (zip, rar, 7z) inside the chat's working folder.")]


def test_words_split_names_and_fold_plurals():
    assert tool_search.words("hardware_sensors") == ["hardware", "sensor"]
    assert tool_search.words("Emails and the class") == ["email", "class"]


def test_bm25_ranks_names_first_and_ignores_unmatched():
    index = tool_search.LexicalIndex(TOOLS)
    assert tool_search.ranked(index.scores("hardware_sensors"))[0] == "hardware_sensors"
    assert set(index.scores("email")) == {"send_email", "read_email"}
    assert index.scores("quantum teleportation") == {}


def test_fusion_keywords_and_dense_floor():
    index = tool_search.LexicalIndex(TOOLS)
    names = [name for name, _ in TOOLS]
    # "meteo" matches no English description: the request patterns find it
    assert tool_search.search(index, "meteo", names, ["weather"], {}) == ["weather"]
    # a tool only the embeddings found needs DENSE_FLOOR; below it nothing is returned
    low = {name: tool_search.DENSE_FLOOR - 0.1 for name in names}
    assert tool_search.search(index, "zzz", names, [], low) == []
    assert tool_search.search(index, "zzz", names, [], {**low, "extract_archive": 0.8}) == ["extract_archive"]
    # never a tool outside the allowed ones, never more than the limit
    assert "send_email" not in tool_search.search(index, "email", ["read_email"], [], {})
    assert len(tool_search.search(index, "email weather zip cpu", names, [], {}, limit=2)) == 2


class _Tool:
    def __init__(self, name, description):
        self.name, self._description = name, description

    def definition(self):
        return SimpleNamespace(name=self.name, description=self._description)


def test_selector_search_without_embeddings_falls_back_to_lexical():
    tools = [_Tool(*pair) for pair in TOOLS]
    registry = SimpleNamespace(all=lambda: tools, select=lambda computer_access: tools)

    class Broken:
        async def embed(self, model, texts):
            raise ConnectionError("no Ollama")

    selector = ToolSelector(registry, Broken(), "bge-m3")
    found = asyncio.run(selector.search("hardware_sensors", True, {"read_email"}))
    assert [tool.name for tool in found][0] == "hardware_sensors"
    assert all(tool.name != "read_email" for tool in asyncio.run(selector.search("email", True, {"read_email"})))
