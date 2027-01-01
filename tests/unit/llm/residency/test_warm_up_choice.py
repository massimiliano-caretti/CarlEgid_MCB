"""The warm-up loads the model the first turn will use (4b warmed, 9b used, 14 s lost)."""

from types import SimpleNamespace

import pytest

from engine.app import warm_up
from engine.app.warm_up import warm_up_model_name


def _services(conversation="", default="qwen3.5:4b", fast="qwen3.5:4b"):
    return SimpleNamespace(settings=SimpleNamespace(router=SimpleNamespace(conversation_model=conversation,
                                                                           fast_model=fast),
                                                    ollama=SimpleNamespace(default_model=default)))


def test_the_personal_conversation_model_is_warmed_when_set():
    assert warm_up_model_name(_services("qwen3.5:9b")) == "qwen3.5:9b"


def test_without_one_the_default_model_as_before():
    assert warm_up_model_name(_services("")) == "qwen3.5:4b"
    assert warm_up_model_name(_services("", default="auto", fast="qwen3-vl:8b")) == "qwen3-vl:8b"


@pytest.mark.asyncio
@pytest.mark.parametrize("chats, loaded", [
    ([("Notes", "big:9b", 0, 3), ("Old", "small:4b", 0, 1)], "big:9b"),          # the newest chat's, not the setting's
    ([("Notes", "auto", 0, 3)], "small:4b"), ([], "small:4b"),                   # Auto or no chat: the setting's
    ([("Notes", "gone:7b", 0, 3)], "small:4b"),                                  # removed since: the setting's
    ([("⏰ Digest", "big:9b", 0, 5), ("Secret", "big:9b", 1, 4), ("Notes", "small:4b", 0, 3)], "small:4b"),
])
async def test_the_model_of_the_newest_chat_is_warmed(monkeypatch, chats, loaded):
    import sqlite3

    from engine.llm.backends import embed_guard

    store = sqlite3.connect(":memory:", check_same_thread=False)
    store.row_factory = sqlite3.Row
    store.execute("CREATE TABLE conversations (title TEXT, model TEXT, temporary INT, updated_at INT)")
    store.executemany("INSERT INTO conversations VALUES (?, ?, ?, ?)", chats)
    done = []

    async def load_model(services, name, evict=False, still_idle=None):
        done.append((name, evict))
        return True

    async def load_ahead(client, name):
        done.append(name)

    async def get(name):
        return SimpleNamespace(source="ollama") if name in ("big:9b", "small:4b") else None

    monkeypatch.setattr(warm_up, "load_model", load_model)
    monkeypatch.setattr(embed_guard, "load_ahead", load_ahead)
    services = _services("small:4b")
    services.settings.memory = SimpleNamespace(embedding_model="embed:1")
    services.models, services.ollama = SimpleNamespace(get=get), None
    services.database = SimpleNamespace(query=lambda sql, params=(): store.execute(sql, params).fetchall())
    assert await warm_up.warm_up_default_model(services) is True
    assert done == [(loaded, False), "embed:1"]                                  # never another model out
