"""
A program request answered without running the program (agent.program_request_run_push, a repair: on).

Live 2026-11-25 15:20 (a CarlEgid chat): "voglio un immagine di una montagna innevata falla in python" was answered
with a plan in prose ("userò la libreria PIL e probabilmente requests...") and a script in a code block, but nothing
ran: no image. The person had to ask twice more ("eseguilo e fammi vedere", "mostrami il file png creato").

A final answer of a program turn (AgentConfig.program: a program request or a follow-up of its task, outside coding
mode) is withdrawn ONCE, like the other final rewrites (final_rewrites.py), when:
  - the task asks for a RESULT (program_task.wants_result of its request, or a follow-up that asks to run or show it),
  - no run_python / python_session call was made in the turn, and one of them is offered (or callable by name),
  - the answer is not a question back to the person (a "?" at its end: asking first is allowed).
The note asks to write the script, run it, and answer with what it made; the withdrawn answer goes with it
(agent.rewrite_keeps_draft), so a script already written is reused. Main streamed loop only. Off, or any other
turn: nothing, the prompts byte-identical.
"""

from __future__ import annotations

from typing import Any

SCRIPT_TOOLS = ("run_python", "python_session")
NOTE = ("[System note] The person asked for something a program makes, and no program ran in this turn: describing "
        "it or showing the code is not doing it. Write the script now and RUN it with {tool} (results in outputs/), "
        "fix it if it fails, then answer briefly with what it made.")


def _enabled(loop: Any) -> bool:
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "program_request_run_push", True))


def _script_tool(loop: Any) -> str:
    offered = {**(getattr(loop, "_hidden_tools", None) or {}), **(getattr(loop, "_tools", None) or {})}
    return next((name for name in SCRIPT_TOOLS if name in offered), "")


def note(loop: Any, text: str) -> str:
    """The push of a program turn whose answer ran nothing ("" otherwise: see the module docstring)."""
    config = getattr(loop, "_config", None)
    if not (getattr(config, "program", False) and getattr(config, "stream_to_user", False)) or not _enabled(loop):
        return ""
    if any(name in SCRIPT_TOOLS for name, _ in getattr(loop, "tool_log", None) or []):
        return ""
    if str(text or "").rstrip().endswith(("?", "？")):
        return ""                                       # a question back first: allowed
    from engine.coding.turn.program_task import wants_result

    origin = str(getattr(loop, "program_origin", "") or getattr(loop, "echo_request", "") or "")
    asked = str(getattr(loop, "echo_request", "") or "")
    if not (wants_result(origin) or wants_result(asked)):
        return ""
    tool = _script_tool(loop)
    return NOTE.format(tool=tool) if tool else ""


__all__ = ["NOTE", "note"]
