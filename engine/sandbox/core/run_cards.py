"""
Which sandbox ran a tool's commands, for its tool card: run_sandboxed notes every run (note_run) while a tool call
collects them (collecting(), around the model's tool call in engine/agents/loop/call_ceiling.py), and the call's
result gets one "sandbox" card (attach_card): bubblewrap, a container (its runtime, image, and whether it is the
session container), limits only, host or refused, with the network and, when the session container was not used,
why. The card is a file-less attachment (saved with the tool message: shown again when the chat is reloaded); the web
interface draws it as a badge on the tool's own card (interface/js/components/sandbox_badge.js).
"""

from __future__ import annotations

import contextlib
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterator

from engine.sandbox.core.profiles import PROFILE_HOST, PROFILE_OFF

CARD_KIND = "sandbox"
MAX_RUNS = 4
_RUNS: ContextVar[list | None] = ContextVar("carlegid_sandbox_runs", default=None)


def summary(plan: Any) -> dict[str, Any]:
    """One run's sandbox, in the words of the card."""
    session = getattr(plan, "session", None)
    described = session.describe() if session is not None else {}
    engine, profile = getattr(plan, "container_engine", ""), getattr(plan, "profile", "")
    if described.get("kind") == "container":
        kind = "container"
    elif getattr(plan, "refusal", ""):
        kind = "refused"
    elif engine:
        kind = "container"
        described = {"runtime": Path(engine).name, "image": getattr(plan, "container_image", ""), "session": False,
                     **described}
    elif profile == PROFILE_HOST:
        kind = "host"
    elif profile == PROFILE_OFF:
        kind = "off"
    else:
        kind = "bubblewrap" if getattr(plan, "isolated", False) else "limits"
    return {**described, "kind": kind, "network": getattr(plan, "network_label", "")}


def note_run(plan: Any) -> None:
    runs = _RUNS.get()
    if runs is None:
        return
    entry = summary(plan)
    if entry not in runs:
        runs.append(entry)


def cards_on(settings: Any) -> bool:
    """The card is shown while sandbox.session_container is on (off: the tool results stay as they were)."""
    return bool(getattr(getattr(settings, "sandbox", None), "session_container", False))


@contextlib.contextmanager
def collecting(on: bool = True) -> Iterator[list[dict[str, Any]]]:
    """Around one tool call: the sandboxes its runs used (a task it starts shares the list); off: none collected."""
    runs: list[dict[str, Any]] = []
    if not on:
        yield runs
        return
    token = _RUNS.set(runs)
    try:
        yield runs
    finally:
        _RUNS.reset(token)


def attach_card(result: Any, runs: list[dict[str, Any]]) -> Any:
    """The call's result with its sandbox card (unchanged when nothing ran in a sandbox)."""
    if not runs or result is None or not hasattr(result, "cards"):
        return result
    from engine.core.ids import new_id

    card = {"id": new_id(), "kind": CARD_KIND, "runs": runs[-MAX_RUNS:]}
    result.cards = [*(result.cards or []), card]
    return result


__all__ = ["CARD_KIND", "attach_card", "cards_on", "collecting", "note_run", "summary"]
