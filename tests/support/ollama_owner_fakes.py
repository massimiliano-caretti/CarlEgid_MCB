"""
The models a fake Ollama holds, for the engine selector's tests (engine/llm/engines/ollama_owners.py): /api/ps entries
with their expires_at and size_vram, and the request tracker (OllamaClient.warm) that tells CarlEgid's own models from
another program's. loaded_models / unload_model behave as OllamaClient's; nothing is sent anywhere.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from types import SimpleNamespace

KEEP_ALIVE = "30m"
KEEP_ALIVE_S = 1800
GB = 1 << 30


def iso(offset_s: float) -> str:
    """An /api/ps expires_at `offset_s` seconds from now."""
    return datetime.fromtimestamp(time.time() + offset_s, tz=timezone.utc).isoformat()


class Warm:
    """warm_state.WarmTracker's owner(): CarlEgid's last request to each model."""

    def __init__(self):
        self.records: dict[str, SimpleNamespace] = {}

    def owner(self, model):
        return self.records.get(model)

    def forget_model(self, model=None):
        if model is None:
            self.records.clear()
        else:
            self.records.pop(model, None)


def as_carlegids(warm: Warm, entries: list[dict]) -> list[dict]:
    """/api/ps rows of models CarlEgid itself used just now (its request recorded in `warm`, expires_at one keep_alive
    away): the ones a start may unload (engine/llm/engines/ollama_owners.py). Changed in place and returned."""
    for entry in entries:
        entry.setdefault("expires_at", iso(KEEP_ALIVE_S))
        warm.records[str(entry.get("name") or entry.get("model"))] = SimpleNamespace(at=time.time())
    return entries


class LoadedModels:
    def __init__(self):
        self.warm, self._keep_alive = Warm(), KEEP_ALIVE
        self.ps: dict[str, dict] = {}
        self.unloaded: list[str] = []

    def load(self, name: str, owner: str = "carlegid", vram: bool = True) -> None:
        """`name` loaded and last used now: by CarlEgid ("carlegid"), by another program ("other"), or by another
        program after CarlEgid used it an hour ago ("after")."""
        if owner == "carlegid":
            self.warm.records[name] = SimpleNamespace(at=time.time())
        elif owner == "after":
            self.warm.records[name] = SimpleNamespace(at=time.time() - 3600)
        else:
            self.warm.records.pop(name, None)
        self.ps[name] = {"name": name, "model": name, "size": 4 * GB, "size_vram": 4 * GB if vram else 0,
                         "expires_at": iso(KEEP_ALIVE_S)}

    def leaving(self, name: str) -> None:
        """Ollama unloads it already (keep_alive 0: expires_at now)."""
        self.ps[name]["expires_at"] = iso(-1)

    async def loaded_models(self, max_age=0):
        return [dict(entry) for entry in self.ps.values()]

    async def unload_model(self, model):
        self.unloaded.append(model)
        self.ps.pop(model, None)
        self.warm.forget_model(model)


__all__ = ["GB", "KEEP_ALIVE", "LoadedModels", "Warm", "as_carlegids", "iso"]
