"""
A graphics card shared with other programs: what a load left partly on the CPU teaches, and what it does not
(ollama.context_shared_card; part of MemoryPlanner, before CalibrationMixin).

Measured 2026-12-28 (qwen3.5:9b on an 8 GB card that another program's 4B and a few computations also used). The model
fits whole at 32768 tokens (5632 MB), and it still answered for 32 minutes at 57344 tokens, a third of it on the CPU,
for a prompt of 11.6k. Four mistakes of the same kind, a crowded moment taken for a property of the model:

  1. the measurements. A split load overstates the size (6602 MB for the 32768 tokens that take 5632 whole) and its
     "margin the runtime keeps" held whatever the other programs used (2146 MB). Both were kept on disk, the split
     point in the place of the whole one of the same context: the plan was wrong on the free card and after a restart.
     Here: a whole load is the truth. A split one never replaces it, and as soon as one whole load is known the cost
     comes from the whole ones alone (shared_cost).
  2. the ceiling. "4096 tokens or less keep it whole", learned while the card was taken, bounded every later plan of
     the session (a ceiling under the minimum also gives the headroom back, x1.5 at each growth). Here: a split load
     says something only about the room it had; with more room than that it says nothing (_whole_ceiling_for).
  3. the turn pin. A model evicted in the middle of a turn must be loaded again anyway, and it came back at the
     pinned 57344 with a plan of 32768 in hand. Here: when it is not loaded, the pin gives way to the plan, never
     under the largest need of the running turn (_pin_released).
  4. the stay. A model loaded split stayed split for as long as it was used, also with the card free again. Here: at
     the start of a turn (the safe point, never inside one) a split model whose size now fits whole is loaded again
     once (_take_room_back). Only the room free beside the other programs counts: nothing is evicted for it.

On since 2026-12-30, measured on the real 8 GB card (scripts/bench/shared_card_check.py, the 9B, 3 GB of the card taken and
given back; three of the four rounds, the fourth could not change the verdict): whole again after one load of 7 s, 50
tokens/s; without it the model stayed 43% on the GPU at 0.4 tokens/s (the processor was loaded too). Off: the planner
decides as before, and the file keeps its format.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from engine.llm.context.context_builder import token_factor
from engine.llm.context.context_calibration import FULL_SHARE, CostModel, fit_line
from engine.llm.context.context_plan import (CONTEXT_STEP, FALLBACK_LAYERS, FIT_MARGIN_MB, GROWTH_RATIO, HEADROOM_RATIO,
                                             MB, round_context, round_context_down)

if TYPE_CHECKING:
    from engine.llm.catalogue.model_registry import ModelInfo

logger = logging.getLogger(__name__)

# A room counts as larger than another only beyond this (two readings of the same card differ by some tens of MB)
ROOM_NOISE_MB = 256
UNLOAD_CHECKS, UNLOAD_CHECK_S = 40, 0.25     # how long an unload is waited for before the load that follows it


def is_whole(point: dict) -> bool:
    """The load of this point had every layer on the GPU."""
    return float(point.get("vram_mb") or 0) >= FULL_SHARE * float(point.get("size_mb") or 0) > 0


def whole_points(entry: dict | None) -> list[dict]:
    """The loads of a calibration entry seen whole on the GPU, by context."""
    return sorted((p for p in (entry or {}).get("points") or [] if is_whole(p)), key=lambda p: p["ctx"])


def shared_cost(entry: dict | None, *, analytic_bpt: float, analytic_min_mb: float, min_ctx: int,
                reserve_mb: float) -> CostModel | None:
    """The cost of the context from the whole loads alone (None = none was seen: the caller's own rule). The room kept
    beyond the size: the buffers measured beside a whole load plus the default reserve, never a split load's margin."""
    points = whole_points(entry)
    line = fit_line(points, analytic_bytes_per_token=analytic_bpt, analytic_size_min_mb=analytic_min_mb,
                    min_ctx=min_ctx)
    if line is None:
        return None
    return CostModel("calibrated", line[0], line[1], float((entry or {}).get("extra_mb") or 0) + reserve_mb,
                     len(points))


def split_ceiling(split: dict, room_mb: float, whole: list[dict], cost: CostModel | None) -> int:
    """
    The largest context a split load allows whole on the GPU with `room_mb` free (0 = it says nothing about that much
    room). split: {ctx, vram_mb, room_mb} of the load. The largest whole load under it, extended by what the GPU took
    beyond it; never under a whole load whose own size fits the room, never the split context itself.
    """
    if room_mb > split["room_mb"] + ROOM_NOISE_MB:
        return 0
    below = [p for p in whole if p["ctx"] < split["ctx"]]
    if not below or cost is None or cost.bytes_per_token <= 0:
        return 0
    anchor = below[-1]
    took = split["vram_mb"] + min(0.0, room_mb - split["room_mb"])
    between = round_context_down(anchor["ctx"] + (took - anchor["size_mb"]) * MB / cost.bytes_per_token)
    proven = max((p["ctx"] for p in below if p["size_mb"] + (cost.overhead_mb or 0) <= room_mb), default=0)
    return max(CONTEXT_STEP, proven, min(between, round_context_down(split["ctx"] - 1)))


class SharedCardMixin:
    """The planner side of the rule (see the module docstring)."""

    def _shares_card(self) -> bool:
        return bool(getattr(self.policy, "shared_card", False) and getattr(self.policy, "whole_on_gpu", False))

    # ---- 1 and 2: what a split load teaches --------------------------------------------------------------- #

    def _whole_loads(self, model: ModelInfo) -> list[dict]:
        from engine.llm.residency import memory_planner

        return whole_points(self._calibration_entry(model, memory_planner.ollama_kv_cache_type())[1])

    async def _note_split(self, model: ModelInfo, ctx: int, vram_mb: float, size_mb: float, entry: dict) -> None:
        """A load measured split: remembered with the room it HAD. The free VRAM recorded before the load when it is
        known; else what the load filled (a split load fills the GPU up to the runtime's margin and less than one
        layer): the measurement may come a turn later, when the other program has already left the card."""
        gpu = await self.gpu()
        before = (self._observed.get(model.name) or (None,) * 4)[3]
        cost = self._costs.get(model.name)
        margin = cost.overhead_mb if cost and cost.overhead_mb is not None else self._vram_reserve_mb(gpu)
        layer = size_mb / FALLBACK_LAYERS
        room = before if before is not None else min(gpu.free_mb + await self._own_vram_mb(model, entry, gpu),
                                                     vram_mb + margin + layer)
        self._split_loads[model.name] = {"ctx": ctx, "vram_mb": vram_mb, "room_mb": room}
        logger.info("Load of %s at %d tokens is split between GPU and CPU with %d MB of room: it bounds the context "
                    "only while the room is not larger", model.name, ctx, room)

    def _whole_ceiling_for(self, model: ModelInfo, room_mb: float) -> int:
        """The measured ceiling of a context that keeps the model whole, for a plan with this much room (0 = none)."""
        if not getattr(self.policy, "whole_on_gpu", False):
            return 0
        if not self._shares_card():
            return self._whole_ceiling.get(model.name, 0)
        split = self._split_loads.get(model.name)
        ceiling = split_ceiling(split, room_mb, self._whole_loads(model), self._costs.get(model.name)) if split else 0
        self._whole_ceiling[model.name] = ceiling         # what the growth and the hold read until the next plan
        return ceiling

    def _whole_limit(self, name: str) -> int:
        """The largest context known to keep the model whole on the GPU: the ceiling measured on this machine, else
        the larger of its last plan's estimate and its largest load seen whole (0 = none, or
        ollama.context_whole_on_gpu off). A limit below the minimum context means none (a model that is never whole:
        it keeps the headroom, fewer reloads), as in plan_context. On a shared card a model already seen whole is not
        one that is never whole: its largest whole load is the limit of the headroom while the card is taken."""
        from engine.llm.residency.memory_planner import minimum_context

        if not getattr(self.policy, "whole_on_gpu", False):
            return 0
        seen = self._whole_seen.get(name)
        largest_seen = int(seen[0]) if seen else 0
        limit = int(self._whole_ceiling.get(name) or 0) or max(int(self._whole_fit.get(name) or 0), largest_seen)
        if limit < minimum_context() and self._shares_card():
            limit = largest_seen
        return limit if limit >= minimum_context() else 0

    @staticmethod
    def _grown(current: int, min_ctx: int, cap: int, whole: int = 0) -> int:
        """
        New context of a loaded model whose prompt does not fit: one big jump (one reload, then stable).
        whole: the largest context known to keep the whole model on the GPU (0 = none known, or the rule is off). The
        jump's headroom never takes the model past it; a need beyond it gets the need itself, so the fewest layers go
        to the CPU (measured 2026-12-14, coding rematch: 20480 -> 36864 -> 40960 put 1-2 of the 9B's 33 layers on the
        CPU while its largest prompt was 18k and 32768 fits whole on the 8 GB card).
        """
        grown = max(round_context(min_ctx * HEADROOM_RATIO), round_context(current * GROWTH_RATIO))
        if whole:
            grown = min(grown, max(whole, round_context(min_ctx)))
        return max(min(grown, cap), min_ctx) if cap else grown

    # ---- 3: the pin of a model that must be loaded again --------------------------------------------------- #

    async def _pin_released(self, name: str, decided: int) -> bool:
        """The turn's pin gives way to a smaller plan: the model is not loaded (its prompt is read again anyway) and
        the plan holds the largest need of the running turn."""
        if not self._shares_card() or self._own_server_holds(name) or self._active_yarn(name):
            return False
        if decided < self._turn_needs.get(name, 0) * max(1.0, token_factor(name)):
            return False
        return not any(name in (e.get("name"), e.get("model")) for e in await self._fresh_running())

    # ---- 4: whole again when the card is free --------------------------------------------------------------- #

    async def _take_room_back(self, model: ModelInfo) -> bool:
        """At the start of a turn: a model loaded split, that would now fit whole beside the other programs, is loaded
        again once at a context that keeps it whole. True when it will be."""
        from engine.llm.residency.memory_planner import minimum_context

        name = model.name
        self._load_whole.pop(name, None)                 # of a turn that ended before it loaded anything
        # the turn that starts is already open here (prepare.py opens it before its safe point): another one is not
        busy = self._turns_active > 1 or name in self._turn_pins
        if not self._shares_card() or name in self._pending or name in self._reload_to or busy \
                or self.context_override(name) is not None or self._active_yarn(name):
            return False
        entry = await self._running_entry(name)
        size, vram = float((entry or {}).get("size") or 0), float((entry or {}).get("size_vram") or 0)
        loaded_ctx = int((entry or {}).get("context_length") or 0)
        whole = self._whole_loads(model)
        if not size or not loaded_ctx or vram >= FULL_SHARE * size or not whole:
            return False                                 # not loaded, whole already, or never seen whole: no promise
        gpu = await self.gpu()
        if not gpu.available:
            return False
        room = gpu.free_mb + await self._own_vram_mb(model, entry, gpu)
        cost = self._costs.get(name)
        if cost is None or cost.overhead_mb is None or room <= self._room_tried.get(name, 0) + ROOM_NOISE_MB:
            return False                                 # tried with this much room already
        wanted = max(self.need_floor_for(name), round_context(self._min_ctx.get(name, 0)), minimum_context())
        # One try for this much room: the measured buffers and the small margin are enough to try. The full reserve of
        # a normal load refused, by 23 MB, a load that Ollama had room for (its log of 2026-12-29: 196 MB to spare).
        spare = max(0.0, self._vram_reserve_mb(gpu) - FIT_MARGIN_MB)
        target = whole_target(loaded_ctx, wanted, cost, room + spare, int(model.context_length or 0))
        if not target:
            logger.info("%s stays split: no context from %d to %d tokens is whole in the %d MB of room", name, wanted,
                        loaded_ctx, room)
            return False
        self._room_tried[name] = room
        if target == loaded_ctx:                         # Ollama loads a model again only for another context
            unload = getattr(self._client, "unload_model", None)
            if unload is None:
                return False
            await unload(name)
            for _ in range(UNLOAD_CHECKS):               # Ollama answers at once and frees the card a moment later
                if not any(name in (e.get("name"), e.get("model")) for e in await self._fresh_running()):
                    break
                await asyncio.sleep(UNLOAD_CHECK_S)
            self.memory_freed()
            self._load_whole[name] = target
        else:
            self._reload_to[name] = target
        self._decisions[name] = {**(self._decisions.get(name) or self._base_options()), "num_ctx": target}
        self._remember(name, target, "measured")
        logger.info("Context of %s: %d instead of %d, the card has %d MB of room again and holds it whole (%d%% of it "
                    "was on the GPU)", name, target, loaded_ctx, room, round(100 * vram / size))
        return True


    def _load_decided(self, name: str, min_ctx: int) -> dict | None:
        """The options of the first load after _take_room_back unloaded the model (None = none, or the need grew)."""
        target = self._load_whole.pop(name, 0)
        if not target or target < min_ctx:
            return None
        self._decisions[name] = {**self._base_options(), "num_ctx": target}
        return dict(self._decisions[name])


def whole_target(loaded_ctx: int, wanted: int, cost: CostModel, room_mb: float, native: int = 0) -> int:
    """The context to load a split model again with: the largest one whole in `room_mb`, never under `wanted` nor above
    the loaded one (a larger one is nearer to the limit, and a try that comes out split is lost). 0 = none."""
    def fits(context: int) -> bool:
        return cost.size_mb(context) + (cost.overhead_mb or 0) <= room_mb and (not native or context <= native)

    target = max(wanted, loaded_ctx)
    while target >= wanted and target > 0 and not fits(target):
        target -= CONTEXT_STEP
    return target if target >= wanted and target > 0 else 0


__all__ = ["ROOM_NOISE_MB", "SharedCardMixin", "is_whole", "shared_cost", "split_ceiling", "whole_points",
           "whole_target"]
