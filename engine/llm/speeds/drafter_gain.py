"""
The drafter rule (Strata's, approved by the owner on 2026-12-09): a speculative drafter of llama-server - a draft file
(DFlash2, DFlash, DSpark, EAGLE-3, a small model), a model's own MTP head, or prompt-lookup n-grams - stays on for a
kind of turn only where a measurement on this computer found it at least llamacpp.draft_min_gain (10%) faster in
generated tokens per second than the same model without it. Where it is not, it is off for that kind; a drafter that
loses on every kind measured is not loaded at all (its VRAM goes back to the model's experts). Not measured yet: the
drafter as configured (as before).

The measures come from the engine calibration while the GPU is free (engine/llm/engines/calibration_drafters.py): the
model started with its drafter and without it (each start planned as usual, so the start without it gives the
drafter's VRAM to the experts), the same prompts of each kind at temperature 0 (the same tokens come out: a drafter
never changes an answer). data/drafter_gain.json, one entry per model + machine:

    model, machine     the model's name; machine_key of this computer
    drafter            identity of the speculation args measured (their mode and options, the draft file's size and
                       time): another drafter, n_max or file is not this measure
    mode               what llama-server ran: draft-dflash2, draft-mtp, ngram-mod, draft (a draft model alone)
    build              the llama-server measured (another build is measured again; the last verdict holds meanwhile)
    measured_at        when; error: why nothing was measured ("" = measured)
    kinds              {kind: {on_tps, off_tps, on_ttft_s, off_ttft_s, tokens}}: decode tokens per second with the
                       drafter and without it, the seconds to the first token (a drafter's cost before it), tokens

A /v1 request that carries tools (a coding harness) is of kind CODE (request_kind.tell_api_request). A start whose
kind is not known (a /v1 request without tools, a warm-up) keeps the drafter when it gains on the mix of the kinds
measured (their mean gain), as Strata decides on a mix of code and chat.

Read by the llama.cpp backend at every server start (llama-server b13043 has no per-request switch: the request
schema's "speculative.*" fields are compiled out, tools/server/server-schema.cpp "#if 0"), by Settings > Models and,
read only, by the live metrics (view(), status()).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from pathlib import Path
from statistics import mean
from typing import Any

from engine.llm.context import request_kind

logger = logging.getLogger(__name__)

FILE_NAME = "drafter_gain.json"
VERSION = 1
DEFAULT_MIN_GAIN = 0.10                  # llamacpp.draft_min_gain: 10% faster in generated tokens per second
KINDS = (request_kind.CHAT, request_kind.CODE, request_kind.EDIT, request_kind.QUOTE)
CELL_FIELDS = ("on_tps", "off_tps", "on_ttft_s", "off_ttft_s", "tokens")
_STORES: dict[str, "DrafterGainStore"] = {}
_LOCK = threading.Lock()


def min_gain(settings: Any) -> float:
    """llamacpp.draft_min_gain as a share (0.10 = 10%), never below 0."""
    try:
        return max(0.0, float(getattr(settings, "draft_min_gain", DEFAULT_MIN_GAIN)))
    except (TypeError, ValueError):
        return DEFAULT_MIN_GAIN


def drafter_key(args: list[str]) -> str:
    """The identity of a start's speculation args: their options, and the draft file's size and time when there is
    one (another file or n_max is another drafter, measured again)."""
    parts = [str(arg) for arg in args]
    if "--model-draft" in args[:-1]:
        try:
            found = os.stat(args[args.index("--model-draft") + 1])
            parts += [str(found.st_size), str(int(found.st_mtime))]
        except OSError:
            parts.append("missing")
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()[:16]


def gain(cell: dict | None) -> float | None:
    """How much faster the drafter writes: on / off - 1 (None = not measured both ways)."""
    on, off = (cell or {}).get("on_tps"), (cell or {}).get("off_tps")
    if not isinstance(on, (int, float)) or not isinstance(off, (int, float)) or off <= 0 or on < 0:
        return None
    return on / off - 1


def gains(entry: dict | None) -> dict[str, float]:
    """{kind: gain} of the kinds measured both ways."""
    found = {kind: gain(cell) for kind, cell in ((entry or {}).get("kinds") or {}).items()}
    return {kind: value for kind, value in found.items() if value is not None}


def choose(entry: dict | None, threshold: float, kind: str | None) -> tuple[bool | None, str]:
    """
    (on, why) for a start of `kind` (None: not known): True = the drafter kept, False = left out, None = no verdict
    (nothing measured, or not this kind: the drafter as configured). Slower than the threshold on every kind measured:
    False whatever the kind (not loaded at all).
    """
    found = gains(entry)
    if not found:
        return None, ""
    if all(value < threshold for value in found.values()):
        return False, f"under +{threshold:.0%} on every kind measured: not loaded"
    if kind in found:
        return found[kind] >= threshold, f"{kind} measured {found[kind]:+.0%}"
    if kind is None:
        mix = mean(found.values())
        return mix >= threshold, f"kind not known: the mix of the kinds measured {mix:+.0%}"
    return None, ""


def view(entry: dict | None, threshold: float, current: str | None = None) -> dict[str, Any]:
    """A measure for Settings > Models and the live metrics: per kind its speeds, gain and verdict; `loaded` False
    when the drafter loses everywhere (None = nothing measured); `stale` when `current` (the drafter configured now)
    is not the one measured."""
    found = gains(entry)
    if entry is None:
        return {"measured_at": None, "kinds": {}, "loaded": None, "stale": False, "error": ""}
    kinds = {}
    for kind, cell in (entry.get("kinds") or {}).items():
        value = found.get(kind)
        kinds[kind] = {**{key: cell.get(key) for key in CELL_FIELDS},
                       "gain": None if value is None else round(value, 4),
                       "on": None if value is None else value >= threshold}
    return {"measured_at": entry.get("measured_at"), "mode": entry.get("mode", ""), "build": entry.get("build", ""),
            "error": entry.get("error", ""), "kinds": kinds,
            "loaded": (any(value >= threshold for value in found.values()) if found else None),
            "stale": bool(current) and entry.get("drafter") != current}


class DrafterGainStore:
    """The measures, one per model + machine, written at once after a measure (a small file, off the event loop)."""

    def __init__(self, file: Path | None = None):
        self._file = Path(file) if file else None
        self._lock = threading.Lock()
        self._entries: dict[str, dict] = self._load()

    @staticmethod
    def key(model: str, machine: str) -> str:
        return f"{model}|{machine}"

    def _load(self) -> dict[str, dict]:
        if not self._file:
            return {}
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("Drafter measures unreadable (%s): measured again", exc)
            return {}
        entries = data.get("entries") if isinstance(data, dict) else None
        return {str(k): v for k, v in (entries or {}).items() if isinstance(v, dict)}

    def get(self, model: str, machine: str) -> dict | None:
        with self._lock:
            found = self._entries.get(self.key(model, machine))
            return json.loads(json.dumps(found)) if found is not None else None

    def entries(self) -> list[dict]:
        with self._lock:
            return json.loads(json.dumps(list(self._entries.values())))

    def put(self, entry: dict) -> None:
        with self._lock:
            self._entries[self.key(entry["model"], entry["machine"])] = dict(entry)
            text = json.dumps({"version": VERSION, "entries": self._entries}, indent=1, sort_keys=True)
        if not self._file:
            return
        try:
            from engine.core.atomic_write import atomic_write

            self._file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self._file, text)
        except OSError as exc:
            logger.warning("Drafter measures not saved: %s", exc)


def store_at(data_dir: Path | str | None) -> DrafterGainStore:
    """The store of an engine data folder (one per file; in memory without a folder)."""
    file = Path(data_dir) / FILE_NAME if data_dir else None
    name = str(file) if file else ""
    with _LOCK:
        found = _STORES.get(name)
        if found is None:
            found = _STORES[name] = DrafterGainStore(file)
        return found


def forget() -> None:
    """Tests: a new store reads the file again."""
    with _LOCK:
        _STORES.clear()
