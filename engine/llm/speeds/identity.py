"""
Which model the measured speeds belong to (P1-7 point 5, TODO item 83): "qwen3.5:4b@96f38c742e0a+llamacpp".

The speed store (engine.llm.speeds.store.SpeedStore) was keyed by model name + machine only, so after an `ollama pull` that
changed the weights, or when the same model ran on llama.cpp instead of Ollama (other speeds: other kernels, another
cache), the old averages kept steering the time budgets. The identity adds:
  @digest    the first 12 characters of the model's digest (Ollama /api/ps when loaded, else /api/tags; cached
             DIGEST_CACHE_S per model); unknown -> no suffix
  +llamacpp  when a backend other than Ollama serves the model's calls: the one that served its LAST finished call
             (OllamaClient.served_by: a llama.cpp failure that fell back to Ollama counts as Ollama), else the
             one whose handles() says so for a text request (I219-8, the external report of 2026-10-25)
  ~split     the model is loaded partly on the CPU (/api/ps size_vram below SPLIT_SHARE of its size; ps_sizes gives
             a MoE its file size): other speeds than the same weights whole on the GPU
A new digest, backend or placement starts its own entry; the old entry of the plain name, or of the same identity
without the placement, is MOVED to the first identity of that name (SpeedStore._entry): no measure is lost.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

DIGEST_CACHE_S = 600.0
SPLIT_SHARE = 0.97                   # = residency.SPLIT_THRESHOLD
_digests: dict[str, tuple[float, str]] = {}


def plain(identity: str) -> str:
    """The model name of an identity ("qwen3.5:4b@96f38c742e0a+llamacpp" -> "qwen3.5:4b")."""
    return identity.split("@", 1)[0].split("+", 1)[0].split("~", 1)[0]


def unplaced(identity: str) -> str:
    """The identity without its placement ("m@d+llamacpp~split" -> "m@d+llamacpp")."""
    return identity.split("~", 1)[0]


async def _digest(ollama: Any, model: str) -> str:
    cached = _digests.get(model)
    if cached and time.monotonic() - cached[0] < DIGEST_CACHE_S:
        return cached[1]
    found = ""
    for source in ("loaded_models", "list_models"):
        try:
            rows = await getattr(ollama, source)()
        except Exception:
            continue
        found = next((str(row.get("digest") or "") for row in rows if model in (row.get("name"), row.get("model"))), "")
        if found:
            break
    _digests[model] = (time.monotonic(), found[:12])
    return found[:12]


async def _parts(ollama: Any, model: str) -> tuple[str, str]:
    digest = await _digest(ollama, model)
    served = getattr(ollama, "served_by", {}) or {}
    backend = served[model] if model in served else next(
        (type(b).__module__.rsplit(".", 2)[-2] for b in (*getattr(ollama, "backends", ()),
         getattr(ollama, "dispatch", None)) if b is not None and b.handles(model, [])), "")
    return digest, backend


async def parts(services: "ModelAccess", model: str) -> tuple[str, str] | None:
    """(digest, backend) of the model on this engine, "" where not known ("" backend = Ollama); None when nothing
    can be asked (no model client, or it failed). Never raises; the model x task table keys its rows by them."""
    ollama = getattr(services, "ollama", None)
    if not model or ollama is None:
        return None
    try:
        return await _parts(ollama, model)
    except Exception:
        return None


async def identity(services: "ModelAccess", model: str) -> str:
    """The speed identity of the model on this engine (never raises; the plain name when nothing is known)."""
    ollama = getattr(services, "ollama", None)
    if not model or ollama is None:
        return model
    try:
        digest, backend = await _parts(ollama, model)
        split = await _split(ollama, model) if not backend else False
    except Exception:
        return model
    return model + (f"@{digest}" if digest else "") + (f"+{backend}" if backend else "") + ("~split" if split else "")


async def _split(ollama: Any, model: str) -> bool:
    """The model is loaded and partly on the CPU (Ollama's /api/ps; not loaded = not known = whole)."""
    try:
        rows = await ollama.loaded_models()
    except Exception:
        return False
    row = next((r for r in rows if model in (r.get("name"), r.get("model"))), None)
    return bool(row and row.get("size") and (row.get("size_vram") or 0) < SPLIT_SHARE * row["size"])


def forget() -> None:
    """Tests: no cached digest."""
    _digests.clear()


__all__ = ["DIGEST_CACHE_S", "SPLIT_SHARE", "forget", "identity", "parts", "plain", "unplaced"]
