"""
The model list a chat offers leaves out the embedding models, bge-m3 too (T33's browser smoke, 2026-12-01: with only
the default embedding model pulled the list held bge-m3, so the first-run model guide never opened and the model
selector offered a model nobody can chat with). Ollama's capabilities say it; without them the name rule stays.
"""

from __future__ import annotations

from engine.api.routes.system.models import _visible
from engine.llm.catalogue.model_registry import ModelInfo


def test_embedding_only_from_the_capabilities_or_the_name():
    assert ModelInfo("bge-m3", capabilities=["embedding"]).embedding_only
    assert ModelInfo("nomic-embed-text").embedding_only                       # an older Ollama: no capabilities
    assert ModelInfo("mxbai-embed-large", capabilities=["embedding"]).embedding_only
    assert not ModelInfo("qwen3.5:4b", capabilities=["completion", "vision", "tools", "thinking"]).embedding_only
    assert not ModelInfo("bge-m3").embedding_only                             # nothing says so: kept, as before
    assert not ModelInfo("hybrid", capabilities=["embedding", "completion"]).embedding_only   # it can chat too


def test_the_chat_list_leaves_them_out():
    models = [ModelInfo("qwen3.5:4b", capabilities=["completion"]), ModelInfo("bge-m3", capabilities=["embedding"]),
              ModelInfo("nomic-embed-text:latest")]
    assert [row["name"] for row in _visible(models)] == ["qwen3.5:4b"]
    assert _visible([ModelInfo("bge-m3", capabilities=["embedding"])]) == []   # the first-run guide's case
