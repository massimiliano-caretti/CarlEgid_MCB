"""
A second slot of the model already loaded (TODO.md 3a / AR-17; server.light_lane_beside: slot): may a LIGHT turn run
NOW on the busy resident model, in a parallel request slot, instead of waiting for it?

The owner, 2026-10-29: never a second model for light work. RAM and VRAM are always saturated: one model with two
slots shares the weights and costs only the second slot's KV cache, and the memory a second model would take is better
spent on a larger main model. This is how CarlEgid and her friend already share one model: the same model name and the
same options on the same server, which serves as many requests at once as it has slots (OLLAMA_NUM_PARALLEL for
Ollama, llamacpp.parallel for CarlEgid's llama-server; residency.second_slot uses the same slots for side calls).

THE KV COST, explicit. Both servers allocate the KV cache of EVERY slot when the model loads (Ollama: num_ctx tokens
per slot; llama-server: -c / --parallel per slot), and the memory planner already counts N caches when it sizes the
context (memory_planner.fit_estimate, server_lifecycle P3-13). So:
  - slots >= 2: the spare slot's KV is already reserved; the extra memory of the light turn is 0 bytes;
  - one slot: a second one would cost the KV of one more sequence at the loaded context (kv_cache.kv_layout from the
    model's own metadata: layers, KV heads, key/value widths, sliding window, cache type). It is computed, compared
    with the measured free memory (the GPU's when the model is in VRAM, else the RAM) and logged once, so the owner
    sees whether OLLAMA_NUM_PARALLEL=2 / llamacpp.parallel 2 would fit; the lane is still refused, because adding a
    slot to a loaded model means reloading it (an eviction of the running turn's cache): never done here.

ADMISSION (all needed; any "no" = the turn queues exactly as before, the reason logged once per model and reason):
  1. the server serves >= 2 requests at once for the model;
  2. fewer turns run on it than it has slots, and nobody waits in the queue (no overtaking);
  3. the model is loaded now (residency / the backend's served model): loading it would evict;
  4. its context per slot covers the light budget (server.light_lane_slot_ctx; 0 = the 90th percentile of the
     prompts the turn's own model needed, memory_planner.typical_need, else DEFAULT_LIGHT_CTX): a light prompt larger
     than the slot would make the planner grow num_ctx, a reload;
  5. with one slot only: the extra KV bytes (above) against the measured free memory, logged; refused (a reload).
The decision only READS the queue (no lock taken), so a main-lane acquire or release is never delayed by it; the
light turn then takes a queue ticket on the same model as any turn and starts at once.

CarlEgid's llama-server with llamacpp.kv_unified (engine/llm/backends/llamacpp/kv_pool.py): the slots share ONE KV pool
of the main context + the light reserve (pool_reserve), instead of a full cache each; the light slot's context is that
reserve, already allocated at the start (extra 0 bytes).

NEVER A RELOAD FOR A LIGHT TURN (2026-10-29). A light turn admitted here runs with its slot's context as a cap
(turn_cap, a context variable of the turn's task): the memory planner never grows num_ctx past it for that turn (a
larger num_ctx is a reload, which would evict the running turn). Before its first request the turn's real prompt is
measured (fit_light_tools): too big for the slot, its tools are trimmed to LIGHT_TOOLS; still too big, the turn leaves
the slot and waits in the queue for the model like any turn (logged once per model).

lane_estimate: the memory side of the lane for the doctor ("Light lane" row): mode, slots, the extra KV it costs (on
Ollama every slot holds a full num_ctx of KV: OLLAMA_NUM_PARALLEL=2 doubles the model's KV cache), whether it fits.
"""

from __future__ import annotations

import contextvars
import logging
import math
from dataclasses import dataclass
from typing import Any, Callable

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

MB = 1024 * 1024
DEFAULT_LIGHT_CTX = 8192             # tokens of a light turn when its own model has no measured need yet; also the
#                                      light reserve of a unified KV pool (the owner, 2026-10-29: 8192, ~0.75 GB f16 on 30B)
_told: set[tuple[str, str]] = set()  # (model, reason) refusals already logged
# A light turn's tools when its prompt does not fit the slot: answering a short question, nothing that writes or runs
LIGHT_TOOLS = frozenset({"web_search", "fetch_webpage", "recall", "recall_context", "search_documents", "math",
                         "look_up", "remember"})
_turn_cap: contextvars.ContextVar[int] = contextvars.ContextVar("light_slot_cap", default=0)


def turn_cap() -> int:
    """The context cap of the light turn running in this task (0 = not a light slot turn): read by the planner."""
    return _turn_cap.get()


def cap_turn(tokens: int) -> contextvars.Token:
    """The running turn is a light turn in a slot of `tokens` context: never planned larger (module docstring)."""
    return _turn_cap.set(max(0, int(tokens)))


def uncap_turn(token: contextvars.Token | None) -> None:
    if token is None:
        return
    try:
        _turn_cap.reset(token)
    except (ValueError, RuntimeError):            # another context (a task that copied it): only this one is cleared
        _turn_cap.set(0)


def pool_reserve(settings: Any) -> int:
    """Tokens of the light slot inside a unified llama-server KV pool (server.light_lane_slot_ctx, else the default)."""
    configured = int(getattr(getattr(settings, "server", None), "light_lane_slot_ctx", 0) or 0)
    return configured if configured > 0 else DEFAULT_LIGHT_CTX


def _llamacpp_served(services: ModelAccess, model_name: str) -> bool:
    llamacpp = getattr(services.settings, "llamacpp", None)
    return llamacpp is not None and model_name in (getattr(llamacpp, "models", None) or [])


def _served_pool(services: ModelAccess, model_name: str):
    """The KV pool of CarlEgid's running llama-server for the model (None: not running for it, or Ollama)."""
    reader = getattr(getattr(services, "llamacpp", None), "served_pool", None)
    try:
        return reader(model_name) if callable(reader) else None
    except Exception:
        return None


def server_slots(services: ModelAccess, model_name: str) -> int:
    """Requests the model server serves at once for this model (each with its own context)."""
    if _llamacpp_served(services, model_name):
        return max(1, int(getattr(services.settings.llamacpp, "parallel", 1) or 1))
    from engine.llm.residency.memory_planner import ollama_num_parallel
    return ollama_num_parallel()


def light_budget(services: ModelAccess, own_model: str) -> int:
    """The context a light turn needs (server.light_lane_slot_ctx; 0 = measured on the turn's own model)."""
    configured = int(getattr(getattr(services.settings, "server", None), "light_lane_slot_ctx", 0) or 0)
    if configured > 0:
        return configured
    typical = getattr(getattr(services, "memory_planner", None), "typical_need", None)
    try:
        measured = int(typical(own_model) or 0) if callable(typical) else 0
    except Exception:
        measured = 0
    return measured or DEFAULT_LIGHT_CTX


@dataclass
class SlotAdmission:
    ok: bool
    reason: str                      # "" when admitted
    model: str
    slots: int = 0
    running: int = 0
    slot_ctx: int = 0                # tokens of context per slot the model is loaded with
    light_ctx: int = 0
    slot_kv_bytes: int = 0           # KV cache of one slot at slot_ctx (what a slot costs)
    light_kv_bytes: int = 0          # KV cache of the light budget
    extra_bytes: int = 0             # memory the light turn adds now (0 = the slot is reserved already)
    free_bytes: int | None = None    # measured free memory, when it had to be asked

    def describe(self) -> str:
        return (f"{self.model}: slots {self.running}/{self.slots}, slot context {self.slot_ctx}, light budget "
                f"{self.light_ctx}, KV per slot {self.slot_kv_bytes / MB:.0f} MB, light {self.light_kv_bytes / MB:.0f}"
                f" MB, extra {self.extra_bytes / MB:.0f} MB"
                + ("" if self.free_bytes is None else f", free {self.free_bytes / MB:.0f} MB"))


def _refused(found: SlotAdmission, reason: str) -> SlotAdmission:
    found.ok, found.reason = False, reason
    if (found.model, reason) not in _told:
        _told.add((found.model, reason))
        logger.info("Light lane: no parallel slot of %s (%s; %s): the light turn queues", found.model, reason,
                    found.describe())
    return found


def _cache_type(services: ModelAccess, model_name: str) -> str:
    llamacpp = getattr(services.settings, "llamacpp", None)
    if llamacpp is not None and model_name in (getattr(llamacpp, "models", None) or []):
        return str(getattr(llamacpp, "cache_type", "q8_0") or "f16")
    from engine.llm.residency.memory_planner import policy
    return policy.ollama_kv_cache_type()


async def _layout(services: ModelAccess, model_name: str):
    from engine.llm.context.kv_cache import kv_layout

    planner = getattr(services, "memory_planner", None)
    details_of = getattr(planner, "_model_details", None)     # /api/show model_info, cached by the planner
    try:
        details = (await details_of(model_name)) if details_of is not None else {}
    except Exception as exc:
        logger.debug("Metadata of %s not available for the slot's KV: %s", model_name, exc)
        details = {}
    return kv_layout(details.get("model_info"), _cache_type(services, model_name), details.get("attention_widths"))


async def _loaded_entry(services: ModelAccess, model_name: str):
    residency = getattr(services, "residency", None)
    reader = getattr(residency, "loaded", None)
    if reader is None:
        return None
    try:
        return next((entry for entry in await reader() if entry.name == model_name), None)
    except Exception as exc:
        logger.debug("Loaded models not available for the light lane: %s", exc)
        return None


async def _free_bytes(services: ModelAccess, in_vram: bool) -> int | None:
    planner = getattr(services, "memory_planner", None)
    try:
        if in_vram and planner is not None:
            gpu = await planner.gpu()
            return int(gpu.free_mb) * MB if gpu.available else None
        ram = getattr(planner, "ram", None)
        if ram is None:
            from engine.llm.residency.memory_planner import query_ram_memory as ram
        return int((ram() or {}).get("available_mb") or 0) * MB
    except Exception as exc:
        logger.debug("Free memory not measured for the light lane: %s", exc)
        return None


def _decided_ctx(services: ModelAccess, model_name: str) -> int:
    decisions = getattr(getattr(services, "memory_planner", None), "context_decisions", None)
    try:
        return int(((decisions() if callable(decisions) else {}).get(model_name) or {}).get("num_ctx") or 0)
    except Exception:
        return 0


async def admit(services: ModelAccess, queue: Any, model_name: str, light_ctx: int) -> SlotAdmission:
    """Whether a light turn may run now in a parallel slot of the loaded `model_name` (module docstring)."""
    found = SlotAdmission(False, "", model_name, light_ctx=int(light_ctx))
    found.slots = server_slots(services, model_name)
    found.running = queue.running_on(model_name)
    if found.running >= found.slots and found.slots >= 2:
        return _refused(found, "every slot busy")
    if queue.has_waiting():
        return _refused(found, "turns already waiting")
    entry = await _loaded_entry(services, model_name)
    if entry is None:
        return _refused(found, "not loaded")
    found.slot_ctx = int(entry.context_length or _decided_ctx(services, model_name))
    pool = _served_pool(services, model_name) if found.slots >= 2 else None
    if pool is not None and getattr(pool, "unified", False):
        # the light share of the unified pool, allocated at the start (never above the per-slot cap: the context)
        found.slot_ctx = min(int(pool.reserve), found.slot_ctx) if found.slot_ctx else int(pool.reserve)
    layout = await _layout(services, model_name)
    found.slot_kv_bytes = layout.bytes_for(found.slot_ctx) if found.slot_ctx else 0
    found.light_kv_bytes = layout.bytes_for(found.light_ctx)
    if found.slots < 2:
        found.extra_bytes = found.slot_kv_bytes or found.light_kv_bytes   # one more sequence at the loaded context
        found.free_bytes = await _free_bytes(services, bool(entry.size_vram))
        fits = found.free_bytes is not None and found.extra_bytes <= found.free_bytes
        return _refused(found, "one slot: a second one needs a reload with its KV (" +
                        ("it would fit" if fits else "it would not fit") + " the free memory)")
    if found.slot_ctx < found.light_ctx:
        return _refused(found, "slot context below the light budget")
    found.extra_bytes, found.ok = 0, True           # the spare slot's KV was reserved at the load (light <= slot)
    return found


def fit_light_tools(model_name: str, slot_ctx: int, tools: list,
                    need_of: Callable[[list], int]) -> tuple[list, bool, int]:
    """
    (tools, fits, need) of a light slot turn before its first request: its indispensable context (need_of(tools):
    prompt + tool definitions + reply room, as the planner's min_ctx; scaled by the model's measured token factor)
    against the slot's context. Too big: the tools trimmed to LIGHT_TOOLS; still too big: fits False (the caller sends
    the turn back to the queue: a larger context would be a reload of the busy model).
    """
    from engine.llm.context.context_builder import token_factor

    factor = max(1.0, float(token_factor(model_name) or 1.0))
    need = int(math.ceil(need_of(tools) * factor))
    if not slot_ctx or need <= slot_ctx:
        return tools, True, need
    light = [tool for tool in tools if getattr(tool, "name", "") in LIGHT_TOOLS]
    if len(light) < len(tools):
        trimmed = int(math.ceil(need_of(light) * factor))
        if trimmed <= slot_ctx:
            logger.info("Light lane: the turn's prompt (%d tokens) exceeds the slot of %s (%d): tools trimmed to the "
                        "light set (%d -> %d, %d tokens)", need, model_name, slot_ctx, len(tools), len(light), trimmed)
            return light, True, trimmed
        need = trimmed
    if (model_name, "prompt above the slot") not in _told:
        _told.add((model_name, "prompt above the slot"))
        logger.info("Light lane: the turn's prompt (%d tokens, light tools) exceeds the slot of %s (%d tokens): it "
                    "waits in the queue instead (a larger context would reload the model)", need, model_name, slot_ctx)
    return tools, False, need


@dataclass
class LaneEstimate:
    mode: str                        # off | slot | model
    model: str = ""
    server: str = ""                 # ollama | llama-server
    slots: int = 1
    unified: bool = False            # llama-server's unified KV pool (llamacpp.kv_unified, supported or not yet known)
    context: int = 0                 # tokens per request of the main turn
    light_ctx: int = 0               # tokens of the light slot
    kv_per_slot_bytes: int = 0       # KV of one full slot at `context`
    extra_kv_bytes: int = 0          # what the light slot costs beyond one slot (paid at the load, or to be paid)
    fits: bool | None = None         # the model + every slot's KV within the memory it can use (None: not measured)
    available_bytes: int | None = None
    note: str = ""

    def describe(self) -> str:
        if self.mode == "off":
            return "off (server.light_lane_beside): a light question waits in the queue"
        if self.mode != "slot":
            return f"{self.mode} (a second model; switched off by the owner)"
        fits = {True: "yes", False: "no", None: "not measured"}[self.fits]
        kv = "one unified KV pool" if self.unified else "a full KV cache per slot"
        return (f"slot on {self.model or '-'} via {self.server}: {self.slots} slot(s), {kv}, context {self.context}, "
                f"light slot {self.light_ctx} tokens; extra KV {self.extra_kv_bytes / MB:.0f} MB (one slot "
                f"{self.kv_per_slot_bytes / MB:.0f} MB); fits: {fits}" + (f". {self.note}" if self.note else ""))


async def lane_estimate(services: ModelAccess, model_name: str = "") -> LaneEstimate:
    """
    The memory side of server.light_lane_beside for the doctor: on Ollama every slot holds a full num_ctx of KV, so
    OLLAMA_NUM_PARALLEL=2 doubles the main model's KV (the extra is one more slot at the loaded context); llama-server
    with llamacpp.kv_unified adds only the light reserve to one pool. Never loads, never changes anything.
    """
    from engine.llm.residency import beside_lane

    found = LaneEstimate(beside_lane.mode(services.settings))
    if found.mode != beside_lane.SLOT:
        return found
    settings = services.settings
    found.model = model_name or str(getattr(getattr(settings, "ollama", None), "default_model", "") or "")
    llama = _llamacpp_served(services, found.model)
    found.server = "llama-server" if llama else "ollama"
    found.slots = server_slots(services, found.model)
    entry = await _loaded_entry(services, found.model)
    found.context = int(getattr(entry, "context_length", 0) or _decided_ctx(services, found.model)
                        or getattr(getattr(settings, "ollama", None), "num_ctx", 0) or DEFAULT_LIGHT_CTX)
    layout = await _layout(services, found.model)
    found.kv_per_slot_bytes = layout.bytes_for(found.context)
    pool = _served_pool(services, found.model) if llama else None
    found.unified = bool(pool.unified) if pool is not None else bool(
        llama and getattr(settings.llamacpp, "kv_unified", False) and found.slots >= 2)
    slots = max(2, found.slots)                       # the lane needs two slots: the cost of the second one
    if found.unified:
        found.light_ctx = int(pool.reserve) if pool is not None else pool_reserve(settings)
        found.extra_kv_bytes = (slots - 1) * layout.bytes_for(found.light_ctx)
        found.note = "the slots share one pool: the light slot costs only its reserve"
    else:
        found.light_ctx = found.context
        found.extra_kv_bytes = (slots - 1) * found.kv_per_slot_bytes
        found.note = ("every slot holds a full context of KV: OLLAMA_NUM_PARALLEL=2 doubles the KV cache"
                      if not llama else "every slot holds a full context (llamacpp.kv_unified: one shared pool)")
        if found.slots < 2:
            found.note += "; one slot now: the lane is not used until the server has two"
    model = None
    try:
        model = await services.models.get(found.model)
    except Exception:
        pass
    weights = int(getattr(model, "size_bytes", 0) or 0)
    in_vram = entry is None or bool(getattr(entry, "size_vram", 0))
    free = await _free_bytes(services, in_vram)
    if free is not None and weights:
        own = int(getattr(entry, "size_vram" if in_vram else "size", 0) or 0) if entry is not None else 0
        found.available_bytes = free + own            # what the model may use: free memory + what it holds now
        found.fits = weights + found.kv_per_slot_bytes + found.extra_kv_bytes <= found.available_bytes
    return found


__all__ = ["DEFAULT_LIGHT_CTX", "LIGHT_TOOLS", "LaneEstimate", "SlotAdmission", "admit", "cap_turn",
           "fit_light_tools", "lane_estimate", "light_budget", "pool_reserve", "server_slots", "turn_cap",
           "uncap_turn"]
