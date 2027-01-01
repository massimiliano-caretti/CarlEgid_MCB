"""
Model queue: two people, two models, one GPU.

When a turn of user A runs on model X and user B starts a turn on model Y, Ollama loads Y next to X if they fit; if
they do not, every step of either turn evicts the other model and reloads its own (seconds to minutes per step, and
the cached prompt prefixes are lost each time): both answers become many times slower than running them one after the
other. This queue makes the second turn WAIT ("queued", a status line the user sees) until no turn of ANOTHER user
needs a model that cannot stay loaded with Y.

Adaptive and installation-agnostic: whether two models can stay loaded together is asked to the residency policy
(engine/llm/residency/residency.py can_coexist: what Ollama has loaded, the measured or estimated model sizes, the free VRAM or
RAM). On a machine where they fit, or when it cannot be told, nothing waits (as before). Rules:

  - only OTHER users' turns count: one person with two chats on two models is never queued (single-user behaviour
    unchanged);
  - first come, first served, with BOUNDED overtaking (I219-7, the external report of 2026-10-25: a turn whose model
    can run now waited behind one that could not): a waiting turn that is compatible now starts before the turns
    queued ahead of it only while each of them has been overtaken fewer than MAX_OVERTAKES times; the oldest turn is
    then served first, so a stream of compatible turns cannot starve a waiting one;
  - a queued turn starts anyway after server.model_queue_max_wait_s (a very long turn never blocks the other user
    forever); the queue is re-checked every few seconds (models unloaded meanwhile, sizes measured);
  - server.model_queue: off = no queue at all (as before).

Several chats of one person open at once (server.model_queue_scope: chats, the default; users = the rules above): every
CHAT counts as its own party, so two chats of the same person on two models that cannot stay loaded together take
turns instead of swapping the models at every step; and a model already answering as many turns as Ollama serves at
once (OLLAMA_NUM_PARALLEL, 1 by default: memory_planner.ollama_num_parallel; llamacpp.parallel for a model CarlEgid's
llama-server serves: parallel_slot.server_slots) makes a further turn on the same model
wait too, instead of interleaving the steps of both turns in one KV-cache slot (each step would re-read the other
turn's prompt). Where Ollama serves more requests at once, as many turns run together; still first come, first served.

The turn slot (server.max_parallel_turns) is taken before this queue: a queued turn holds its slot.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

RECHECK_S = 5.0                      # a waiting turn checks again at least this often
MAX_OVERTAKES = 2                    # a waiting turn lets at most this many later compatible turns go first
OWNER = "__owner__"                  # the person at this computer has no account (user_id None)
OFF_VALUES = {"off", "false", "no", "none", "never", "disabled", "0"}
SCOPE_USERS, SCOPE_CHATS = "users", "chats"        # server.model_queue_scope


def queue_enabled(settings: Any) -> bool:
    """server.model_queue: auto (default) | off (an unquoted YAML `off` arrives as False)."""
    value = getattr(getattr(settings, "server", None), "model_queue", "auto")
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in OFF_VALUES


def queue_scope(settings: Any) -> str:
    """server.model_queue_scope: chats (the settings default) | users (one person's chats never wait for each other;
    also any unknown value)."""
    value = str(getattr(getattr(settings, "server", None), "model_queue_scope", SCOPE_USERS) or SCOPE_USERS)
    return SCOPE_CHATS if value.strip().lower() == SCOPE_CHATS else SCOPE_USERS


@dataclass
class _Ticket:
    user: str
    model: str
    since: float = field(default_factory=time.monotonic)
    chat: str = ""                     # the chat of the turn ("" = not given)
    party: str = ""                    # who the turn belongs to for the rules: the user, or the chat (scope chats)
    per_chat: bool = False             # acquired with scope chats: the same-model limit applies
    overtaken: int = 0                 # later turns that started before this one (bounded by MAX_OVERTAKES)
    alone: bool = False                # runs only when no other turn runs on its model (beside_lane.leave_slot)


class ModelQueue:
    def __init__(self, residency: Any = None, *, enabled: Callable[[], bool] = lambda: True,
                 max_wait_s: Callable[[], float] = lambda: 900.0, recheck_s: float = RECHECK_S,
                 scope: Callable[[], str] = lambda: SCOPE_USERS, model_slots: Callable[[], int] = lambda: 1,
                 slots_of: Callable[[str], int] | None = None):
        self._residency = residency
        self._enabled = enabled
        self._max_wait_s = max_wait_s
        self._scope = scope
        self._model_slots = model_slots
        self._slots_of = slots_of            # per model (llama-server's llamacpp.parallel or Ollama's); else model_slots
        self._recheck_s = recheck_s
        self._condition = asyncio.Condition()
        self._active: list[_Ticket] = []
        self._waiting: list[_Ticket] = []

    # ------------------------------------------------------------------ #
    # State
    # ------------------------------------------------------------------ #

    def snapshot(self) -> dict:
        """Running and queued turns (model, waited seconds; no user ids) for the owner's diagnostics."""
        now = time.monotonic()
        return {"running": [{"model": t.model} for t in self._active],
                "queued": [{"model": t.model, "waiting_s": round(now - t.since, 1)} for t in self._waiting]}

    def position(self, ticket: _Ticket) -> int:
        return self._waiting.index(ticket) + 1 if ticket in self._waiting else 0

    def running_on(self, model: str) -> int:
        """Turns running on `model` now (a read: no lock, the parallel-slot lane's question)."""
        return sum(1 for t in self._active if t.model == model)

    def has_waiting(self) -> bool:
        return bool(self._waiting)

    def slots(self, model: str) -> int:
        """Requests the server answers at once on `model` (1 when it cannot tell)."""
        try:
            return max(1, int(self._slots_of(model) if self._slots_of is not None else self._model_slots()))
        except Exception:                          # unknown: one at a time, Ollama's default
            return 1

    def queued_chats(self) -> set[str]:
        """The chats whose turn is waiting in the queue (their "waiting for the model" state)."""
        return {t.chat for t in self._waiting if t.chat}

    def waited(self) -> dict[str, float]:
        """The same chats with the seconds each has waited so far (the live monitor)."""
        now = time.monotonic()
        return {t.chat: round(now - t.since, 1) for t in self._waiting if t.chat}

    def _slots_full(self, ticket: _Ticket) -> bool:
        """Scope chats: the model already answers as many turns as Ollama serves at once (alone: any turn on it)."""
        if ticket.alone:
            return self.running_on(ticket.model) >= 1
        if not ticket.per_chat:
            return False
        return self.running_on(ticket.model) >= self.slots(ticket.model)

    async def _compatible(self, ticket: _Ticket) -> bool:
        """True when the models of the other users' (or chats') running turns can stay loaded with this turn's model."""
        if self._slots_full(ticket):
            return False
        others = {t.model for t in self._active if t.party != ticket.party}
        if not others or ticket.model in {t.model for t in self._active}:
            return True                            # no other user, or the model is already in use: nothing new to load
        if self._residency is None:
            return True
        try:
            fits = await self._residency.can_coexist(sorted(others | {ticket.model}))
        except Exception as exc:                   # unsure: as before the queue
            logger.debug("Model queue: residency not available: %s", exc)
            return True
        return fits is not False                   # None (cannot tell): as before

    def _blocking_model(self, ticket: _Ticket) -> str:
        if self._slots_full(ticket):
            return ticket.model                    # the same model, busy with another chat's turn
        others = [t.model for t in self._active if t.party != ticket.party and t.model != ticket.model]
        return others[0] if others else ""

    async def would_wait(self, model: str, user_id: str | None, conversation_id: str | None = None) -> str:
        """
        The model a turn on `model` would wait for now ("" = it would start at once, or the queue is off), without
        queueing it: the CPU lane's question (engine/llm/residency/cpu_lane.py).
        """
        if not self._enabled():
            return ""
        per_chat = self._scope() == SCOPE_CHATS and bool(conversation_id)
        user = user_id or OWNER
        probe = _Ticket(user=user, model=model or "", chat=conversation_id or "",
                        party=f"chat:{conversation_id}" if per_chat else user, per_chat=per_chat)
        if self._waiting or not await self._compatible(probe):
            return self._blocking_model(probe) or "earlier turns"
        return ""

    async def fits_beside(self, model: str, user_id: str | None, conversation_id: str | None = None) -> str:
        """
        The models of the other running turns `model` is KNOWN to stay loaded beside, joined by ", " ("" = no: nobody
        else is running, nothing is queued ahead, the model is busy, or the residency policy cannot tell): the beside
        lane's question (engine/llm/residency/beside_lane.py). Stricter than the queue itself, which lets a turn run
        when the fit cannot be told.
        """
        if not self._enabled() or self._waiting or self._residency is None or not model:
            return ""
        per_chat = self._scope() == SCOPE_CHATS and bool(conversation_id)
        user = user_id or OWNER
        probe = _Ticket(user=user, model=model, chat=conversation_id or "",
                        party=f"chat:{conversation_id}" if per_chat else user, per_chat=per_chat)
        others = {t.model for t in self._active if t.party != probe.party} - {model}
        if not others or self._slots_full(probe):
            return ""
        if model in {t.model for t in self._active}:
            fits: bool | None = True               # already loaded beside them by a running turn
        else:
            try:
                fits = await self._residency.can_coexist(sorted(others | {model}))
            except Exception as exc:
                logger.debug("Model queue: residency not available: %s", exc)
                return ""
        return ", ".join(sorted(others)) if fits is True else ""

    # ------------------------------------------------------------------ #
    # Acquire / release
    # ------------------------------------------------------------------ #

    async def acquire(self, model: str, user_id: str | None,
                      on_queued: Callable[[str, int], Awaitable[None]] | None = None,
                      conversation_id: str | None = None, alone: bool = False) -> _Ticket | None:
        """
        Waits until this turn may run on `model` without swapping another user's model out. Returns the ticket to
        release at the end of the turn (None when the queue is off: nothing to release). on_queued(blocking_model,
        position) is called once when the turn has to wait (blocking_model == model: the same model is busy).
        alone: the turn starts only when no other turn runs on `model` (a light turn too large for a parallel slot).
        """
        if not self._enabled():
            return None
        per_chat = self._scope() == SCOPE_CHATS and bool(conversation_id)
        user = user_id or OWNER
        ticket = _Ticket(user=user, model=model or "", chat=conversation_id or "",
                         party=f"chat:{conversation_id}" if per_chat else user, per_chat=per_chat, alone=alone)
        deadline = ticket.since + max(0.0, float(self._max_wait_s()))
        announced = False
        async with self._condition:
            self._waiting.append(ticket)
            try:
                while True:
                    ahead = self._waiting[:self._waiting.index(ticket)]
                    if (not ahead or all(t.overtaken < MAX_OVERTAKES for t in ahead)) and await self._compatible(ticket):
                        for earlier in ahead:
                            earlier.overtaken += 1         # it was not compatible; it gets closer to its turn
                        break
                    if time.monotonic() >= deadline:
                        logger.info("Model queue: %s waited %.0f s, starting anyway", ticket.model,
                                    time.monotonic() - ticket.since)
                        break
                    if not announced:
                        announced = True
                        logger.info("Model queue: turn on %s queued behind %s", ticket.model,
                                    self._blocking_model(ticket) or "earlier turns")
                        if on_queued is not None:
                            try:
                                await on_queued(self._blocking_model(ticket), self.position(ticket))
                            except Exception as exc:
                                logger.debug("Queued notice not sent: %s", exc)
                    wait = min(self._recheck_s, max(0.05, deadline - time.monotonic()))
                    try:
                        await asyncio.wait_for(self._condition.wait(), timeout=wait)
                    except asyncio.TimeoutError:
                        pass
            except BaseException:
                self._waiting.remove(ticket)
                self._condition.notify_all()       # the turns behind it may go now
                raise
            self._waiting.remove(ticket)
            self._active.append(ticket)
            self._condition.notify_all()           # the next queued turn may be compatible too
        return ticket

    async def release(self, ticket: _Ticket | None) -> None:
        if ticket is None:
            return
        async with self._condition:
            if ticket in self._active:
                self._active.remove(ticket)
            self._condition.notify_all()


def queue_for(services: ModelAccess) -> ModelQueue:
    """The process-wide queue of the engine (created on first use, settings read at every turn)."""
    queue = getattr(services, "model_queue", None)
    if queue is None:
        settings = services.settings
        from engine.llm.residency.memory_planner import ollama_num_parallel
        from engine.llm.residency.parallel_slot import server_slots
        queue = ModelQueue(getattr(services, "residency", None), enabled=lambda: queue_enabled(settings),
                           max_wait_s=lambda: float(getattr(settings.server, "model_queue_max_wait_s", 900) or 0),
                           scope=lambda: queue_scope(settings), model_slots=ollama_num_parallel,
                           slots_of=lambda model: server_slots(services, model))
        services.model_queue = queue
    return queue
