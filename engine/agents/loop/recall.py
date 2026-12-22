"""
Virtual context of the agentic loop (mixin of AgentLoop, engine/agents/virtual_context): the recall_context
tool offered or hidden at the first request of the turn, the archive indicator and the automatic recall at
step boundaries (appended as a step note); the context ring's estimate before every call (_context_usage).
"""

from __future__ import annotations

import json
import logging

from engine.agents.chat import context_usage
from engine.agents.prompts.prompts import PromptParts, without_summary
from engine.llm.context.context_builder import reply_reserve

logger = logging.getLogger(__name__)



class RecallMixin:
    """Virtual context of the turn (state in AgentLoop.__init__)."""

    # ------------------------------------------------------------------ #
    # Virtual context (engine/agents/virtual_context)
    # ------------------------------------------------------------------ #

    def _virtual_context(self):
        if getattr(self._transcript, "recall_snapshot", None) is None:
            return None                                  # sub-agents (ephemeral transcripts): no session archive
        try:
            from engine.agents import virtual_context
            return virtual_context.of(self._services)
        except Exception as exc:
            logger.debug("Virtual context not available: %s", exc)
            return None

    def _offer_recall_tool(self, parts: PromptParts) -> None:
        """
        recall_context is decided at the first request of the turn (the tool list never changes mid-turn): offered
        when its definition is cheap compared with the history budget; on a tiny context it stays callable by name
        (the placeholders name it) without spending its definition at every request. The budget is the window's
        without the summary of the folded part: counted as fixed prompt, the more of the chat was folded (the more
        there is to recall) the likelier the tool was hidden (a decisions record after the summary hid it on 8k).
        """
        from engine.agents.virtual_context import RECALL_TOOL, RECALL_TOOL_MAX_SHARE
        if RECALL_TOOL in self._tools or not self._config.model.has_tools or self._virtual_context() is None \
                or RECALL_TOOL in getattr(self, "withheld_tools", ()):     # a desktop request: desk_turn.py
            return
        if self._config.lean:
            # a lean coding turn offers LEAN_TOOLS only (harness_profile): the code is read again with read_file
            # (2026-11-23, lean-9b: the L arm was invalid, "a lean turn was offered full-harness tools: recall_context")
            return
        tool = self._services.tools.get(RECALL_TOOL) if getattr(self._services, "tools", None) else None
        if tool is None:
            return
        model = self._config.model
        builder = self._services.context_builder
        reply = getattr(self, "_reply_tokens", None)
        reply = reply() if callable(reply) else None
        fixed = without_summary(parts.stable)
        try:                                          # same reply reserve as the steps of the turn
            budget = builder.history_budget(model, fixed, builder.context_window(model), reply_tokens=reply)
        except TypeError:
            budget = builder.history_budget(model, fixed, builder.context_window(model))
        budget -= self._tools_tokens()
        cost = len(json.dumps(tool.schema(), ensure_ascii=False)) // 3
        if cost <= RECALL_TOOL_MAX_SHARE * budget:
            self._tools[RECALL_TOOL] = tool
            self._ctx.active_tools = list(self._tools)
        else:
            self._hidden_tools[RECALL_TOOL] = tool

    def _archive_indicator(self) -> dict:
        vc = self._virtual_context()
        return vc.indicator(self._ctx.conversation_id) if vc is not None else {}

    def _context_usage(self, messages: list[dict], options: dict) -> dict:
        """
        The context_usage event before a call of the main model (the context ring and its panel): `used` is the
        request's estimate, `breakdown` the same estimate by part (context_usage.parts_of: the parts add up to
        `used`), `reserve` the room kept for the answer (the window's history budget leaves it free: past it the
        older part of the chat is summarised), plus the model and the virtual context's archive.
        """
        parts = context_usage.parts_of(messages, self._tools_tokens())
        num_ctx = int(options.get("num_ctx") or 0)
        return {"used": sum(parts.values()), "window": self.ring_window or num_ctx, "breakdown": parts,
                "model": self._config.model.name, "reserve": reply_reserve(num_ctx, self._reply_tokens()) if num_ctx else 0,
                **self._archive_indicator()}

    async def _auto_recall(self, parts: PromptParts, options: dict, reserved_tokens: int) -> None:
        """
        Step boundary: what the latest content refers to and the window no longer shows is looked up in the session
        archive; the best chunks are APPENDED as a step note after a tool result, or at the turn's start placed
        before the person's message (at that point a new message anyway). Never raises.
        """
        quiet = getattr(self._config, "coding", False) and self._agent_setting("coding_quiet_notes", False)
        if self._config.lean or quiet:                   # no automatic recall notes: the code can be read again
            return
        vc = self._virtual_context()
        if vc is None or self._recall_notes >= vc.config.auto_recall_max_per_turn:
            return
        try:
            from engine.agents.virtual_context import RECALL_TOOL
            snapshot = self._transcript.recall_snapshot(self._config.model)
            if snapshot is None:
                return
            window_text, last_request = snapshot
            first, self._recall_started = not self._recall_started, True
            recent = [output for (name, _), output in zip(self.tool_log[self._recall_seen:], self.tool_outputs[self._recall_seen:])
                      if name != RECALL_TOOL]
            self._recall_seen = len(self.tool_outputs)
            if first:
                recent.insert(0, last_request)
            if self._last_answer_text:
                recent.append(self._last_answer_text)
            budget = self._services.context_builder.history_budget(self._config.model, parts.stable,
                                                                   options.get("num_ctx")) - reserved_tokens
            note = await vc.auto_recall(self._ctx.conversation_id, "\n".join(recent), window_text,
                                        int(budget * vc.config.auto_recall_share), turn_start=first)
        except Exception as exc:
            logger.warning("Automatic recall skipped: %s", exc)
            return
        if note:
            self._recall_notes += 1
            self._trace.event("auto_recall", f"{len(note)} characters recalled", problem=False)
            # at the turn's start the recalled items go BEFORE the person's message: appended after it, a small
            # model answered the old items instead of the request (live 2026-10-27: an old message of its own answered
            # in place of "make me a statue as an STL file")
            # Never after it: with nowhere to go before it, the note is left out (the model has recall_context)
            if first:
                before = getattr(self._transcript, "add_step_note_before_request", None)
                if before is not None:
                    before(note)
            else:
                self.add_note(note)
