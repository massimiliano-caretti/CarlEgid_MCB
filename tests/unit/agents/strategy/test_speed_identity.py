"""P1-7 (5): speeds are kept per model identity (name@digest+backend); the plain name's measures move once."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.strategy import speed_identity
from engine.agents.strategy.strategy_budget import SpeedStore


def test_identity_from_the_loaded_digest_and_the_backend():
    speed_identity.forget()

    class Ollama:
        backends = ()
        dispatch = None

        async def loaded_models(self):
            return [{"name": "m:4b", "digest": "96f38c742e0a10e1"}]

        async def list_models(self):
            raise AssertionError("not needed when loaded")

    services = SimpleNamespace(ollama=Ollama())
    assert asyncio.run(speed_identity.identity(services, "m:4b")) == "m:4b@96f38c742e0a"
    assert speed_identity.plain("m:4b@96f38c742e0a+llamacpp") == "m:4b"
    assert asyncio.run(speed_identity.identity(SimpleNamespace(), "m:4b")) == "m:4b"


def test_the_plain_entry_moves_to_the_first_identity_once():
    store = SpeedStore(None)
    store.record_call("m:4b", "pc", 2000, 2.0, 200, 4.0)                  # measured before identities
    assert store.entry("m:4b@abc", "pc")["prefill_samples"] == 1          # read through the plain name
    store.record_call("m:4b@abc", "pc", 2000, 1.0, 200, 2.0)
    assert store.entry("m:4b@abc", "pc")["prefill_samples"] == 2 and "m:4b|pc" not in store._entries   # moved once
    assert store.entry("m:4b", "pc")["prefill_samples"] == 2      # the plain name finds its newest identity
    store.record_call("m:4b@def", "pc", 2000, 1.0, 200, 2.0)              # another digest: its own, fresh entry
    assert store.entry("m:4b@def", "pc")["prefill_samples"] == 1


def test_the_backend_that_really_served_and_the_split_placement():
    """I219-8: after a llama.cpp failure that fell back to Ollama the speeds are Ollama's; a split load is its own."""
    speed_identity.forget()

    class LlamaCpp:
        def handles(self, model, messages):
            return True

    LlamaCpp.__module__ = "engine.llm.backends.llamacpp.backend"

    class Ollama:
        backends = (LlamaCpp(),)
        dispatch = None
        served_by: dict = {}

        async def loaded_models(self):
            return [{"name": "m:24b", "digest": "00a755688d0f11", "size": 13853, "size_vram": 5786}]

    ollama = Ollama()
    services = SimpleNamespace(ollama=ollama)
    assert asyncio.run(speed_identity.identity(services, "m:24b")) == "m:24b@00a755688d0f+llamacpp"   # predicted
    ollama.served_by = {"m:24b": ""}                                          # its last call was served by Ollama
    assert asyncio.run(speed_identity.identity(services, "m:24b")) == "m:24b@00a755688d0f~split"
    assert speed_identity.plain("m:24b@00a755688d0f~split") == "m:24b"


def test_the_identity_without_placement_moves_to_the_placed_one_once():
    store = SpeedStore(None)
    store.record_call("m:4b@abc", "pc", 2000, 2.0, 200, 4.0)
    store.record_call("m:4b@abc~split", "pc", 2000, 2.0, 200, 4.0)
    assert store.entry("m:4b@abc~split", "pc")["prefill_samples"] == 2 and store.entry("m:4b@abc", "pc") is None
