"""
The "ultra" effort (agent.ultra_effort, off by default): a request the effort estimate (or the person) calls deep or
heavy is planned and fanned out to background sub-agents, then synthesised, like Claude Code's ultra reviews.

When it applies (the main agent of the owner's turn with access to the computer, effort deep / heavy, not a plan /
read-only turn, delegate_task among the turn's tools, a sub-agent cannot start background runs anyway) the turn gets
ONE step note at its start (appended: the prompt-cache contract holds): plan the independent sub-tasks, start each
with delegate_task(background=true) on an explorer (reading, research) or a coder (changes), answer at once with what
runs, and write the synthesis when their reports arrive (step notes during a turn, or the wake of the idle chat). The
background machinery queues the runs on one GPU (agent.background_agents_max, the residency policy). Off, or any
condition missing: nothing is added and the turn is byte-identical.
"""

from __future__ import annotations

from typing import Any

DEEP_EFFORTS = ("deep", "heavy")
DELEGATE_TOOL = "delegate_task"
NOTE = ("[Ultra effort] This request is large: fan it out. 1) Split it into the independent sub-tasks (at most {most}) "
        "that do not need each other's results. 2) Start each one now with delegate_task(agent='explorer' for "
        "reading, searching or research, agent='coder' for changes to files, task=a self-contained brief, "
        "background=true). 3) Answer the user in a few lines: the sub-tasks started and what each one checks. 4) When "
        "their reports arrive, write ONE synthesis that combines them (agreements, conflicts, what is left). Do the "
        "work yourself only when the request turns out to have a single part.")


def applies(settings: Any, context: Any, effort: str, tools: list[str], plan_turn: bool = False) -> bool:
    agent = getattr(settings, "agent", None)
    return (getattr(agent, "ultra_effort", False) is True and effort in DEEP_EFFORTS and not plan_turn
            and DELEGATE_TOOL in tools and not getattr(context, "restricted", False)
            and getattr(context, "computer_access", False) and not getattr(context, "delegation_depth", 0)
            and not getattr(context, "plan_mode", False))


def note_for(settings: Any, context: Any, effort: str, tools: list[str], plan_turn: bool = False) -> str:
    """The step note of an ultra turn ("" = the turn is unchanged)."""
    if not applies(settings, context, effort, tools, plan_turn):
        return ""
    limit = max(1, int(getattr(getattr(settings, "agent", None), "background_agents_max", 2) or 1))
    return NOTE.format(most=max(2, limit * 2))
