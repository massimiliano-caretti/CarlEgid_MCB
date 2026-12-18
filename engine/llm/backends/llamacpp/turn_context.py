"""
The llama-server across a turn (part of LlamaCppBackend): held while a turn uses it, planned for the turn's growth.

Found live (engine.log 2026-10-12, 12:48-13:15): a coding turn on qwen3-coder:30b through llama-server started the
server with 24576 tokens of context (the first request's need x HEADROOM_RATIO) and restarted it at 36864 when the
turn outgrew it: a cold re-read of 17-35k tokens ("Slow first token 60 s"). Between two steps the server is idle while
a tool runs or a permission is waited for, and nothing told it a turn was going on: its idle timeout
(llamacpp.idle_timeout_s) could stop it, and a side call to another model on Ollama (a title, a memory extraction)
could take its VRAM (llamacpp.yield_to_ollama) - the next step started the server again and read everything cold.

  - hold (llamacpp.hold_during_turn): the memory planner's turn pin (engine/llm/context/turn_context_pin.py, opened
    and closed by ChatRunner around every turn) forwards the turns to the backend. From the first request a running
    turn sends to the server until the last turn ends the server is HELD: not stopped for idleness, not stopped for
    another model's VRAM (reclaimable_vram_mb 0, yield_to_chat None). The idle timer starts when the hold ends.
  - pin (llamacpp.pin_turn_context): a server started inside a turn plans its context for the turn's expected growth:
    the request's need plus the 90th percentile of how much past turns of this model grew past their first prompt
    (MemoryPlanner.typical_growth, data/context_growth.json), never less than need x HEADROOM_RATIO, never below the
    context the server already had in this turn, still capped by the planner's context. Fewer expert layers on the
    GPU from the start, bounded by the measured growth, against a restart with a full cold re-read.
  - a restart the turn still needs saves and restores the slot's prompt cache (slot_state.py).
Off = today's behaviour; the settings only avoid work.
"""

from __future__ import annotations

import contextvars
import time
from typing import TYPE_CHECKING, Callable

from engine.llm.backends.llamacpp.common import logger
from engine.llm.backends.llamacpp.profile import plan_cpu_moe
from engine.llm.context.context_plan import CONTEXT_STEP, HEADROOM_RATIO, round_context

if TYPE_CHECKING:
    from engine.llm.backends.llamacpp.profile import ModelProfile

# The turn whose task sends a request (set by turn_opened in the turn's task, inherited by its child tasks and threads):
# the hold is counted per turn, so a turn that never used the server does not keep it held after the turn that used it
# ended (review 2026-10-29). A request outside a known turn counts for every running turn (the previous behaviour).
_CURRENT_TURN: contextvars.ContextVar[object | None] = contextvars.ContextVar("llamacpp_turn", default=None)
_ANY_TURN = object()


def speed_context(profile: ModelProfile, available_vram_mb: int, need: int, upper: int, cache_type: str,
                  reserve_mb: int, growth: int = 0, floor: int = 0, pool_extra: int = 0) -> tuple[int, int | None]:
    """
    (context, --n-cpu-moe layers) chosen for generation speed. Every token of context is KV cache on the GPU, and the
    VRAM it takes pushes expert layers to the CPU: measured with a 30B MoE on 8 GB, 57344 tokens (KV 2.9 GB) left 2
    of 48 expert layers on the GPU and generation fell to 7-9 tokens/s from 16 at 8k. So the context starts from what
    the request needs (prompt + reply, plus HEADROOM_RATIO so a growing turn does not restart the server at once) and
    only grows towards `upper` (the planner's context, the model maximum) while that costs no expert layer on the GPU:
    unused context is traded for expert layers. Adaptive: model layout, cache type and free VRAM decide, no constants.
    growth: tokens the turn is expected to add to `need` (the learned pin, module docstring), covered when it exceeds
    the margin; floor: the context the server already had in this turn (never smaller); pool_extra: tokens of a unified
    KV pool beyond the request's context (llamacpp.kv_unified: the light slot's reserve, kv_pool.py), in the VRAM only.
    """
    need = max(0, need)
    base = max(CONTEXT_STEP, round_context(max(need * HEADROOM_RATIO, need + max(0, growth))), max(0, floor))
    if upper:
        base = min(base, max(upper, CONTEXT_STEP))
    extra = max(0, int(pool_extra))
    layers = plan_cpu_moe(profile, available_vram_mb, base + extra, cache_type, reserve_mb)
    if layers is None:
        return base, None
    context = base
    while upper and context + CONTEXT_STEP <= upper and \
            plan_cpu_moe(profile, available_vram_mb, context + CONTEXT_STEP + extra, cache_type, reserve_mb) == layers:
        context += CONTEXT_STEP
    return context, layers


class TurnContextMixin:
    """Needs _server, _active, _last_used and _settings of the backend."""

    def _init_turn_context(self) -> None:
        self._turns_active = 0
        self._open_turns: set = set()                 # identities of the running turns (turn_opened(turn_id))
        self._turns_used: set = set()                 # running turns that sent a request to the server (_ANY_TURN: unknown)
        self._turn_contexts: dict[str, int] = {}      # model -> context the server had in the running turn(s)
        # MemoryPlanner.typical_growth (attach_llamacpp_backend): learned growth of a turn past its first prompt
        self.learned_growth: Callable[[str], int | None] | None = None
        # engines.predict_context_growth (engine/llm/engines/chat_growth.py, set by memory_reuse.attach): a chat's
        # measured growth per turn. None = only the turn's own growth (as before)
        self.growth_predictor = None

    # ------------------------------------------------------------------ #
    # Turns (forwarded by the memory planner's turn pin)
    # ------------------------------------------------------------------ #

    def turn_opened(self, turn_id: object | None = None) -> None:
        """A turn starts (ChatRunner, through the planner's turn pin); turn_id: its identity (requests sent from its
        task are counted for it)."""
        self._turns_active += 1
        if turn_id is not None:
            self._open_turns.add(turn_id)
            _CURRENT_TURN.set(turn_id)

    def turn_closed(self, turn_id: object | None = None) -> None:
        """A turn ended: the hold ends with the last turn that used the server, the pins with the last turn; the idle
        timer starts counting when the hold ends."""
        self._turns_active = max(0, self._turns_active - 1)
        if turn_id is not None:
            self._open_turns.discard(turn_id)
            if turn_id in self._turns_used:
                self._turns_used.discard(turn_id)
                self._last_used = time.time()
        if self._turns_active:
            return
        if self._turns_used:                          # requests of unknown turns: held until the last turn ended
            self._last_used = time.time()
        self._turns_used.clear()
        self._open_turns.clear()
        self._turn_contexts.clear()

    @property
    def held(self) -> bool:
        """A running turn used the server: neither its idle timeout nor another model's load stops it."""
        return bool(getattr(getattr(self, "_settings", None), "hold_during_turn", True)) \
            and getattr(self, "_turns_active", 0) > 0 and bool(getattr(self, "_turns_used", None))

    def idle_expired(self, idle_limit: float) -> bool:
        """Unused for idle_limit seconds, no request running and no turn holding it (the watchdog stops it)."""
        return bool(idle_limit) and not self._active and not self.held and time.time() - self._last_used > idle_limit

    def _turn_request(self, model: str) -> None:
        """A request of `model` is about to be served (_acquire): inside a turn it holds the server and pins its context."""
        server = self._server
        if not self._turns_active or server is None:
            return
        turn = _CURRENT_TURN.get()
        self._turns_used.add(turn if turn is not None and turn in self._open_turns else _ANY_TURN)
        self._turn_contexts[model] = max(self._turn_contexts.get(model, 0), int(getattr(server, "context", 0) or 0))

    # ------------------------------------------------------------------ #
    # The context a server started inside a turn plans for
    # ------------------------------------------------------------------ #

    def _pin_on(self) -> bool:
        return bool(getattr(self._settings, "pin_turn_context", True))

    def _turn_floor(self, model: str) -> int:
        """The context the server already had for this model in the running turn (0: none, or the pin is off)."""
        if not self._turns_active or not self._pin_on():
            return 0
        return self._turn_contexts.get(model, 0)

    def _turn_growth(self, model: str, need: int) -> int:
        """Tokens the turn is expected to add to this request's need (0 outside a turn, when not learned, or off)."""
        if not self._turns_active or not self._pin_on() or self.learned_growth is None:
            return 0
        try:
            growth = int(self.learned_growth(model) or 0)
        except Exception as exc:                      # a measurement: never a reason not to start the server
            logger.debug("Learned context growth of %s not available: %s", model, exc)
            return 0
        if growth <= 0:
            return 0
        from engine.llm.context.context_builder import scaled_tokens

        growth = int(scaled_tokens(growth, model))    # the planner's estimate, corrected per model as `need` is
        logger.info("llama-server context for %s planned for the turn's usual growth: %d + %d tokens", model, need, growth)
        return growth

    # ------------------------------------------------------------------ #
    # A chat's growth across its turns (engines.predict_context_growth)
    # ------------------------------------------------------------------ #

    def _note_chat_need(self, model: str, need: int) -> None:
        """A request of a running turn needs `need` tokens: noted for its chat (chat_growth.py)."""
        turn = _CURRENT_TURN.get()
        if not need or turn is None or turn not in self._open_turns:
            return
        from engine.llm.residency.warm_state import current_conversation

        self.growth_predictor.note(current_conversation(), turn, model, need)

    def _predicted_growth(self, model: str) -> int:
        """Tokens a start inside a turn should cover for the next turns of its chat (0: off, unknown, or no turn)."""
        if getattr(self, "growth_predictor", None) is None or not self._turns_active or not self._pin_on():
            return 0
        from engine.llm.residency.warm_state import current_conversation

        chat = current_conversation()
        growth = int(self.growth_predictor.growth(chat, model) or 0)
        if growth > 0:
            logger.info("llama-server context for %s planned for the chat's measured growth: + %d tokens over its "
                        "next %d turns", model, growth, self.growth_predictor.turns)
        return growth
