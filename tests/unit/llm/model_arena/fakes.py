"""
Fake backends of the Model Arena tests: an Ollama that loads, evicts and streams like the real one (and records which
models were loaded at once), a residency policy of a small or a large GPU, the memory planner's estimate, a GPU probe.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace

GB = 1024 ** 3


@dataclass
class FakeGpu:
    available: bool = True
    total_mb: int = 8192
    used_mb: int = 0
    free_mb: int = 0


class FakeOllama:
    """Ollama's /api/ps, unload, an empty load request and streamed answers of `pieces` tokens."""

    def __init__(self, loaded: list[dict] | None = None, pieces: int = 6, fail: set[str] | None = None,
                 delay_s: float = 0.0):
        self.loaded = [dict(row) for row in loaded or []]
        self.pieces, self.fail, self.delay_s = pieces, fail or set(), delay_s
        self._loaded_context = {row["name"]: row["context_length"] for row in self.loaded if row.get("context_length")}
        self.gpu = SimpleNamespace(background_holders=[])
        self.together_seen: list[set[str]] = []    # the arena models loaded at the same time, at each answer
        self.calls: list[tuple] = []
        self.closed: list[str] = []
        self.available = True

    def names(self) -> list[str]:
        return [row["name"] for row in self.loaded]

    async def is_available(self) -> bool:
        return self.available

    async def loaded_models(self, max_age: float = 2.0) -> list[dict]:
        return [dict(row) for row in self.loaded]

    async def unload_model(self, name: str) -> None:
        self.calls.append(("unload", name))
        self.loaded = [row for row in self.loaded if row["name"] != name]

    def _load(self, name: str, options: dict | None) -> None:
        if name not in self.names():
            context = (options or {}).get("num_ctx")
            self.loaded.append({"name": name, "size": 5 * GB, "size_vram": 5 * GB, "context_length": context})
        if options and options.get("num_ctx"):
            self._loaded_context[name] = options["num_ctx"]

    async def chat(self, name: str, messages: list, options: dict | None = None, **_):
        self.calls.append(("chat", name, dict(options or {}), len(messages)))
        self._load(name, options)
        return {"role": "assistant", "content": ""}

    async def chat_stream(self, name, messages, tools=None, think=None, options=None, **_):
        self.calls.append(("stream", name, dict(options or {}), think, [m["role"] for m in messages]))
        if name in self.fail:
            raise RuntimeError(f"{name} refused the request")
        self._load(name, options)
        self.together_seen.append(set(self.names()))
        try:
            for index in range(self.pieces):
                if self.delay_s:
                    await asyncio.sleep(self.delay_s)
                yield {"message": {"content": f"w{index} ", "thinking": ""}, "done": False}
            yield {"message": {"content": ""}, "done": True, "eval_count": self.pieces, "eval_duration": 2e8,
                   "prompt_eval_count": 12, "prompt_eval_duration": 3e7, "load_duration": 1.5e9,
                   "done_reason": "stop"}
        finally:
            self.closed.append(name)


class FakeResidency:
    """A GPU on which `capacity` arena-size models fit at once."""

    def __init__(self, ollama: FakeOllama, capacity: int = 1):
        self.ollama, self.capacity = ollama, capacity
        self.turns = []

    def invalidate(self) -> None:
        pass

    async def can_coexist(self, names) -> bool:
        return len(set(names)) <= self.capacity

    async def fits_alongside(self, name: str) -> bool:
        others = [n for n in self.ollama.names() if n != name]
        return len(others) + 1 <= self.capacity

    def chat_turn_running(self, name) -> bool:
        return False

    def turn_started(self) -> None:
        self.turns.append("started")

    def turn_finished(self, model_name=None) -> None:
        self.turns.append("finished")


class FakePlanner:
    async def fit_estimate(self, info, context: int) -> dict:
        return {"needed_mb": 4000 + context // 1024, "fits": True}


@dataclass
class FakeInfo:
    name: str
    source: str = "ollama"
    capabilities: list = field(default_factory=lambda: ["completion"])
    size_bytes: int = 5 * GB
    parameter_size: str = "8B"
    quantization: str = "Q4_K_M"
    family: str = "qwen3"

    @property
    def has_thinking(self) -> bool:
        return "thinking" in self.capabilities


def services(ollama: FakeOllama, capacity: int = 1, models: list | None = None):
    """The services the arena reads (no settings: no engine model queue)."""
    infos = models or [FakeInfo("alpha:4b"), FakeInfo("beta:8b", capabilities=["completion", "thinking"]),
                       FakeInfo("nomic-embed-text", capabilities=["embedding"]),
                       FakeInfo("remote-x", source="remote")]

    async def list_models(check: bool = False):
        return list(infos)

    return SimpleNamespace(ollama=ollama, residency=FakeResidency(ollama, capacity), memory_planner=FakePlanner(),
                           models=SimpleNamespace(list_models=list_models), model_queue=None)


def gpu_probe(used: list[int]):
    """A probe answering the given used-MB values one after the other (the last one repeated)."""
    values = list(used)

    async def probe():
        value = values.pop(0) if len(values) > 1 else values[0]
        return FakeGpu(used_mb=value, free_mb=8192 - value)

    return probe
