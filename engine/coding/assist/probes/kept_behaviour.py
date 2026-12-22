"""
agent.kept_behaviour_check (off | auto = small models | on; OFF until a GPU run): when the request asks to keep the
results (a speed-up or a refactor "without changing the results / the order / the errors"), the end-of-turn runtime
probes also feed record-shaped inputs (records.py) and a behaviour change between the version before the turn and the
current one becomes a check the model must answer before the final answer, like a crash on typed inputs. Otherwise
behaviour changes stay information (a bug fix changes behaviour on purpose).

Night trial 2026-12-20, v2/15 ("make them fast ... without changing their signatures, their results or the order"):
the rewrite emitted a pair twice when both keys matched; the probes ran on dicts without the fields the code reads,
found nothing, and the turn was delivered as done (a hidden-test regression). No model call is added: the probes ran
anyway; one fix round (the existing gate rounds) is the cost when a change is found.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

logger = logging.getLogger(__name__)

KEPT_NOTE = ("The request asks to keep the results, but these inputs give other results than the code before this "
             "turn (old -> new). Fix the code so they match again, or say in the answer why the old result was wrong:")


def keeps_behaviour(text: str) -> bool:
    """A speed-up or a refactor that keeps the results, and no bug report: a fix "without changing the public API"
    changes behaviour on purpose (v2/03), so it never counts."""
    from engine.agents.modes.debug_mode import is_bug_task
    from engine.coding.verification.acceptance import BEHAVIOUR_KEPT, REFACTOR_REQUEST
    return bool(REFACTOR_REQUEST.search(text) and BEHAVIOUR_KEPT.search(text)) and not is_bug_task(text)


def active(loop: Any) -> bool:
    """The setting is on for the turn's model and the request asks to keep the behaviour. Never raises."""
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
        if not on_for_size(agent, "kept_behaviour_check", getattr(getattr(loop, "_config", None), "model", None),
                           default="off"):
            return False
        return keeps_behaviour(str(getattr(loop, "_request_text", "") or ""))
    except Exception as exc:                              # a help: the probes as before
        logger.debug("kept_behaviour_check not evaluated: %s", exc)
        return False


def probe_kwargs(loop: Any, kwargs: dict) -> dict:
    """probe_changes' keyword arguments with the record inputs added when active (kwargs unchanged otherwise)."""
    if not active(loop):
        return kwargs
    from engine.coding.assist.probes.runner import ProbeOptions
    options = kwargs.get("options")
    if options is None:
        agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
        options = ProbeOptions.from_settings(agent) if agent is not None else ProbeOptions()
    return {**kwargs, "options": replace(options, record_inputs=True)}


def split(loop: Any, report: Any) -> tuple[list[str], list[str]]:
    """(blocking notes, information notes) of the probes' report: crashes on typed inputs block, as before; behaviour
    changes block too when the request keeps the behaviour and the setting is on."""
    if not report.findings:
        return [], []
    from engine.coding.assist.probes.report import BEHAVIOUR_CHANGE
    changes = [f for f in report.findings if f.kind == BEHAVIOUR_CHANGE]
    if changes and active(loop):
        loop._trace.event("kept_behaviour", f"{len(changes)} behaviour change(s) where the request keeps the results",
                          problem=False)
        return [KEPT_NOTE + "\n" + report.note()], []
    return ([report.note()], []) if report.confident_warnings else ([], [report.note()])
