"""
Text SEARCH/REPLACE edit blocks as an edit channel of the agent loop (agent.text_edit_blocks).

A JSON tool-call argument makes a small model escape multi-line code ("\\n", "\\"", backslashes), and that is where
its edits break; a text block needs no escaping (Aider's edit format, CarlEgid's own Agentless sampling). When the
answer of a step carries no native tool call, the loop's text recoveries (tool_call_repair.parse_text_tool_calls) run
first; then, for the models the setting covers, the fenced edit blocks of the remaining text
(tool_call_repair.parse_edit_blocks) become ordinary edit_file / multi_edit calls: permissions, read-before-edit, the
syntax guard, the restore point, the diagnostics and the edit statistics all see a normal call. Telemetry: outcome
text_format, detail edit_block.

Setting: off (recogniser disabled, the sticky edit note unchanged) | auto (size class small, or a measured edit_file
failure share of at least HIGH_FAILURE: edit_format.text_edit_blocks_wanted) | on. Decided once per turn and model.
The prompts of the turn are unchanged by the recogniser; the one sentence that shows the form travels with the edit
format's sticky note (engine/coding/assist/edit_format.py), decided once per chat.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def wanted(loop) -> bool:
    """agent.text_edit_blocks for this turn's model (cached on the loop; the model can change by escalation)."""
    name = str(getattr(loop._config.model, "name", "") or "")
    cached = loop.__dict__.get("_edit_blocks_wanted")
    if cached is not None and cached[0] == name:
        return cached[1]
    decision = False
    try:
        from engine.agents.strategy.strategy_overrides import agent_of
        from engine.coding.assist.edit_format import stats_for, text_edit_blocks_wanted
        from engine.coding.assist.model_profile import profile_of

        agent = agent_of(loop._services.settings)
        decision = text_edit_blocks_wanted(profile_of(loop._config.model, agent), stats_for(loop._services), agent)
    except Exception as exc:                               # a help: the answer is read as without it
        logger.debug("Text edit blocks: setting not read (%s)", exc)
    loop.__dict__["_edit_blocks_wanted"] = (name, decision)
    return decision


def recover(loop, turn, text_formats: list[str]) -> None:
    """
    The edit blocks of the step's text appended to turn.tool_calls as edit_file / multi_edit calls (the text keeps
    only the narration); text_formats gets one `edit_block` entry per call for the telemetry. Nothing when the setting
    does not cover the model or the text has no well-formed block.
    """
    if not turn.content or not wanted(loop):
        return
    from engine.agents.loop.tool_call_repair import TEXT_EDIT_BLOCK, parse_edit_blocks
    from engine.core.ids import new_id

    calls, cleaned = parse_edit_blocks(turn.content, set(loop._tools))
    if not calls:
        return
    logger.info("Recovered %d edit block(s) written as text: %s", len(calls), [call["name"] for call in calls])
    turn.tool_calls += [{"id": new_id(), **call} for call in calls]
    text_formats.extend([TEXT_EDIT_BLOCK] * len(calls))
    turn.content = cleaned
