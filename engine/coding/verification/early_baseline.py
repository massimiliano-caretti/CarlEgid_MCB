"""
The baseline started at step 1 (agent.verification_early_baseline: off | auto = size class small | on).

The verification session runs the project's tests once before the first edit (the baseline: which tests already
failed, so a failure at the end is told apart as a regression or as pre-existing). It used to start when the model
asked for its first edit, and the model waited for it (coding-turn overhead bench 2026-12-13; 0.3-3.9 s a task in the
2026-12-12 bench). Started in the background just before the first model call, it runs while the model reads and plans:

  start(loop, eligible)   the loop run calls it before loop.run() (a coding turn that may edit; not a quick, plan or
                          read-only turn); only when the session would test the whole suite (an unmeasured suite
                          small enough or one whose measured time fits the baseline budget): when the files about to
                          change choose the tests, the baseline waits for the first edit as before
  settle(session, calls)  before a batch of tool calls: anything but a read-only call waits for it first, so the
                          baseline always sees the project as it was and never runs beside another test run or command
  stop(loop)              after the loop run: a baseline still running (the turn made no edit) is cancelled and stays
                          pending (a fix round's first edit runs it as before)

Never raises: a failure leaves the baseline pending (the first edit runs it as before).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# Calls that only read the project (they may run while the baseline runs)
READ_ONLY_TOOLS = frozenset({"read_file", "search_code", "find_files", "list_directory", "git_diff", "find_tools",
                             "update_todos", "recall_context", "find_symbol", "code_outline", "repo_map"})


def wanted(loop: Any) -> bool:
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        agent = getattr(getattr(loop._services, "settings", None), "agent", None)
        return on_for_size(agent, "verification_early_baseline", getattr(loop._config, "model", None))
    except Exception:
        return False


def start(loop: Any, eligible: bool) -> bool:
    """The baseline started in the background (True) or left to the first edit (False)."""
    session = getattr(loop, "verification", None)
    if not eligible or session is None or not hasattr(session, "start_early_baseline") or not wanted(loop):
        return False
    try:
        started = session.start_early_baseline()
    except Exception as exc:                              # a speed-up: the first edit runs it as before
        logger.warning("Early baseline not started: %s", exc)
        return False
    if started:
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("early_baseline", "baseline started before the first edit (in the background)", problem=False)
    return started


async def settle(session: Any, calls: list[dict]) -> None:
    """Before a batch of tool calls: waits for the early baseline unless every call only reads."""
    if not getattr(session, "early_baseline_running", False):
        return
    if all(str(call.get("name") or "") in READ_ONLY_TOOLS for call in calls):
        return
    await session.settle_early_baseline()


def stop(loop: Any) -> None:
    session = getattr(loop, "verification", None)
    if session is not None and hasattr(session, "stop_early_baseline"):
        try:
            session.stop_early_baseline()
        except Exception as exc:
            logger.debug("Early baseline not stopped: %s", exc)


__all__ = ["READ_ONLY_TOOLS", "settle", "start", "stop", "wanted"]
