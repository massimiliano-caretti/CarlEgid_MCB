"""
Speculation per turn kind (INF-6, llamacpp.speculation_per_turn; off by default = the start's speculation as before).

Measured (the inference-speed study of 25 November 2026, TODO_LIST.md INF-6): prompt-lookup n-gram speculation (ngram-mod)
accepted 1.6-11% of its drafts on free chat, while prompt lookup is cited up to ~2x on edit / quote-the-context
tasks. So n-grams only where the answer repeats the prompt: code-edit and quoting turns (engine/llm/context/
request_kind.py), never on free chat.

Per start, not per request: llama-server b12359 parses no speculative field in /completion or /v1/chat/completions
(no `speculative.*` / `n_draft` key in its request parser; checked on the binary 2026-11-26), only --spec-type at
start. So:
  - the kind of the request that STARTS the server picks its n-gram mode; a restart the server needs anyway (a
    larger context, another model) picks again from its own request's kind;
  - never a restart for the mode: a start costs the model load plus a cold re-read of the prompt (tens of seconds,
    60 s measured for 17-35k tokens) against a few seconds n-grams may save on one answer; the idle timeout
    (llamacpp.idle_timeout_s) ends the server between sessions, so the next session's first turn chooses;
  - a model's own draft (MTP / EAGLE / llamacpp.draft_model) is kept whatever the kind: only n-gram args change;
  - every answered request records its acceptance and speed per kind and mode (engine/llm/speeds/speculation.py),
    the mismatches (an edit on a server started for chat) included: the cost of never restarting, measured.
"""

from __future__ import annotations

import asyncio

from engine.llm.backends.llamacpp.common import logger
from engine.llm.context import request_kind

NGRAM_KINDS = frozenset({request_kind.EDIT, request_kind.QUOTE})
NONE = "none"


def mode_of(args: list[str]) -> str:
    """What a start's speculation args run: a --spec-type value, "draft" (a draft model alone) or "none"."""
    if "--spec-type" in args[:-1]:
        return args[args.index("--spec-type") + 1]
    return "draft" if "--model-draft" in args else NONE


def is_ngram(args: list[str]) -> bool:
    """Prompt-lookup only (no draft model): the one kind of speculation this choice may switch off."""
    return mode_of(args).startswith("ngram") and "--model-draft" not in args


def for_kind(args: list[str], kind: str | None) -> list[str]:
    """The start's speculation args for the kind of its request: n-grams only on edit / quote, a draft never changed."""
    if not is_ngram(args) or kind in NGRAM_KINDS:
        return list(args)
    return []


class SpeculationKindMixin:
    """Needs _settings, _server and _data_dir of the backend."""

    def _per_turn_on(self) -> bool:
        return bool(getattr(self._settings, "speculation_per_turn", False))

    def _speculation_for_turn(self, args: list[str]) -> tuple[list[str], str | None]:
        """(args of this start, the request kind that chose them); off = the args unchanged."""
        if not self._per_turn_on():
            return args, None
        kind = request_kind.current()
        chosen = for_kind(args, kind)
        if chosen != args:
            logger.info("llama-server started for a %s turn: n-gram speculation off until its next start",
                        kind or "non-turn")
        elif is_ngram(args):
            logger.info("llama-server started for a %s turn: %s speculation on until its next start", kind,
                        mode_of(args))
        return chosen, kind

    def _mark_speculation(self, server, args: list[str], kind: str | None, machine: str) -> None:
        server.speculation, server.speculation_kind, server.speed_machine = mode_of(args), kind, machine

    async def _speculation_observe(self, model: str, timings: dict | None) -> None:
        """One answered request: its draft acceptance and speed under its kind and the server's mode (never raises)."""
        server = self._server
        if not self._per_turn_on() or server is None or not timings:
            return
        try:
            from engine.llm.speeds.speculation import stats_at

            stats = stats_at(self._data_dir)
            await asyncio.to_thread(stats.record, model, getattr(server, "speed_machine", ""),
                                    request_kind.current(), getattr(server, "speculation", NONE), dict(timings))
        except Exception as exc:                      # a measurement: never a reason to fail the answer
            logger.debug("Speculation speeds not recorded: %s", exc)

    def speculation_state(self) -> dict:
        """Settings > Models: the switch, the running server's mode and the kind that chose it."""
        server = self._server
        return {"per_turn": self._per_turn_on(),
                "running": getattr(server, "speculation", None) if server is not None else None,
                "chosen_by": getattr(server, "speculation_kind", None) if server is not None else None}
