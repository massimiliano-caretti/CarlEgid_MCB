"""
Verification of the answer of a chat turn, after the agent loop.

Coding turns go through the review & honesty layer (engine/agents/review/) at the verification level of the
turn; complex tasks get one result check with a fix round; heavy effort writes alternative final answers and
a judge picks one (engine/agents/strategy/heavy_mode.py).
"""

from __future__ import annotations

import asyncio
import logging

from engine.agents.chat.request import ChatTurnRequest
from engine.agents.strategy.heavy_mode import HeavyMode
from engine.agents.review.levels import resolve_level
from engine.core import stream_events
from engine.core.i18n import msg
from engine.llm.context.context_builder import estimate_text_tokens

logger = logging.getLogger(__name__)


class TurnVerificationMixin:
    """Verification of the answer (mixin of ChatRunner: the state is set in its __init__)."""

    def _verification_level(self, request: ChatTurnRequest | None, conversation: dict | None) -> str:
        """Coding verification level: project override > the user's choice (request) > settings (review/levels.py)."""
        project = None
        try:
            if conversation and conversation.get("project_id"):
                project = self._services.projects.get(conversation["project_id"])
        except Exception as exc:
            logger.warning("Project of the chat not read for the verification level: %s", exc)
        return resolve_level(getattr(request, "verification", None), project, self._services.settings)

    async def _verify_code_and_fix(self, loop, tool_context, user_text: str, final_text: str, model_name: str, emit,
                                   transcript, request: ChatTurnRequest | None = None, conversation: dict | None = None,
                                   review: bool = True) -> str:
        """
        Coding turn: review & honesty layer (engine/agents/review/): checks and fix rounds at the verification level of
        the turn (review=False: only claim check and card), claim check of the final answer, verification card.
        """
        from engine.agents.review.coordinator import finish_coding_turn

        level = getattr(tool_context, "verification_level", None) or self._verification_level(request, conversation)
        outcome = await finish_coding_turn(
            loop, tool_context, transcript=transcript, user_text=user_text, final_text=final_text,
            model_name=model_name, level=level, emit=emit,
            modified=review and bool(loop.modified_files) and not loop.closed_by_system,
            review_max_seconds=getattr(self._services.settings.agent, "review_max_seconds", None))
        return outcome.final_text

    async def _verify_and_fix(self, loop, user_text: str, final_text: str, model_name: str, emit) -> str:
        """Verifies the result of a complex task; if there are problems the agent has one chance to fix them."""
        from engine.agents.specialists.result_verifier import ResultVerifier

        if loop.closed_by_system:
            return final_text                                # the agent asked the user: no fix round over the question
        await emit(stream_events.status(msg("Checking the result...")))
        verifier = ResultVerifier(self._services.ollama, model_name)
        # Asked at the end of the conversation of the turn: the model's prompt cache is reused, not replaced
        from engine.agents.loop.absence_claims import facts
        report = await verifier.verify(user_text, final_text, loop.tool_log, loop.produced_files, ask=loop.side_query,
                                       facts=lambda text: facts(loop, text))
        if report.ok:
            return final_text
        if not report.verified:                              # no verdict: said as such, never a silent clean result
            logger.warning("Result check: could not verify (%s)", report.reason)
            await emit(stream_events.status(msg("Not verified ({what}): {reason}", what="result check",
                                                reason=report.reason)))
            return final_text
        logger.info("Verification: problems found, the agent fixes them: %s", report.problems)
        await emit(stream_events.status(msg("I found something to fix, correcting it...")))
        loop.add_note(report.as_note())
        return await loop.run()

    async def _heavy_final_answer(self, loop, transcript, model_name: str, final_text: str, emit) -> str:
        """Heavy effort: alternative final answers from the same context + a judge pass (engine/agents/strategy/heavy_mode.py)."""
        settings = self._services.settings.agent
        rate = loop.output_tokens / loop.eval_seconds if loop.eval_seconds > 0 else None
        def save(content: str, thinking: str, model: str, message_id: str) -> dict:
            return transcript.add_assistant(content, thinking, [], model, message_id)

        heavy = HeavyMode(self._services.ollama.chat_stream, model_name, emit, save,
                          requested=getattr(settings, "heavy_candidates", 3),
                          max_seconds=getattr(settings, "heavy_max_seconds", 600), tokens_per_s=rate)
        try:
            options, messages, tools, think = await loop.answer_context(extra_tokens=estimate_text_tokens(final_text) * 4)
            result = await heavy.run(messages, options, tools, think, final_text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                 # heavy mode is an extra: the deep answer already written stays
            logger.warning("Heavy mode failed: %s", exc)
            await emit(stream_events.status(msg("Heavy mode not completed: the answer above stays")))
            return final_text
        return result.text if result else final_text
