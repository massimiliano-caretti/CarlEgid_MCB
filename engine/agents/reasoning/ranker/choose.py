"""
The learned chooser on a turn (RSN-M4, switch reasoning.method_ranker, OFF): after the Intent Contract is built and
every source has met the single hint slot (turn.py), the saved winner (weights.py) may exchange the slot's method or
experience hint for another admissible candidate, or withdraw it for silence. Nothing else.

  candidates  the turn's admissible methods (RSN-2) and experiences (RSN-8) and silence; D = the slot's holder now
  fallback    D is kept, and why recorded, when: the switch is off (nothing runs, nothing is recorded); the slot is
              held by a source the ranker does not rank (simulation, rule, plan, assistant); one candidate only; no
              structure features; the weights missing, unreadable, of another contract or digest; the structure's
              feature version, the method library's version or the turn's main model not among the trained ones;
              an embedding the model needs not in the turn's embedding cache; an error; or the choice itself taking
              longer than BUDGET_MS (the weights file is read once and cached by its size and modification time)
  embedding   only a model whose contract carries one reads it, and only from the turn's embedding cache with the
              exact key the turn's own prefetch used (cache-only: peek, no counter touched, never an embed call)

No inference request, no GPU, no tool, no file written: a few dictionary lookups (microseconds for the logistic).
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from engine.agents.reasoning import slot
from engine.agents.reasoning.ranker import weights
from engine.agents.reasoning.ranker.contract import METHOD, SILENCE, candidates, feature_version, of_hint, structure_values

logger = logging.getLogger(__name__)
BUDGET_MS = 5.0


def enabled(loop: Any) -> bool:
    reasoning = getattr(getattr(getattr(loop, "_services", None), "settings", None), "reasoning", None)
    return getattr(reasoning, "method_ranker", False) is True


def weights_path(loop: Any) -> Path | None:
    data_dir = getattr(getattr(getattr(getattr(loop, "_services", None), "settings", None), "paths", None),
                       "data_dir", None)
    return Path(data_dir) / weights.FILE if data_dir else None


def cached_embedding(loop: Any) -> list[float] | None:
    """The request's vector from the turn's embedding cache, with the key the turn's prefetch used; None on a miss."""
    from engine.llm.backends import embedding_prompts

    services = getattr(loop, "_services", None)
    cache = getattr(getattr(services, "ollama", None), "embedding_cache", None)
    model = getattr(getattr(getattr(services, "settings", None), "memory", None), "embedding_model", "")
    text = getattr(loop, "_request_text", "") or ""
    if cache is None or not model or not text.strip():
        return None
    return cache.peek(model, embedding_prompts.query_text(model, text))


def _model_name(loop: Any) -> str:
    return str(getattr(getattr(getattr(loop, "_config", None), "model", None), "name", "") or "")


def _refusal(loop: Any, exposure: Any, payload: dict) -> str:
    """Why this turn's inputs do not match what the weights learned from ("" = they do)."""
    if feature_version(exposure.features) != payload.get("feature_version"):
        return "structure feature version"
    if exposure.admissible and exposure.library_version not in (payload.get("library_versions") or []):
        return "method library version"
    models = payload.get("primary_models") or []
    if models and _model_name(loop) not in models:
        return "main model not trained on"
    return ""


def _text(loop: Any, choice: Any) -> str:
    """The one-line hint of the chosen method card or experience ("" when it cannot be found)."""
    if choice.kind == METHOD:
        from engine.agents.reasoning.methods import matcher
        from engine.agents.reasoning.methods.library import load

        card = next((c for c in load() if c.key == choice.key), None)
        return matcher.hint_text(card) if card is not None else ""
    from engine.agents.reasoning.experience.store import ExperienceStore

    database = getattr(getattr(loop, "_services", None), "database", None)
    entry = next((e for e in ExperienceStore(database).by_status() if e.key == choice.key), None) if database else None
    return entry.hint(slot.HINT_CHARS - len(slot.PREFIX)) if entry is not None else ""


def decide(loop: Any, exposure: Any, path: Path | None) -> tuple[Any, Any, dict]:
    """(D, the choice, the record) of this turn; the choice is D whenever a fallback applies."""
    holder = exposure.hint_source if exposure.hint_sent else ""
    default = of_hint(holder, exposure.chosen)
    record: dict[str, Any] = {"default": default.name, "choice": default.name, "fallback": ""}
    contract = getattr(loop, "intent", None)
    if (holder and holder not in slot.RANKED) or (not holder and getattr(contract, "hint", "")):
        record["fallback"] = f"slot held by {holder or 'an unrecorded hint'}"
        return default, default, record
    cands = candidates(exposure.admissible, sorted(exposure.experience_scores))
    if default not in cands:
        cands = tuple(sorted({*cands, default}))
    structure = structure_values(exposure.features)
    if len(cands) < 2 or not structure:
        record["fallback"] = "one candidate" if len(cands) < 2 else "no structure features"
        return default, default, record
    chooser, payload, reason = weights.load(path) if path is not None else (None, None, "no data folder")
    if chooser is None:
        record["fallback"] = reason
        return default, default, record
    record.update(winner=payload["winner"], weights=payload["digest"][:12], candidates=len(cands))
    reason = _refusal(loop, exposure, payload)
    embedding = None
    if not reason and payload.get("embedding_dim"):
        embedding = cached_embedding(loop)
        if embedding is None or len(embedding) != payload["embedding_dim"]:
            reason = "request embedding not cached"
    if reason:
        record["fallback"] = reason
        return default, default, record
    started = time.perf_counter()
    choice = chooser.choose(structure, cands, default, embedding)
    record.update(choice=choice.name, choose_ms=round((time.perf_counter() - started) * 1000, 4))
    return default, choice, record


def apply_turn(loop: Any, exposure: Any, path: Path | None = None) -> dict | None:
    """The turn's call (turn.py), with the switch on: decide, then exchange or withdraw the hint. Never raises."""
    if not enabled(loop) or exposure is None:
        return None
    started = time.perf_counter()
    record: dict[str, Any] = {}
    try:
        default, choice, record = decide(loop, exposure, path if path is not None else weights_path(loop))
        if choice != default and record["choose_ms"] > BUDGET_MS:
            record.update(choice=default.name, fallback=f"timeout ({record['choose_ms']:.2f} ms > {BUDGET_MS:g} ms)")
        elif choice != default:
            contract = getattr(loop, "intent", None)
            if choice.kind == SILENCE:
                changed = slot.withdraw(contract, exposure)
            else:
                changed = slot.take(contract, exposure, choice.kind, choice.key, _text(loop, choice))
            if not changed:
                record.update(choice=default.name, fallback="the choice could not take the slot")
    except Exception as exc:                          # a help, never a reason to fail the turn: D stays
        logger.debug("Method ranker not applied: %s", exc)
        record = {**record, "choice": record.get("default", ""), "fallback": f"error ({type(exc).__name__})"}
    record["ms"] = round((time.perf_counter() - started) * 1000, 3)
    exposure.ranker = record
    exposure.item_ms["ranker"] = record["ms"]
    return record
