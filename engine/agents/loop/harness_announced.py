"""
An announced tool step that was never made: CarlEgid makes it.

Found live (chat 00000000, 2026-10-24, qwen3.5:4b, fast effort): asked about today's weather with `weather` offered,
the answer was "Attivo ora le ricerche per ottenere dati meteorologici ..." and called nothing; the reminder
(common.ANNOUNCED_NUDGE) asked for the tool call and the model wrote an invented weather table instead, then a
second, different one when the owner corrected the day. A small model that ignores one reminder ignores the next.

So, before the reminder: when the turn can tell WHICH tool the step means and the call needs no choice of the model,
CarlEgid calls it itself at the next step (loop.harness_call, run by harness_delegation.run_call through the loop's
normal tool path: permissions, trace, result in the transcript), then one note asks for the answer from its result:
  - the tool: the first keyword match (tool_selector.keyword_tool_names) of the person's request, then of the
    announced sentence, that is offered to the turn and declares Tool.harness_arguments (weather: the user's place;
    hardware_sensors, locate_me: no argument);
  - else, with web_search offered, the search of harness_search.py (the request as the query);
  - else the reminder as before.
At most once per turn (the loop's _nudge_used flag, shared with the reminder).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.core.i18n import mark

logger = logging.getLogger(__name__)
# A position written in the request (a location shared on Telegram / the PWA: its card gives latitude and longitude;
# found by the channel test of 2026-10-25, where CarlEgid called locate_me for it)
SHARED_LOCATION = "[Location shared by the user:"
COORDINATES = re.compile(r"-?\d{1,2}\.\d{2,}\s*[,;/ ]\s*-?\d{1,3}\.\d{2,}")

STATUS = mark("CarlEgid runs {tool}")
NOTE = (
    "[System note] Your answer announced a step (\"{step}\") but called no tool, so CarlEgid ran {tool} itself (the "
    "call above). Answer the person from its result only. If it failed, say so and give its error: never write values "
    "that no tool returned."
)


def _offered(loop: Any) -> dict:
    return {**(getattr(loop, "_hidden_tools", {}) or {}), **(getattr(loop, "_tools", {}) or {})}


def request_of(loop: Any) -> str:
    """The person's request of the turn, without its timestamp."""
    from engine.agents.loop.harness_search import STAMP
    from engine.memory.correction_learner import clean_user_text

    # never a channel's note: its words are the engine's, not a request (2026-11-02, a note's words chose a tool)
    return clean_user_text(STAMP.sub("", str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "")
                                              or "")))


def tool_for(loop: Any, step: str) -> tuple[str, dict] | None:
    """(tool, arguments) CarlEgid can call for the announced step, None when the turn cannot tell."""
    from engine.agents.tool_choice.tool_selector import keyword_tool_names

    offered = _offered(loop)
    for text in (request_of(loop), step):
        for name in keyword_tool_names(text.lower()):
            arguments = getattr(offered.get(name), "harness_arguments", None)
            if arguments is not None:
                return name, dict(arguments)
    return None


REQUESTED_NOTE = (
    "[System note] The person asked for something {tool} reads, and no call of it was made, so CarlEgid ran {tool} "
    "itself (the call above). Answer the person from its result only. If it failed, say so and give its error: never "
    "write values that no tool returned, and never give a reason of your own for not reading it."
)


def _location_shared(loop: Any) -> bool:
    """The person's latest message carries a shared location (context_builder: "[Location shared by the user: ...")."""
    messages = (getattr(loop, "_last_request", None) or ([],))[0] or []
    latest = next((m for m in reversed(messages) if isinstance(m, dict) and m.get("role") == "user"), None)
    return latest is not None and SHARED_LOCATION in str(latest.get("content") or "")


def requested(loop: Any) -> tuple[str, dict] | None:
    """The request's own tool CarlEgid can call (weather, hardware_sensors, locate_me) when the turn never called it."""
    from engine.agents.tool_choice.tool_selector import keyword_tool_names

    called = {str(name) for name, _ in getattr(loop, "tool_log", []) or []}
    offered = _offered(loop)
    request = request_of(loop)
    for name in keyword_tool_names(request.lower()):
        if name == "locate_me" and (COORDINATES.search(request) or _location_shared(loop)):
            continue                                   # a shared location IS the place: never the computer's IP one
        arguments = getattr(offered.get(name), "harness_arguments", None)
        if arguments is not None:
            return None if name in called else (name, dict(arguments))
    return None


def schedule_requested(loop: Any) -> str:
    """Live 2026-10-24: asked the weather, the answer said a hot CPU kept it from reading it. CarlEgid reads it."""
    from engine.core.ids import new_id

    if getattr(loop, "harness_call", None) is not None or getattr(getattr(loop, "_config", None), "coding", False):
        return ""
    found = requested(loop)
    if found is None:
        return ""
    name, arguments = found
    loop.harness_call = {"id": new_id(), "name": name, "arguments": arguments}
    loop.harness_note = REQUESTED_NOTE.format(tool=name)
    logger.info("The request asked for %s and the answer never called it: CarlEgid calls it", name)
    loop._trace.event("harness_announced", f"CarlEgid runs {name} (asked, never called)", problem=True)
    return name


def schedule(loop: Any, step: str) -> str:
    """Schedules the call for the next step; the tool's name ("" = nothing scheduled: use the reminder)."""
    from engine.agents.loop import harness_search
    from engine.core.ids import new_id

    if getattr(loop, "harness_call", None) is not None or getattr(getattr(loop, "_config", None), "coding", False):
        return ""
    found = tool_for(loop, step)
    if found is None:
        if harness_search.TOOL in _offered(loop) and not harness_search.search_tools_ran(loop):
            return harness_search.TOOL if harness_search.schedule_for(loop, [step]) else ""
        return ""
    name, arguments = found
    loop.harness_call = {"id": new_id(), "name": name, "arguments": arguments}
    loop.harness_note = NOTE.format(step=step.replace('"', "'"), tool=name)
    logger.info("Announced step never made: CarlEgid calls %s itself", name)
    loop._trace.event("harness_announced", f"CarlEgid runs {name}", problem=True)
    return name


__all__ = ["NOTE", "REQUESTED_NOTE", "STATUS", "requested", "schedule", "schedule_requested", "tool_for"]
