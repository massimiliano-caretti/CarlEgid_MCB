"""
A time ceiling for one tool call of a turn (L6.1b, owner 2026-11-12): a tool with no time limit of its own that hangs
(a stuck read, a server that never answers) held the turn until the user pressed Stop. Past the ceiling the call is
stopped and the model reads that it timed out, so it can retry smaller or take another way.

  bounded(loop, tool, call)    the tool's result, or a "timed out" failure past the ceiling
  ceiling_for(tool, arguments, agent)    the seconds for this call (None = no ceiling)

Never cut (they bound themselves or are long by nature): LONG_BY_NATURE (code and shells with their own timeout,
sub-agents, generators, training, builds, benches, installs, downloads, watchers) (a tool that should join it: add its name there).
A call that asks for a longer time itself (timeout / timeout_s / max_seconds / seconds) gets that plus a margin.
What the trace of 2026-11-11/12 measured (79 chats, 817 calls): outside that list no call took over 121 s.
A turn with a time budget from its caller (engine/agents/strategy/turn_deadline.py): no call, the long ones included,
goes past the turn's last moment; the ones with a limit of their own stop before it (turn_deadline.limit).
agent.tool_call_ceiling_s (default 600; 0 = off). A tool running in a thread cannot be interrupted: its processes are
killed by the ProcessScope around the call, its thread is left to end by itself.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from engine.core.temporary_scope import running_tool
from engine.sandbox.core.run_cards import attach_card, cards_on, collecting
from engine.tools.framework.temporary_refusal import with_notes
from engine.tools.framework.base import ERROR_EXECUTION, ToolResult

logger = logging.getLogger(__name__)

DEFAULT_CEILING_S = 600.0
MARGIN_S = 30.0                                   # past a time the call asked for itself
TIME_ARGUMENTS = ("timeout", "timeout_s", "max_seconds", "seconds")
LONG_BY_NATURE = frozenset({
    # code, shells and sessions (each with its own timeout)
    "run_shell", "shell_session", "run_python", "python_session", "julia_session", "octave_run", "social_run_r",
    "run_helper", "python_dev", "trace_execution", "mutation_test", "browser",
    # sub-agents, workflows, skills
    "delegate_task", "delegate_parallel", "team_task", "teams", "arena", "run_workflow", "run_skill",
    # generators and media work
    "generate_video", "extend_video", "generate_music", "add_audio_to_video", "analyze_video", "transcribe_audio",
    "music_create", "music_audio", "text_to_audio", "speak_with_voice", "upscale_image", "graphics_batch",
    "ocr_document", "separate_audio",
    # training, builds, benches
    "ml_train", "finetune_run", "carlegid_train_lora", "elx_bench", "elx_build", "academic_build", "compile_latex",
    # installs, downloads, syncs, scans
    "install_package", "download_file", "git_clone", "garmin_connect_sync", "sec_netscan", "ha_backup",
    # waiting is the point
    "wait_for", "camera_watch", "travel_watch",
})


def ceiling_for(tool: Any, arguments: Any, agent: Any) -> float | None:
    limit = float(getattr(agent, "tool_call_ceiling_s", DEFAULT_CEILING_S) or 0)
    name = str(getattr(tool, "name", "") or "")
    if limit <= 0 or name in LONG_BY_NATURE:
        return None
    asked = 0.0
    if isinstance(arguments, dict):
        for key in TIME_ARGUMENTS:
            value = arguments.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                asked = max(asked, float(value))
    return max(limit, asked + MARGIN_S) if asked else limit


async def bounded(loop: Any, tool: Any, call: dict) -> ToolResult:
    settings = getattr(getattr(loop, "_services", None), "settings", None)
    seconds = ceiling_for(tool, call.get("arguments"), getattr(settings, "agent", None))
    from engine.agents.strategy import turn_deadline
    turn_time = turn_deadline.tool_seconds(loop)         # None: no time budget from the caller
    by_turn = turn_time is not None and (seconds is None or turn_time < seconds)
    seconds = turn_time if by_turn else seconds
    # a temporary chat: its refused writes fail the tool; `runs`: the sandboxes of its commands (the tool card's,
    # while sandbox.session_container is on)
    with running_tool(tool.name) as notes, collecting(cards_on(settings)) as runs:
        if seconds is None:
            return attach_card(with_notes(await tool.run(call["arguments"], loop._ctx), notes), runs)
        run = asyncio.ensure_future(tool.run(call["arguments"], loop._ctx))    # its context shares `notes`, `runs`
    try:
        return attach_card(with_notes(await asyncio.wait_for(run, timeout=seconds), notes), runs)
    except asyncio.TimeoutError:
        if by_turn:
            logger.warning("Tool %s stopped at the time limit of the turn (%.0f s)", tool.name, seconds)
            return ToolResult.failure(f"{tool.name} {turn_deadline.NOT_FINISHED} (stopped after {seconds:.0f} s).",
                                      ERROR_EXECUTION)
        logger.warning("Tool %s stopped at its %.0f s ceiling (agent.tool_call_ceiling_s)", tool.name, seconds)
        return ToolResult.failure(
            f"timed out: {tool.name} was still running after {seconds:.0f} s and was stopped (the ceiling of one "
            "call, agent.tool_call_ceiling_s). Try a smaller step, other arguments or another way; do not repeat "
            "the same call unchanged.", ERROR_EXECUTION)


__all__ = ["DEFAULT_CEILING_S", "LONG_BY_NATURE", "ceiling_for", "bounded"]
