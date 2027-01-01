"""
An Ollama model served by CarlEgid's llama-server on a card another program shares
(engine/llm/backends/llamacpp/local_gpu.py, _ollama_makes_room): split between the card and the processor it is far
slower than on Ollama, which may put the other program's model out. Nothing is unloaded by CarlEgid for it.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.llm.backends.llamacpp.common import MB, BackendUnavailable
from engine.llm.backends.llamacpp.gpu_fit import GpuPlan
from engine.llm.backends.llamacpp.local_gpu import LocalGpuMixin
from tests.support.ollama_owner_fakes import KEEP_ALIVE, KEEP_ALIVE_S, Warm, as_carlegids, iso

BLOCKS, LAYER_MB = 32, 200


def plan(free_mb: int) -> GpuPlan:
    return GpuPlan(min(BLOCKS + 1, max(0, free_mb // LAYER_MB)))


class Backend(LocalGpuMixin):
    def __init__(self, own=(), foreign=(), local=(), down=False):
        warm = Warm()
        rows = as_carlegids(warm, [{"name": name, "size_vram": mb * MB} for name, mb in own])
        rows += [{"name": name, "size_vram": mb * MB, "expires_at": iso(KEEP_ALIVE_S / 2)} for name, mb in foreign]

        async def list_running():
            if down:
                raise ConnectionError("no Ollama")
            return rows

        self._ollama = SimpleNamespace(warm=warm, _keep_alive=KEEP_ALIVE, list_running=list_running)
        self.local, self.refused = set(local), []

    def local_model(self, name):
        return object() if name in self.local else None

    def _not_applicable(self, model):
        self.refused.append(model)


def ask(backend: Backend, free_mb: int) -> None:
    asyncio.run(backend._ollama_makes_room(SimpleNamespace(name="quill:9b"), plan, free_mb, BLOCKS))


def test_a_model_split_by_another_programs_model_is_left_to_ollama():
    backend = Backend(foreign=[("other:4b", 3600)])
    with pytest.raises(BackendUnavailable, match=r"other:4b.*3600 MB"):
        ask(backend, 3400)
    assert backend.refused == ["quill:9b"]                        # kept for the crash window: no change mid-turn


@pytest.mark.parametrize("backend, free_mb", [
    (Backend(foreign=[("other:4b", 600)]), 7000),                 # whole on the card already
    (Backend(own=[("mine:4b", 3600)]), 3400),                     # CarlEgid's own model: it leaves as before
    (Backend(), 3400),                                            # nothing of Ollama there: Ollama would split it too
    (Backend(foreign=[("other:tiny", 50)]), 3400),                # what it holds would not give one more layer
    (Backend(foreign=[("other:4b", 3600)], local=["quill:9b"]), 3400),     # a GGUF of its own: no Ollama to go to
    (Backend(down=True), 3400),
])
def test_otherwise_llama_server_starts_as_before(backend, free_mb):
    ask(backend, free_mb)
    assert backend.refused == []
