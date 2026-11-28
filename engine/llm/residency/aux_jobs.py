"""
Auxiliary jobs on the residency policy (moved out of residency.py, its size): what a job may do when its model would
evict the resident one, and the job's run: at once, as a continuation of the chat, deferred, or stopped for a chat turn.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from engine.llm.residency.side_calls import SideCallYielded

logger = logging.getLogger(__name__)

MAX_YIELDS = 3                # a side call stopped this many times runs to its end the next time

# What an auxiliary task may do when its model would evict the resident one
USE_RESIDENT = "resident"     # run on the resident (main) model, short prompt
DEFER = "defer"               # wait for idle, then decide again
SKIP = "skip"                 # not worth it: do nothing


class PrefixNotUsable(Exception):
    """A job asked to continue the chat's prompt could not use it (tool calls, no answer): it runs deferred instead."""


async def side_chat(client, choice: "AuxChoice", prompt: str, options: dict | None = None) -> dict:
    """
    One side request on choice.model: a standalone one-message prompt, or (choice.prefix, D86 (a)) the prompt
    appended to the chat's own messages with the chat's tools and options. A continuation that answers with tool
    calls or with nothing raises PrefixNotUsable (run_aux then defers the job to a standalone prompt).
    """
    message = {"role": "user", "content": prompt}
    if getattr(choice, "prefix", None) is None:
        return await client.chat(choice.model, [message], think=False, options={**(choice.options or {}),
                                                                                 **(options or {})})
    prefix = choice.prefix
    reply = await client.chat(choice.model, [*prefix["messages"], message], tools=prefix.get("tools"), think=False,
                              options={**(prefix.get("options") or {}), **(options or {})})
    if (reply or {}).get("tool_calls") or not str((reply or {}).get("content") or "").strip():
        raise PrefixNotUsable("tool calls or no text")
    return reply


@dataclass
class AuxChoice:
    """Model to use for an auxiliary task (None = do not run it now) and the options that avoid a reload."""
    model: str | None
    options: dict
    reason: str
    # (a) continuation of the chat's prompt: {"messages": [...], "tools": [...] | None, "options": {...}} (None = a
    # standalone prompt). The job appends its request as the last user message and sends tools and options unchanged
    prefix: dict | None = None

    @property
    def runnable(self) -> bool:
        return self.model is not None


class AuxJobs:
    """ResidencyPolicy's side of the jobs: choose, cache_at_stake, chat_prefix and the waits are the policy's."""

    async def run_aux(self, aux_model: str, job: Callable[[AuxChoice], Awaitable[Any]], *,
                      fallback_when_idle: str = USE_RESIDENT, main_model: str | None = None,
                      max_wait_s: float | None = 6 * 3600, extendable: bool = False, yields: bool = False) -> Any:
        """
        yields: the job stops for a chat turn and runs again when the chat is quiet (side_calls.py), MAX_YIELDS times.
        """
        for _ in range(MAX_YIELDS if yields else 0):
            try:
                return await self._run_aux(aux_model, job, fallback_when_idle, main_model, max_wait_s, extendable, True)
            except SideCallYielded:
                logger.info("Residency: side call of %s stopped for a chat turn, it runs again later", aux_model)
        return await self._run_aux(aux_model, job, fallback_when_idle, main_model, max_wait_s, extendable, False)

    async def _run_aux(self, aux_model: str, job: Callable[[AuxChoice], Awaitable[Any]], fallback_when_idle: str,
                       main_model: str | None, max_wait_s: float | None, extendable: bool, yields: bool) -> Any:
        """
        Runs an auxiliary job: at once if aux_model fits (or is resident); otherwise waits for idle
        and decides again (then fallback_when_idle applies). Returns the result of job, or None.
        A model that holds an active chat's cache (D86): the job continues the chat's prompt when `extendable`
        and possible (it raises PrefixNotUsable when it cannot use it), else it waits until the chat is quiet.
        """
        def tracked(chosen: AuxChoice) -> Awaitable[Any]:
            return self.side_calls.run(chosen.model, lambda: job(chosen)) if yields else job(chosen)

        deadline = None if max_wait_s is None else time.monotonic() + max_wait_s
        choice = await self.choose(aux_model, DEFER, main_model)
        if not choice.runnable:
            if not await self.wait_until_idle(timeout_s=max_wait_s):
                return None
            self.invalidate()
            choice = await self.choose(aux_model, fallback_when_idle, main_model)
            if not choice.runnable:
                return None
        while await self.cache_at_stake(choice.model):
            prefix = await self.chat_prefix(choice.model) if extendable else None
            if prefix is not None:
                try:
                    result = await tracked(AuxChoice(choice.model, dict(prefix.get("options") or {}), "chat prefix", prefix))
                    self._kept_warm_at[choice.model] = time.time()     # the slot holds the chat's prompt again
                    return result
                except PrefixNotUsable as exc:
                    logger.info("Side call as a continuation of the chat not usable (%s): deferred", exc)
            logger.info("Residency: %s holds an active chat's cache, side call deferred until the chat is quiet",
                        choice.model)
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            if not await self.wait_for_chat_quiet(choice.model, timeout_s=remaining):
                return None
            self.invalidate()
            choice = await self.choose(aux_model, fallback_when_idle, main_model)
            if not choice.runnable:
                return None
        return await tracked(choice)
