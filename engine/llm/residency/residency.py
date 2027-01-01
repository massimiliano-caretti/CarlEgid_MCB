"""
Model residency policy: "can model X run now without evicting the model that is loaded?"

Ollama keeps the loaded models in memory (VRAM, or split between VRAM and RAM). When a
request needs a model that does not fit next to the loaded ones, Ollama EVICTS them: the
main model must then be reloaded (seconds to minutes) and its cached prompt prefix is lost.
Auxiliary work (titles, memory extraction, conversation summary, router classification,
follow-up suggestions, background jobs) must never cause that on a machine where the
models do not fit together, and must stay exactly as it is where they do.

The policy is adaptive and installation-agnostic. It looks at:
  - Ollama /api/ps: loaded models, their size, the part in VRAM, their context;
  - the size of the candidate model (registry, or what /api/ps reported when it was loaded);
  - the free VRAM (nvidia-smi when present) or, without GPU information, whether the loaded
    models are already split between GPU and CPU (= the VRAM is full);
  - the available RAM for CPU-only installations.

Decision for an auxiliary task with a preferred (auxiliary) model:
  1. the auxiliary model is already loaded, or fits next to the loaded models -> use it
     (on a big GPU this is always the case: same behaviour as without the policy);
  2. otherwise, if the task allows it, use the RESIDENT model (already loaded, no reload),
     with its current context so Ollama does not reload it;
  3. otherwise defer the task until CarlEgid is idle (no turn active for N seconds).

Chat cache (D86). Ollama keeps ONE prompt-cache slot per loaded model (OLLAMA_NUM_PARALLEL=1, its default): any
request with another prompt on the model of an active chat (title, memory extraction, corrections, lessons, router
classification, suggestions) overwrites the chat's cached prefix and the next turn re-reads everything. While a chat
"holds" a model (a turn is running on it, or the last one ended less than the quiet time ago) a side call on that
model, in this order:
  (a) runs at once as a CONTINUATION of the chat's own prompt (same system, tools and history plus its request) when
      the job supports it and the model's cache can be cut back to that prefix (full attention: kv_cache.py);
  (b) uses the second slot when the Ollama server runs with OLLAMA_NUM_PARALLEL >= 2 (the memory planner already
      sizes the KV cache of every slot; the setting is the Ollama service's, never changed by CarlEgid);
  (c) otherwise waits until the chat is quiet: no turn running and `chat_quiet_seconds` without a new message
      (0 = adaptive: the user's usual reply gap measured here, at least idle_seconds, at most CHAT_QUIET_MAX_S).
The conversation summary is exempt: it runs only when the next turn moves the window cut, i.e. when the next turn
re-reads its prompt anyway (the summary is in the system prompt).

In-turn side calls (the agentless pipeline before the first step, the fresh-context reviewer after the edits) are part
of the turn: they cannot wait for the chat to be quiet. With one slot they overwrite the chat's cached prompt, so:
  - the requests made BEFORE the turn's first step may continue the prompt the previous turn left in the cache
    (`turn_entry_prefix`: same conversation only, full-attention models; agent.agentless_extend_chat): the first step
    then finds its history still cached;
  - after a turn in which such a call overwrote the slot (the client's warm tracker says the last request to the model
    was neither a main step nor a continuation of the chat's prompt), the chat's prompt is read again once in the
    background when the turn has ended (residency.rewarm_chat_cache: auto | off), so the next message starts warm.
    Only while no turn is running, the model is still loaded, its cache can be cut back to a prefix and no second slot
    serves the side calls; a new turn on the model cancels a re-read that is still waiting.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from engine.llm.residency.aux_jobs import (DEFER, SKIP, USE_RESIDENT, AuxChoice, AuxJobs,  # noqa: F401
                                           PrefixNotUsable, side_chat)
from engine.llm.residency.backend_resident import served_entries
from engine.llm.residency.side_calls import SideCalls
from engine.llm.residency.memory_planner import GpuMemory, ollama_num_parallel, query_gpu_memory, query_ram_memory
# Ollama's limit as the Ollama server uses it, not CarlEgid's environment (review 2026-10-29)
from engine.llm.residency.ollama_limits import DEFAULT_MAX_LOADED_MODELS, max_loaded_models as _max_loaded_models  # noqa: F401

logger = logging.getLogger(__name__)

MB = 1024 * 1024
PS_CACHE_SECONDS = 2.0
# Extra memory a model needs on top of its weights (KV cache of a small context, compute buffers)
LOAD_OVERHEAD_RATIO = 1.15
LOAD_OVERHEAD_MB = 400
# Ollama's "minimum" of free VRAM (its log, sched.go): a model that fits to the byte is still refused. 131 evictions for
# bge-m3 (predicted 1.1 GiB) came with 0.6-1.4 GiB free (journal since 2026-10-10)
OLLAMA_HEADROOM_MB = 457
# What llama.cpp's --fit leaves free besides (its default target): with less, Ollama still puts the model on the GPU, and
# --fit takes its layers off one trial at a time
LLAMA_FIT_FREE_MB = 1024
WHOLE_MARGIN_MB = OLLAMA_HEADROOM_MB + LLAMA_FIT_FREE_MB
# A loaded model with less than this share in VRAM is "split": the VRAM is already full
SPLIT_THRESHOLD = 0.97
EMBEDDING_HINTS = ("embed", "bge", "minilm", "e5-")
# Chat cache (D86): adaptive quiet time = this percentile of the user's recent reply gaps, times a margin, clamped
CHAT_QUIET_DEFAULT_S = 120.0          # before enough gaps were measured
CHAT_QUIET_MAX_S = 600.0
REPLY_GAP_PERCENTILE = 0.75
REPLY_GAP_MARGIN = 1.2
REPLY_GAP_MIN_SAMPLES = 5
REPLY_GAP_MAX_S = 3600.0              # longer pauses are new sessions, not reply gaps
REPLY_GAP_SAMPLES = 50
# Re-read of the chat's prompt after an in-turn side call overwrote the slot: polling while the turn ends, longest wait
REWARM_POLL_S = 0.25
REWARM_MAX_WAIT_S = 600.0

@dataclass
class LoadedModel:
    name: str
    size: int = 0                 # bytes in memory (VRAM + RAM)
    size_vram: int = 0            # bytes in VRAM
    context_length: int | None = None
    expires_at: str = ""

    @property
    def is_split(self) -> bool:
        return bool(self.size) and self.size_vram < self.size * SPLIT_THRESHOLD

    @property
    def is_embedding(self) -> bool:
        return any(hint in self.name.lower() for hint in EMBEDDING_HINTS)


def _current_conversation() -> str | None:
    """The conversation of the running turn (bound by the turn's broadcast, engine/llm/residency/warm_state.py)."""
    from engine.llm.residency.warm_state import current_conversation
    return current_conversation()


class ResidencyPolicy(AuxJobs):
    def __init__(self, client, models=None, gpu_probe: Callable[[], Awaitable[GpuMemory]] = query_gpu_memory,
                 ram_probe: Callable[[], dict] = query_ram_memory, enabled: bool = True, idle_seconds: float = 45,
                 defer_side_calls: bool = False, chat_quiet_seconds: float = 0, extend_chat_prefix: str = "off",
                 second_slot: str = "auto", slots_probe: Callable[[], int] = ollama_num_parallel,
                 rewarm_chat_cache: str = "off", side_calls_yield: bool = True):
        self._client = client
        self._models = models                     # ModelRegistry (sizes of the models not loaded)
        self.backend = None                       # CarlEgid's llama-server: its model counts as loaded (container.py)
        self.remote = None                        # remote models (openai_compatible): no memory, no cache here
        self.max_loaded_setting = None            # ollama.max_loaded_models (container.py; None = detected)
        self._gpu_probe = gpu_probe
        self._ram_probe = ram_probe
        self.enabled = enabled
        self.idle_seconds = idle_seconds
        self._fresh = False                       # next read of /api/ps must bypass the client's cache
        self._gpu_cache: tuple[float, GpuMemory] | None = None
        self._observed_size: dict[str, int] = {}  # model -> bytes it took when Ollama had it loaded
        self._active_turns = 0
        self._last_activity = float("-inf")       # monotonic time of the end of the last turn
        # Chat cache (D86)
        self.defer_side_calls = defer_side_calls
        self.chat_quiet_seconds = chat_quiet_seconds
        self.extend_chat_prefix = extend_chat_prefix
        self.second_slot = second_slot
        self._slots_probe = slots_probe
        self._chat_turns: dict[str, int] = {}     # model -> chat turns running on it
        self._chat_last: dict[str, float] = {}    # model -> monotonic end of its last chat turn
        self._reply_gaps: list[float] = []        # seconds between the end of a turn and the next one
        self._prefixes: dict[str, Callable[[], Awaitable[dict | None]]] = {}   # model -> chat prefix provider
        self._cut_back: dict[str, bool] = {}      # model -> its cache can be cut back to a prefix
        # In-turn side calls (module docstring)
        self.rewarm_chat_cache = rewarm_chat_cache
        self._prefix_owner: dict[str, str | None] = {}   # model -> conversation whose prompt its provider builds
        # model -> (conversation, provider) of the prompt the previous turn left in the cache (until the next prefix)
        self._entry_prefix: dict[str, tuple[str | None, Callable[[], Awaitable[dict | None]]]] = {}
        self._turn_began: dict[str, float] = {}   # model -> wall time its last chat turn started
        self._kept_warm_at: dict[str, float] = {} # model -> wall time a request last left the chat's prompt cached
        self._rewarm_tasks: dict[str, asyncio.Task] = {}
        self._rewarm_sending: set[str] = set()     # models whose re-read is being sent (no longer cancelled)
        self.side_calls = SideCalls(side_calls_yield)   # jobs that stop for a chat turn (side_calls.py)

    # ------------------------------------------------------------------ #
    # Activity (turns in progress) and idle detection
    # ------------------------------------------------------------------ #

    def turn_started(self) -> None:
        if not self._active_turns and self._last_activity != float("-inf"):
            gap = time.monotonic() - self._last_activity
            if 0 <= gap <= REPLY_GAP_MAX_S:
                self._reply_gaps = (self._reply_gaps + [gap])[-REPLY_GAP_SAMPLES:]
        self._active_turns += 1

    def turn_finished(self, model_name: str | None = None) -> None:
        self._active_turns = max(0, self._active_turns - 1)
        self._last_activity = time.monotonic()
        if model_name and self._chat_turns.get(model_name):
            self._chat_turns[model_name] -= 1
            self._chat_last[model_name] = self._last_activity

    # ------------------------------------------------------------------ #
    # Chat cache (D86): side calls never overwrite the prompt cache of an active chat
    # ------------------------------------------------------------------ #

    def _is_remote(self, model_name: str | None) -> bool:
        remote = self.remote
        return bool(model_name and remote is not None and remote.is_remote(model_name))

    def chat_turn_on(self, model_name: str) -> None:
        """A chat turn runs on this model (its cache slot now holds the chat's prompt): call turn_finished(model)."""
        if self._is_remote(model_name):
            return                                      # a remote model: no local cache slot, no side call to stop
        self._chat_turns[model_name] = self._chat_turns.get(model_name, 0) + 1
        self._turn_began[model_name] = time.time()
        if not self.second_slot_available():
            self.side_calls.give_way(model_name)        # Ollama would queue the turn behind them
        waiting = self._rewarm_tasks.pop(model_name, None)
        if waiting is not None and not waiting.done() and model_name not in self._rewarm_sending:
            waiting.cancel()                            # the new turn reads the prompt itself
        previous = self._prefixes.pop(model_name, None)  # the previous turn's prefix is no longer the chat's latest...
        if previous is not None:                        # ...but the cache holds it until the turn's first step
            self._entry_prefix[model_name] = (self._prefix_owner.pop(model_name, None), previous)
        else:
            self._entry_prefix.pop(model_name, None)

    def latest_chat_model(self) -> str | None:
        """The model a chat turn runs on now, else the one the latest chat turn ran on (helper_gpu.chat_models)."""
        running = [name for name, count in self._chat_turns.items() if count]
        return running[-1] if running else max(self._chat_last, key=self._chat_last.get, default=None)

    def chat_turn_running(self, model_name: str | None) -> bool:
        """A chat turn runs on this model now (a background sub-agent waits for it between its steps)."""
        return bool(model_name and self._chat_turns.get(model_name))

    def register_chat_prefix(self, model_name: str, provider: Callable[[], Awaitable[dict | None]]) -> None:
        """The chat's last prompt on this model (the next turn extends it): side calls may continue it, see (a)."""
        self._prefixes[model_name] = provider
        self._prefix_owner[model_name] = _current_conversation()
        self._entry_prefix.pop(model_name, None)
        if self.rewarm_chat_cache == "auto":
            self._schedule_rewarm(model_name, provider)

    def quiet_seconds(self) -> float:
        """How long a chat must be quiet before deferred side calls run on its model (adaptive when 0)."""
        if self.chat_quiet_seconds and self.chat_quiet_seconds > 0:
            return float(self.chat_quiet_seconds)
        gaps = sorted(self._reply_gaps)
        if len(gaps) < REPLY_GAP_MIN_SAMPLES:
            typical = CHAT_QUIET_DEFAULT_S
        else:
            typical = gaps[int(REPLY_GAP_PERCENTILE * (len(gaps) - 1))] * REPLY_GAP_MARGIN
        return max(float(self.idle_seconds), min(CHAT_QUIET_MAX_S, typical))

    def second_slot_available(self) -> bool:
        """The Ollama server serves two or more requests per model (OLLAMA_NUM_PARALLEL): side calls take another slot."""
        if self.second_slot != "auto":
            return False
        try:
            return int(self._slots_probe()) >= 2
        except Exception:
            return False

    def holds_chat_cache(self, model_name: str | None) -> bool:
        """True while a side call on model_name would overwrite the cached prompt of an active chat."""
        if not (self.enabled and self.defer_side_calls and model_name) or self._is_remote(model_name):
            return False
        if not self._chat_turns.get(model_name) and model_name not in self._chat_last:
            return False
        if self.second_slot_available():
            return False
        if self._chat_turns.get(model_name):
            return True
        return time.monotonic() - self._chat_last[model_name] < self.quiet_seconds()

    async def cache_at_stake(self, model_name: str | None) -> bool:
        """holds_chat_cache, and the model is still loaded (an unloaded model has no cached prompt left to keep)."""
        return self.holds_chat_cache(model_name) and await self.is_resident(model_name)

    async def wait_for_chat_quiet(self, model_name: str, poll_s: float | None = None,
                                  timeout_s: float | None = None) -> bool:
        """Waits until no chat holds model_name's cache (and CarlEgid is idle). False on timeout."""
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        while self.holds_chat_cache(model_name) or not self.is_idle():
            if deadline is not None and time.monotonic() >= deadline:
                return False
            await asyncio.sleep(poll_s if poll_s is not None
                                else max(0.02, min(1.0, self.quiet_seconds() / 10, self.idle_seconds / 10 or 1.0)))
        return True

    async def _cache_can_be_cut_back(self, model_name: str) -> bool:
        if model_name not in self._cut_back:
            from engine.llm.context.kv_cache import cache_can_be_cut_back

            show = getattr(self._client, "show_model", None)
            try:
                shown = await show(model_name) if show is not None else {}
            except Exception as exc:
                logger.debug("Architecture of %s not available: %s", model_name, exc)
                return False                            # not cached: asked again next time
            self._cut_back[model_name] = cache_can_be_cut_back((shown or {}).get("model_info"))
        return self._cut_back[model_name]

    async def chat_prefix(self, model_name: str, conversation_id: str | None = None) -> dict | None:
        """(a): the chat's latest prompt, for a side call of THAT chat only (default the turn's; never another's)."""
        provider, asking = self._prefixes.get(model_name), conversation_id or _current_conversation()
        if provider is None or self.extend_chat_prefix != "auto" or not asking or asking != self._prefix_owner.get(model_name):
            return None
        if not await self._cache_can_be_cut_back(model_name):
            return None
        try:
            return await provider()
        except Exception as exc:
            logger.debug("Chat prefix of %s not available: %s", model_name, exc)
            return None

    # ------------------------------------------------------------------ #
    # In-turn side calls: the prompt the turn started from, re-read after the turn
    # ------------------------------------------------------------------ #

    def _slot_owner(self, model_name: str):
        """The client's record of the last request sent to the model (engine/llm/residency/warm_state.py), None when unknown."""
        tracker = getattr(self._client, "warm", None)
        owner = getattr(tracker, "owner", None)
        return owner(model_name) if callable(owner) else None

    async def turn_entry_prefix(self, model_name: str) -> dict | None:
        """
        For a side call of the running turn made BEFORE its first step: the prompt the previous turn of the SAME chat
        left in the model's cache ({"messages", "tools", "options"}, as for chat_prefix), when continuing it keeps that
        cache for the first step. None (a standalone prompt) whenever it would not: switch off, second slot, another
        chat or request in the slot, an unloaded model, a cache that cannot be cut back.
        """
        entry = self._entry_prefix.get(model_name)
        if entry is None or self.extend_chat_prefix != "auto" or not self.holds_chat_cache(model_name):
            return None
        conversation, provider = entry
        owner = self._slot_owner(model_name)
        if not conversation or conversation != _current_conversation() or owner is None \
                or owner.conversation != conversation:
            return None                                 # never another chat's history; nothing of this chat cached
        if not await self.is_resident(model_name) or not await self._cache_can_be_cut_back(model_name):
            return None
        try:
            return await provider()
        except Exception as exc:
            logger.debug("Prompt of the previous turn of %s not available: %s", model_name, exc)
            return None

    def _schedule_rewarm(self, model_name: str, provider: Callable[[], Awaitable[dict | None]]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return                                      # no event loop (a synchronous caller): nothing to schedule
        waiting = self._rewarm_tasks.pop(model_name, None)
        if waiting is not None and not waiting.done() and model_name not in self._rewarm_sending:
            waiting.cancel()
        self._rewarm_tasks[model_name] = loop.create_task(self._rewarm_after_turn(model_name, provider))

    async def _rewarm_after_turn(self, model_name: str, provider: Callable[[], Awaitable[dict | None]]) -> None:
        deadline = time.monotonic() + REWARM_MAX_WAIT_S
        while self._chat_turns.get(model_name):         # the turn's own post-answer work comes first
            if time.monotonic() >= deadline:
                return
            await asyncio.sleep(REWARM_POLL_S)
        try:
            await self.rewarm(model_name, provider)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                        # a speed-up only: never an error of the chat
            logger.info("Chat prompt not read again on %s: %s", model_name, exc)

    def rewarm_wanted(self, model_name: str, provider: Callable[[], Awaitable[dict | None]] | None = None) -> bool:
        """The chat's prompt was overwritten in its slot by a side call of the turn that just ended (module docstring)."""
        if not (self.enabled and self.defer_side_calls and self.rewarm_chat_cache == "auto"):
            return False
        if provider is not None and self._prefixes.get(model_name) is not provider:
            return False                                # a newer turn registered its own prompt
        if self._chat_turns.get(model_name) or self._active_turns or self.second_slot_available():
            return False
        owner = self._slot_owner(model_name)
        if owner is None or owner.main:
            return False                                # unknown, or a main step (this chat's or another's) holds it
        began = self._turn_began.get(model_name, float("-inf"))
        return owner.at >= began and owner.at > self._kept_warm_at.get(model_name, float("-inf"))

    async def rewarm(self, model_name: str, provider: Callable[[], Awaitable[dict | None]]) -> bool:
        """Reads the chat's prompt again (one generated token) when rewarm_wanted. True when the request was sent."""
        if not self.rewarm_wanted(model_name, provider):
            return False
        if not await self.is_resident(model_name) or not await self._cache_can_be_cut_back(model_name):
            return False
        prefix = await provider()
        if not prefix or not prefix.get("messages") or not self.rewarm_wanted(model_name, provider):
            return False
        from engine.llm.residency import warm_state

        self._rewarm_sending.add(model_name)
        try:
            with warm_state.main_call():                # the chat's own prompt: the chat is warm again
                await self._client.chat(model_name, prefix["messages"], tools=prefix.get("tools"), think=False,
                                        options={**(prefix.get("options") or {}), "num_predict": 1})
        finally:
            self._rewarm_sending.discard(model_name)
        self._kept_warm_at[model_name] = time.time()
        logger.info("Chat cache: the chat's prompt read again on %s after a side call of the turn overwrote it",
                    model_name)
        return True

    @property
    def turn_active(self) -> bool:
        return self._active_turns > 0

    def is_idle(self) -> bool:
        from engine.llm.residency import quiet

        if quiet.active():                       # a benchmark runs: no background work of CarlEgid's own (B1)
            return False
        return not self._active_turns and time.monotonic() - self._last_activity >= self.idle_seconds

    async def wait_until_idle(self, poll_s: float = 1.0, timeout_s: float | None = None) -> bool:
        """Waits until no turn has been active for idle_seconds. False on timeout."""
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        while not self.is_idle():
            if deadline is not None and time.monotonic() >= deadline:
                return False
            if self._active_turns:
                await asyncio.sleep(poll_s)
                continue
            remaining = self.idle_seconds - (time.monotonic() - self._last_activity)
            await asyncio.sleep(max(0.05, min(poll_s, remaining)))
        return True

    # ------------------------------------------------------------------ #
    # Observation of Ollama and of the memory
    # ------------------------------------------------------------------ #

    def invalidate(self) -> None:
        """The next read asks Ollama again (after a load, or after waiting for idle)."""
        self._fresh = True

    async def loaded(self) -> list[LoadedModel]:
        """Models loaded by Ollama (/api/ps, cached ~2 s by the client) plus the one CarlEgid's llama-server serves."""
        max_age = 0 if self._fresh else PS_CACHE_SECONDS
        self._fresh = False
        try:
            reader = getattr(self._client, "loaded_models", None)
            running = await (reader(max_age=max_age) if reader is not None else self._client.list_running())
        except Exception as exc:
            logger.debug("Ollama /api/ps not available: %s", exc)
            running = []
        models = []
        for entry in [*(running or []), *served_entries(self.backend)]:
            name = entry.get("name") or entry.get("model") or ""
            model = LoadedModel(name=name, size=int(entry.get("size") or 0), size_vram=int(entry.get("size_vram") or 0),
                                context_length=entry.get("context_length"), expires_at=str(entry.get("expires_at") or ""))
            if model.size:
                self._observed_size[name] = model.size
            models.append(model)
        return models

    async def _gpu(self) -> GpuMemory:
        now = time.monotonic()
        if self._gpu_cache and now - self._gpu_cache[0] < PS_CACHE_SECONDS:
            return self._gpu_cache[1]
        try:
            memory = await self._gpu_probe()
        except Exception:
            memory = GpuMemory()
        self._gpu_cache = (now, memory)
        return memory

    async def _required_bytes(self, model_name: str) -> int | None:
        """Memory the model will take once loaded (observed before, or estimated from the file size)."""
        if model_name in self._observed_size:
            return self._observed_size[model_name]
        info = None
        if self._models is not None:
            try:
                info = await self._models.get(model_name)
            except Exception:
                info = None
        if info is None or not getattr(info, "size_bytes", None):
            return None
        return int(info.size_bytes * LOAD_OVERHEAD_RATIO + LOAD_OVERHEAD_MB * MB)

    # ------------------------------------------------------------------ #
    # Decisions
    # ------------------------------------------------------------------ #

    async def is_resident(self, model_name: str) -> bool:
        return any(m.name == model_name for m in await self.loaded())

    async def resident_model(self, exclude_embeddings: bool = True) -> LoadedModel | None:
        """The main resident model: the largest loaded chat model."""
        candidates = [m for m in await self.loaded() if not (exclude_embeddings and m.is_embedding)]
        return max(candidates, key=lambda m: m.size, default=None)

    async def fits_whole_alongside(self, model_name: str) -> bool:
        """fits_alongside, with every layer on the GPU. bge-m3 loaded with 1.7-2.1 GiB free ended on the CPU 15 times of
        16, after 10-25 s of --fit; asked of the CPU it is there in 2-3 s (Ollama's journal, 2026-12-28..31)."""
        return await self.fits_alongside(model_name, WHOLE_MARGIN_MB)

    async def fits_alongside(self, model_name: str, margin_mb: int = OLLAMA_HEADROOM_MB) -> bool:
        """True when loading model_name now would not evict any loaded model (one on memory.embedding_server never does)."""
        if not self.enabled or model_name in (getattr(self._client, "embedding_servers", None) or {}) \
                or self._is_remote(model_name):
            return True                               # a remote model takes no memory here
        loaded = await self.loaded()
        if not loaded or any(m.name == model_name for m in loaded):
            return True                               # nothing to evict, or already resident
        if len(loaded) - len(served_entries(self.backend)) >= _max_loaded_models(self.max_loaded_setting):   # Ollama's limit: not our llama-server (review 2026-10-29)
            return False
        needed = await self._required_bytes(model_name)
        gpu = await self._gpu()
        uses_gpu = any(m.size_vram for m in loaded)
        if gpu.available and uses_gpu:
            if any(m.is_split for m in loaded):
                return False                          # the VRAM is already full: Ollama would evict
            if needed is None:
                return True                           # unknown size: as before the policy
            return needed + margin_mb * MB <= gpu.free_mb * MB
        if uses_gpu:
            # GPU without nvidia-smi (AMD, Apple, ...): a split model means the GPU memory is full
            return not any(m.is_split for m in loaded)
        # CPU-only installation: everything lives in RAM
        ram = self._ram_probe() or {}
        if needed is None or not ram.get("available_mb"):
            return True
        return needed <= ram["available_mb"] * MB * 0.9

    async def can_coexist(self, model_names, margin_mb: int = 0) -> bool | None:
        """
        True when ALL these models can stay loaded at the same time (two turns on two models, architect + editor):
        the ones not loaded yet must fit in the free memory plus what the loaded models outside the set take (those
        may be evicted without harm). False when they cannot (Ollama would swap them back and forth), None when it
        cannot be told (size unknown, GPU without memory information): the callers keep their previous behaviour.
        `margin_mb`: VRAM that must stay free besides (WHOLE_MARGIN_MB: every layer of theirs on the GPU).
        """
        names = list(dict.fromkeys(name for name in model_names if name and not self._is_remote(name)))
        if not self.enabled or len(names) <= 1:
            return True
        if len(names) > _max_loaded_models(self.max_loaded_setting):
            return False
        loaded = await self.loaded()
        by_name = {m.name: m for m in loaded}
        missing = [name for name in names if name not in by_name]
        if not missing:
            return True                                    # already loaded together
        if any(by_name[name].is_split and by_name[name].size_vram for name in names if name in by_name):
            return False                                   # a model of the set already overflows the GPU
        needed = 0
        for name in missing:
            size = await self._required_bytes(name)
            if size is None:
                return None
            needed += size
        evictable = sum(m.size for m in loaded if m.name not in names)
        uses_gpu = any(m.size_vram for m in loaded)
        gpu = await self._gpu()
        if gpu.available and (uses_gpu or not loaded):          # evicting a split model frees only its VRAM part
            return needed + margin_mb * MB <= gpu.free_mb * MB + sum(m.size_vram for m in loaded if m.name not in names)
        if uses_gpu:
            return None                                    # GPU without memory information
        ram = self._ram_probe() or {}
        if not ram.get("available_mb"):
            return None
        return needed <= ram["available_mb"] * MB * 0.9 + evictable

    async def resident_options(self, model_name: str) -> dict:
        """Options that reuse the context the model is loaded with (a different num_ctx would reload it)."""
        if model_name in (getattr(self._client, "_loaded_context", None) or {}):
            return {}                                 # the client already resends the context it loaded the model with
        for model in await self.loaded():
            if model.name == model_name and model.context_length:
                return {"num_ctx": int(model.context_length)}
        return {}

    async def choose(self, aux_model: str, fallback: str = USE_RESIDENT, main_model: str | None = None) -> AuxChoice:
        """
        Model for an auxiliary task. fallback says what to do when aux_model would evict:
        USE_RESIDENT (run on the resident model), DEFER or SKIP (AuxChoice.model is None).
        main_model: the resident model to prefer (e.g. the model of the turn).
        """
        if await self.fits_alongside(aux_model):
            return AuxChoice(aux_model, await self.resident_options(aux_model) if self.enabled else {}, "fits")
        if fallback == USE_RESIDENT:
            resident = None
            if main_model and await self.is_resident(main_model):
                resident = main_model
            else:
                best = await self.resident_model()
                resident = best.name if best else None
            if resident:
                logger.info("Residency: %s would evict the loaded model, using the resident %s", aux_model, resident)
                return AuxChoice(resident, await self.resident_options(resident), "resident")
        logger.info("Residency: %s would evict the loaded model, %s", aux_model,
                    "skipped" if fallback == SKIP else "deferred")
        return AuxChoice(None, {}, fallback)

    async def can_run_background(self, model_name: str) -> bool:
        """Background jobs (indexing, refreshes, learning): only when idle and without evicting anything."""
        if not self.enabled:
            return True
        if not self.is_idle() or self.holds_chat_cache(model_name):
            return False
        self.invalidate()
        return await self.fits_alongside(model_name)
