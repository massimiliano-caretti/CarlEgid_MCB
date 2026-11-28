"""A model pulled outside CarlEgid shows up when the list is opened, or after a day (live 2026-10-24: lfm2.5:8b)."""

from __future__ import annotations

import asyncio

from engine.llm.catalogue import model_registry as R


class Client:
    def __init__(self):
        self.names = ["qwen3.5:4b"]
        self.tags_calls = 0

    async def list_models(self):
        self.tags_calls += 1
        return [{"name": name, "details": {}} for name in self.names]

    async def show_model(self, name):
        return {"capabilities": ["completion"], "model_info": {}}


def test_checked_when_the_list_is_opened_and_once_a_day(tmp_path, monkeypatch):
    client = Client()
    registry = R.ModelRegistry(client, tmp_path)
    clock = [1000.0]
    monkeypatch.setattr(R.time, "monotonic", lambda: clock[0])

    def names(check=False):
        return sorted(m.name for m in asyncio.run(registry.list_models(check=check)))

    registry._last_checked = clock[0]
    assert names() == ["qwen3.5:4b"]
    client.names.append("lfm2.5:8b")
    calls = client.tags_calls
    assert names() == ["qwen3.5:4b"] and client.tags_calls == calls      # an internal caller: no request at all
    assert names(check=True) == ["lfm2.5:8b", "qwen3.5:4b"]              # the person opened the list
    client.names.append("lfm2.5:24b")
    clock[0] += R.LIST_RECHECK_S                                          # a day later, whoever asks
    assert "lfm2.5:24b" in names()
