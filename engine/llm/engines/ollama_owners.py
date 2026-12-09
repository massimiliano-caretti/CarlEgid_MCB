"""
Whose are the models Ollama holds (the engine selector: calibration.py, calibration_driver.py, lifecycle.py).

The rule: CarlEgid moves ONLY its own models, and only when they are idle; a model another program (or another user of
the same Ollama) loaded is never unloaded. The engine calibration waits for it to leave (a reason to wait, like another
program on the GPU) and a colibrì / vLLM / Strata start is refused with the reason (the turn goes on with Ollama).

Ollama does not say who loaded a model; CarlEgid knows its own requests (OllamaClient.warm, warm_state.WarmTracker:
its chat and generate calls, and its embedding calls, so its own bge-m3 is never waited for as another program's):
  own        CarlEgid's last request to the model is the one its /api/ps expires_at counts from: the last use ended
             within one request of CarlEgid's start, with CarlEgid's keep_alive (external_turns._ours); or the caller
             names it (`mine`: the model a calibration run is measuring)
  leaving    its expires_at is already past (Ollama is unloading it): neither waited for nor unloaded
  foreign    any other model holding GPU memory: not asked for by this CarlEgid since its start (or since CarlEgid
             unloaded it), used by another program after CarlEgid's request (its expires_at moved), kept with another
             keep_alive (forever...). What cannot be told counts as foreign (no tracker, a keep_alive that cannot be
             read, no expires_at): never unloaded by mistake; at worst the calibration waits for the model's own
             keep_alive. A model of another program wholly in RAM (size_vram 0) is not on the GPU: left alone and not
             waited for.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Collection

from engine.llm.residency.external_turns import _ours, _wall, keep_alive_seconds


@dataclass
class Held:
    own: list[str] = field(default_factory=list)          # CarlEgid's own loaded models (may move when idle)
    foreign: list[str] = field(default_factory=list)      # another program's models on the GPU (never unloaded)
    leaving: list[str] = field(default_factory=list)      # expires_at already past: Ollama unloads them now

    def owns(self, model: str) -> bool:
        return bool(variants(model) & {name for own in self.own for name in variants(own)})

    def reason(self) -> str:
        """Why the GPU is not CarlEgid's to free ("" = nothing foreign on it)."""
        if not self.foreign:
            return ""
        more = f" and {len(self.foreign) - 1} more" if len(self.foreign) > 1 else ""
        return f"another program's model {self.foreign[0]}{more} is loaded on Ollama (CarlEgid never unloads it)"


def variants(name: Any) -> set[str]:
    """The names Ollama and CarlEgid may give one model ("m" and "m:latest")."""
    text = str(name or "").strip()
    if not text:
        return set()
    return {text, text.removesuffix(":latest")} if text.endswith(":latest") else \
        ({text, f"{text}:latest"} if ":" not in text else {text})


def _carlegids(names: set[str], expires_at: str, warm: Any, keep_alive_s: float | None) -> bool:
    owner = getattr(warm, "owner", None)
    if owner is None:
        return False
    return any((record := owner(name)) is not None and _ours(expires_at, record, keep_alive_s) for name in names)


async def held(ollama: Any, mine: Collection[str] = (), now: float | None = None) -> Held:
    """Ollama's loaded models now (/api/ps asked now), CarlEgid's own and another program's on the GPU. An Ollama
    without loaded_models holds nothing; one that does not answer raises (the caller decides)."""
    reader = getattr(ollama, "loaded_models", None)
    if reader is None:
        return Held()
    return classify(ollama, await reader(max_age=0), mine, now)


def classify(ollama: Any, entries: list[dict] | None, mine: Collection[str] = (), now: float | None = None) -> Held:
    """held() on /api/ps entries already read (`carlegid monitor` reuses the client's cached answer): no request."""
    warm = getattr(ollama, "warm", None)
    keep_alive_s = keep_alive_seconds(getattr(ollama, "_keep_alive", None))
    now = time.time() if now is None else now
    named = {name for item in mine for name in variants(item)}
    found = Held()
    for entry in entries or []:
        name = str(entry.get("name") or entry.get("model") or "")
        names = variants(name) | variants(entry.get("model"))
        if not name:
            continue
        expires_at = str(entry.get("expires_at") or "")
        until = _wall(expires_at) if expires_at else None
        if until is not None and until <= now:
            found.leaving.append(name)                         # leaving: Ollama unloads it already
            continue
        if names & named or _carlegids(names, expires_at, warm, keep_alive_s):
            found.own.append(name)
        elif entry.get("size_vram") is None or int(entry.get("size_vram") or 0) > 0:
            found.foreign.append(name)
    return found


__all__ = ["Held", "classify", "held", "variants"]
