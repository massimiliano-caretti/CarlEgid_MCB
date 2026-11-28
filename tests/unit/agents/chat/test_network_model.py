"""A network user on Auto uses the model already loaded (router.network_uses_loaded_model, the owner, 2026-11-06)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.chat.preparation import AUTO_MODEL


def _preparation(enabled=True, resident="qwen3.5:9b", installed=True):
    class Models:
        async def get(self, name):
            return SimpleNamespace(name=name) if installed else None

    class Residency:
        async def resident_model(self):
            return SimpleNamespace(name=resident) if resident else None

    services = SimpleNamespace(settings=SimpleNamespace(router=SimpleNamespace(network_uses_loaded_model=enabled)),
                               residency=Residency(), models=Models())
    return None, services


def test_a_network_user_on_auto_gets_the_loaded_model_and_nobody_else_does():
    from engine.agents.chat import preparation

    owner_class = next(value for value in vars(preparation).values()
                       if isinstance(value, type) and hasattr(value, "_loaded_for_network"))

    def run(restricted=True, model=AUTO_MODEL, **kwargs):
        _, services = _preparation(**kwargs)
        holder = object.__new__(owner_class)
        holder._services = services
        return asyncio.run(holder._loaded_for_network(SimpleNamespace(restricted=restricted, model=model)))

    assert run() == "qwen3.5:9b"
    assert run(restricted=False) == ""                    # the owner at his computer: the usual route
    assert run(model="gemma4:12b-it-qat") == ""            # a model he chose: his choice
    assert run(enabled=False) == "" and run(resident=None) == "" and run(installed=False) == ""
