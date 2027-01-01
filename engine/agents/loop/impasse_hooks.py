"""
The impasse rule in the agent loop (agent.impasse_rule; the rule: engine/agents/strategy/impasse.py, R20.13 / I212).

  create(loop)                     at the start of a turn: an ImpasseLog when the setting is on, a LeanWatch in a
                                   lean-mode turn (engine/agents/loop/lean_mode.py), else None (off = the rule's module
                                   is never imported and the loop does nothing more than a None check)
  observe(loop, call, result, d)   after every tool call: failed commands, red test runs, rejected and undone edits
  after_step(loop)                 at the end of a step: the impasse note (appended after the last message, like every
                                   step note: the cached prefix is untouched), or the text that ends the turn with a
                                   question to the user
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def enabled(settings) -> bool:
    return getattr(getattr(settings, "agent", None), "impasse_rule", False) is True


def create(loop):
    if getattr(getattr(loop, "_config", None), "lean_mode", False):       # agent.coding_lean_mode: the rule and more
        from engine.agents.loop.lean_watch import LeanWatch
        loop.lean_watch = LeanWatch()
        return loop.lean_watch
    if not enabled(getattr(getattr(loop, "_services", None), "settings", None)):
        return None
    from engine.agents.strategy.impasse import ImpasseLog
    return ImpasseLog()


def observe(loop, call: dict, result, denied: bool) -> None:
    rule = getattr(loop, "impasse", None)
    if rule is None:
        return
    try:
        rule.observe(call, result, denied)
    except Exception as exc:                              # a help: never a reason to fail the call
        logger.debug("Impasse rule: call not recorded: %s", exc)


async def after_step(loop) -> str:
    """The step's impasse decision: "" = go on (a note may have been added), else the text that ends the turn."""
    rule = getattr(loop, "impasse", None)
    if rule is None:
        return ""
    recorder = getattr(loop, "task_recorder", None)
    if rule.stop_text:
        logger.info("Impasse: the repeated attempt came back after the note, asking the user")
        loop._trace.event("impasse_stop", rule.stop_text.split("\n\n")[1][:160])
        if recorder is not None:
            recorder.decision("strategy_stop", "impasse: the same attempt failed again after the note")
        return rule.stop_text
    note = rule.take_note()
    if note:
        logger.info("Impasse %d: %s", rule.impasses, note[:160])
        loop._trace.event("impasse", note[:160], problem=False)
        if recorder is not None:
            recorder.decision("strategy_reset", note[:600])
        loop.add_note(note)
        from engine.core.i18n import msg
        await loop._ctx.status(msg("Changing strategy: the same problem keeps coming back"))
    return ""
