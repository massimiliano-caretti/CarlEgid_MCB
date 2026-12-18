"""
A model's prompt cache kept across a model swap or an idle stop of the llama-server (RT-7, engines.slot_across_swaps,
OFF by default; off = this module is never imported).

slot_state.py saves the slot only when the SAME model restarts larger, and removes the file at once. Here the slot of
a server that stops because another model needs the GPU (a swap, yield_to_chat, yield to Ollama) or because it was idle
is saved too, kept as data/llamacpp_slots/kept-<model>.bin with its record kept-<model>.json, and restored when a
server of that model starts again, so A -> B -> A does not read A's prompt again. Every safety check refuses rather
than guesses: the restore happens only when the record's identity equals the new server's, field by field:

  weights     every model file the start reads (-m, --mmproj, --model-draft, --lora...): real path, size and the quick
              fingerprint of engine/llm/engines/identity.py (sha256 of the size and of the first and last MiB)
  template    the chat template file's own sha256 (--chat-template-file); an inline template is part of the options
  build       the llama-server binary: real path, size and modification time (a slot file is the build's own format)
  options     every option of the start except those that only place the work (port, threads, batches, GPU layers,
              expert placement, split, fit, mmap) or size the context: cache types, flash attention, YaRN, slots, the
              unified pool, adapters, speculation, the alias...
  context     the new server's context holds the saved tokens

The save is decided on measured numbers only, else nothing is saved (the stop as before): the tokens in the slot (the
last request's prompt + answer in the live metrics), the model's measured prompt speed on this server (the re-read the
restore would spare), and this run's measured save / restore speeds and bytes per token (from every slot action,
slot_state.py's restarts included): saved only when the re-read is at least MIN_GAIN_S longer than save + restore and
the disk keeps DISK_MARGIN free beside the file. A slot that served a temporary chat is never written. A kept file
lives at most MAX_AGE_S, one per model and at most MAX_FILES in all; the next start of the backend (orphans step)
removes any older or, with the switch off, every kept file. A failed save, a refused restore or any mismatch: the file
is removed and the model reads its prompt again, as before.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from engine.llm.backends.llamacpp.common import logger
from engine.llm.backends.llamacpp.slot_state import SLOT_DIR

PREFIX = "kept-"
MAX_AGE_S = 3600.0               # a kept slot older than this is removed (it holds a chat's prompt)
MAX_FILES = 4                    # kept slots in all (the oldest removed first)
MIN_GAIN_S = 2.0                 # the re-read spared must beat save + restore by at least this much
DISK_MARGIN = 1 << 30            # free disk left beside a kept file
LLAMA_SERVER = "llama-server"    # the live metrics' engine name of CarlEgid's llama-server
# Options that only place the work or size the context: they never change what the slot's cache holds
PLACEMENT = frozenset({
    "--host", "--port", "-c", "--ctx-size", "-t", "--threads", "-tb", "--threads-batch", "-b", "--batch-size",
    "-ub", "--ubatch-size", "-ngl", "--gpu-layers", "--n-gpu-layers", "--n-cpu-moe", "-ncmoe", "--cpu-moe", "-cmoe",
    "-ot", "--override-tensor", "-ts", "--tensor-split", "-sm", "--split-mode", "-mg", "--main-gpu", "-dev",
    "--device", "--fit", "--fit-target", "--fit-ctx", "--no-op-offload", "--mmap", "--no-mmap", "--mlock",
    "--direct-io", "--slot-save-path", "--log-file", "--no-webui", "--metrics", "--slots"})
FILE_OPTIONS = ("-m", "--model", "--mmproj", "-md", "--model-draft", "--lora", "--lora-scaled", "--control-vector")
TEMPLATE_OPTION = "--chat-template-file"


# --------------------------------------------------------------------------- #
# The identity of a start (pure but for the file reads)
# --------------------------------------------------------------------------- #

def options(args: list[str]) -> list[tuple[str, tuple[str, ...]]]:
    """(option, its values) of a command line after the program, in order (a value never starts like an option)."""
    found: list[tuple[str, list[str]]] = []
    for token in args[1:]:
        if token.startswith("-") and not re.match(r"^-\d", token):
            found.append((token, []))
        elif found:
            found[-1][1].append(token)
    return [(name, tuple(values)) for name, values in found]


def _file_id(path: str) -> dict[str, Any] | None:
    from engine.llm.engines.identity import fingerprint, weights_of_file

    weights = weights_of_file(path)
    return None if weights is None else {"path": weights.path, "size": weights.size, "print": fingerprint(weights)}


def _binary_id(path: str) -> dict[str, Any] | None:
    try:
        real = os.path.realpath(path)
        stat = os.stat(real)
    except OSError:
        return None
    return {"path": real, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _template_digest(path: str) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def identity(args: list[str]) -> dict[str, Any] | None:
    """The identity a kept slot must match (module docstring); None when any part of it cannot be read."""
    if not args:
        return None
    parsed = options(args)
    files, templates = [], []
    for name, values in parsed:
        if name in FILE_OPTIONS:
            for value in values:
                if os.path.isfile(value):              # a scale or another argument of the option is not a file
                    found = _file_id(value)
                    if found is None:
                        return None
                    files.append(found)
        elif name == TEMPLATE_OPTION:
            digest = _template_digest(values[0]) if values else None
            if digest is None:
                return None
            templates.append(digest)
    build = _binary_id(args[0])
    if build is None or not files:
        return None
    kept = sorted([name, *values] for name, values in parsed if name not in PLACEMENT)
    return {"build": build, "weights": files, "templates": templates, "options": kept}


# --------------------------------------------------------------------------- #
# The measured numbers
# --------------------------------------------------------------------------- #

def slot_tokens(server: Any) -> tuple[str, int] | None:
    """(model name of the record, prompt + answer tokens) of the server's last answered request (None: unknown)."""
    from engine.llm.speeds import inference_metrics

    started = float(getattr(server, "started_at", 0) or 0)
    for record in reversed(inference_metrics.metrics().records):
        if record.get("engine") != LLAMA_SERVER or ended(record) < started:
            continue
        if record.get("status") != "ok" or not record.get("prompt_tokens"):
            return None
        return str(record.get("model") or ""), int(record["prompt_tokens"]) + int(record.get("generated_tokens") or 0)
    return None


def ended(record: dict) -> float:
    """When a live metrics record's call ended (wall clock; its start may come before the server it started)."""
    return float(record.get("started") or 0) + float(record.get("e2e_ms") or 0) / 1000


def prompt_speed(model: str) -> float | None:
    """The model's measured prompt reading on llama-server in this run, tokens/s (None: not measured)."""
    from engine.llm.speeds import inference_metrics

    series = inference_metrics.metrics().series.get((LLAMA_SERVER, model))
    if series is None or not series.totals.get("fresh_ms") or not series.totals.get("fresh_tokens"):
        return None
    return series.totals["fresh_tokens"] / (series.totals["fresh_ms"] / 1000)


class SlotRates:
    """This run's measured slot saves and restores: tokens/s of each and bytes per token."""

    def __init__(self):
        self.seen: dict[str, list[float]] = {"save": [], "restore": []}   # [tokens, seconds] summed
        self.bytes_per_token: float | None = None

    def measured(self, action: str, tokens: Any, seconds: float, file_bytes: int = 0) -> None:
        try:
            tokens = int(tokens)
        except (TypeError, ValueError):
            return
        if tokens <= 0 or seconds <= 0 or action not in self.seen:
            return
        total = self.seen[action] or [0.0, 0.0]
        self.seen[action] = [total[0] + tokens, total[1] + seconds]
        if file_bytes > 0:
            self.bytes_per_token = file_bytes / tokens

    def seconds(self, action: str, tokens: int) -> float | None:
        total = self.seen.get(action)
        return tokens * total[1] / total[0] if total and total[0] else None


def worth_saving(tokens: int, speed: float | None, rates: SlotRates, free_bytes: int) -> tuple[bool, dict[str, Any]]:
    """Whether a slot of `tokens` is worth keeping, with the numbers (False whenever one of them is unknown)."""
    save, restore = rates.seconds("save", tokens), rates.seconds("restore", tokens)
    reread = tokens / speed if speed else None
    size = tokens * rates.bytes_per_token if rates.bytes_per_token else None
    numbers = {"tokens": tokens, "reread_s": reread, "save_s": save, "restore_s": restore, "bytes": size,
               "free_bytes": free_bytes}
    if None in (reread, save, restore, size):
        return False, numbers
    return reread - (save + restore) >= MIN_GAIN_S and free_bytes - size >= DISK_MARGIN, numbers


# --------------------------------------------------------------------------- #
# The keeper (one per backend, memory_reuse.attach)
# --------------------------------------------------------------------------- #

def _name(model: str) -> str:
    return PREFIX + re.sub(r"[^A-Za-z0-9_.-]+", "_", model)


class SlotKeeper:
    """Keeps and restores the slot of a model across its server's stops (module docstring)."""

    def __init__(self, backend: Any, clock=time.time):
        self._backend, self._clock = backend, clock
        self.rates = SlotRates()
        self.last: dict[str, Any] = {}               # the last decision with its numbers (logs, tests)

    @property
    def folder(self) -> Path:
        return Path(self._backend._data_dir) / SLOT_DIR

    def note_request(self, server: Any) -> None:
        """A request goes to the server: one of a temporary chat marks its slot as never written."""
        from engine.core.temporary_scope import keeps_nothing

        if server is not None and keeps_nothing():
            server.slot_private = True

    async def keep(self, server: Any) -> bool:
        """Before the server stops for a swap or idleness: its slot saved with its identity when worth it."""
        try:
            return await self._keep(server)
        except Exception as exc:                     # never the stop's failure
            logger.warning("Slot of %s not kept: %s", getattr(server, "model", "?"), exc)
            return False

    async def _keep(self, server: Any) -> bool:
        if server is None or not server.alive or getattr(server, "slot_private", False) \
                or getattr(server, "asleep", False):     # RT-8: asleep, its KV is already gone
            return False
        if not await self._backend._slots_supported():
            return False
        found = slot_tokens(server)
        if found is None:
            return False
        model, tokens = found
        free = shutil.disk_usage(self.folder).free if self.folder.is_dir() else 0
        worth, numbers = worth_saving(tokens, prompt_speed(model) or prompt_speed(server.model), self.rates, free)
        self.last = {"action": "keep", "model": server.model, "worth": worth, **numbers}
        if not worth:
            logger.debug("Slot of %s not kept: %s", server.model, numbers)
            return False
        ident = await asyncio.to_thread(identity, list(server.args))
        if ident is None:
            return False
        name = _name(server.model)
        await asyncio.to_thread(self._remove, name)
        started = time.monotonic()
        result = await self._backend._slot_action(server, "save", name + ".bin")
        if result is None:
            await asyncio.to_thread(self._remove, name)
            return False
        seconds = time.monotonic() - started
        saved = int(result.get("n_saved") or tokens)
        file = self.folder / (name + ".bin")
        self.rates.measured("save", saved, seconds, file.stat().st_size if file.exists() else 0)
        record = {"model": server.model, "identity": ident, "tokens": saved, "saved_at": self._clock()}
        await asyncio.to_thread((self.folder / (name + ".json")).write_text, json.dumps(record), "utf-8")
        await asyncio.to_thread(self.sweep)
        logger.info("llama-server slot of %s kept on disk before its stop (%d tokens, %.1f s; re-read spared about "
                    "%.0f s)", server.model, saved, seconds, numbers["reread_s"])
        return True

    async def restore(self, server: Any) -> bool:
        """A server just started: the slot kept for its model restored when every check passes (the file removed)."""
        if server is None:
            return False
        name = _name(server.model)
        if not (self.folder / (name + ".json")).exists():
            return False
        try:
            return await self._restore(server, name)
        except Exception as exc:
            logger.warning("Kept slot of %s not restored: %s", server.model, exc)
            return False
        finally:
            await asyncio.to_thread(self._remove, name)

    async def _restore(self, server: Any, name: str) -> bool:
        record = json.loads(await asyncio.to_thread((self.folder / (name + ".json")).read_text, "utf-8"))
        why = await asyncio.to_thread(self._refusal, record, server)
        self.last = {"action": "restore", "model": server.model, "refused": why}
        if why:
            logger.info("Kept slot of %s not restored: %s", server.model, why)
            return False
        started = time.monotonic()
        result = await self._backend._slot_action(server, "restore", name + ".bin")
        if result is None:
            return False
        seconds = time.monotonic() - started
        self.rates.measured("restore", result.get("n_restored") or record.get("tokens"), seconds)
        logger.info("llama-server slot of %s restored after the swap (%s tokens, %.1f s): its prompt is not read again",
                    server.model, result.get("n_restored", "?"), seconds)
        return True

    def _refusal(self, record: dict, server: Any) -> str:
        """Why the kept slot must not go into this server ("" = every check passed)."""
        if record.get("model") != server.model:
            return "another model"
        if self._clock() - float(record.get("saved_at") or 0) > MAX_AGE_S:
            return "kept too long"
        if int(record.get("tokens") or 0) > int(getattr(server, "context", 0) or 0):
            return "the new context is smaller than the saved prompt"
        now = identity(list(getattr(server, "args", None) or []))
        if now is None:
            return "the new server's identity cannot be read"
        for part in ("build", "weights", "templates", "options"):
            if now.get(part) != (record.get("identity") or {}).get(part):
                return f"its {part} differ"
        return ""

    def _remove(self, name: str) -> None:
        for suffix in (".bin", ".json"):
            try:
                (self.folder / (name + suffix)).unlink(missing_ok=True)
            except OSError as exc:
                logger.debug("Kept slot file %s%s not removed: %s", name, suffix, exc)

    def sweep(self) -> None:
        """At most MAX_FILES kept slots, none older than MAX_AGE_S (and no file without its record)."""
        sweep(self.folder, self._clock(), on=True)


def sweep(folder: Path, now: float, on: bool) -> int:
    """Removes the kept slots that must go: every one when the switch is off, else the expired, the orphaned and the
    oldest beyond MAX_FILES. The number removed. Only CarlEgid's kept-* files, never anything else of the folder."""
    if not folder.is_dir():
        return 0
    records = sorted(folder.glob(PREFIX + "*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    keep = set()
    if on:
        for index, path in enumerate(records):
            try:
                saved = float(json.loads(path.read_text(encoding="utf-8")).get("saved_at") or 0)
            except (OSError, ValueError):
                continue
            if index < MAX_FILES and now - saved <= MAX_AGE_S:
                keep.add(path.stem)
    removed = 0
    for path in [*folder.glob(PREFIX + "*.bin"), *records]:
        if path.stem not in keep:
            try:
                path.unlink(missing_ok=True)
                removed += 1
            except OSError:
                continue
    return removed
