"""
A deep research the user asked for explicitly, with a plan to review (UNS-14): ChatTurnRequest.research.

The chat runner calls run_if_requested() once its turn slot is taken (the research uses the GPU like any turn):

  step "plan"   "/research <question>" in the composer (or the card's "Plan again"): the user message is saved, the
                model plans the searches, and the answer is the plan card (research_plan_card.js) with the searches,
                the depth and the sites. Nothing is searched yet.
  step "run"    the card's "Run as it is" or "Run this plan": the plan as the user left it (searches edited,
                reordered, removed or added; sites) runs with no planning call, inside the sites, and the answer is the
                cited report with its Markdown, Word and trace files. The card it came from is marked as run.

No model chooses anything here: the request says what runs. research None (every request that does not carry it): this
module does nothing and the turn runs as before. A regeneration, an edit or a resume is a normal turn.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from engine.agents.specialists import research_plan
from engine.agents.specialists.deep_research import depth_for
from engine.core import stream_events
from engine.core.i18n import msg

logger = logging.getLogger(__name__)


def _context(runner, request, conversation_id: str, emit):
    from engine.tools.framework.base import ToolContext

    services = runner._services
    name = request.model if request.model and request.model != "auto" else services.settings.ollama.default_model
    context = ToolContext(conversation_id=conversation_id, model_name=name, services=services, emit=emit,
                          computer_access=False, user_id=request.user_id, restricted=request.restricted,
                          interactive=True)
    context.language = request.language or ""
    context.effort = request.effort or "normal"
    context.learn = not (request.temporary or request.freeze_memory)
    return context


async def run_if_requested(runner, request, conversation: dict, emit) -> bool:
    """Runs the turn as a research step when the request carries one; False = the normal turn (nothing was saved)."""
    research = getattr(request, "research", None)
    if not research or request.regenerate or request.edit_message_id or request.resume:
        return False
    services = runner._services
    conversation_id = conversation["id"]
    question = research.get("question") or request.message.strip()
    if not question:
        return False
    runner._record_user_message(request, conversation_id)
    await emit(stream_events.history(services.conversations.list_messages(conversation_id), full=False))
    context = _context(runner, request, conversation_id, emit)
    depth = depth_for(context.effort, research.get("depth"))
    rules = research_plan.effective_rules(services.settings, request.user_id, research.get("allow_sites"),
                                          research.get("block_sites"))
    from engine.tools.web.deep_research import make_researcher, research_model, run_research

    started = time.monotonic()
    model = await research_model(context)
    if research["step"] == "plan":
        await emit(stream_events.status(msg("Deep research: planning the searches")))
        researcher = make_researcher(context, model, depth, rules)
        queries = await researcher.plan(question)
        card = research_plan.plan_card(question, queries, researcher.depth, rules, services.settings)
        message = services.conversations.add_message(conversation_id, "assistant",
                                                     research_plan.plan_text(question, queries),
                                                     attachments=[card], model=model)
        await emit(stream_events.attachment(card))
        await emit(stream_events.message_end(message))
        logger.info("Research plan for the composer: %s searches, %.0f s", len(queries), time.monotonic() - started)
        return True

    plan = {"queries": research["queries"], "edited": research["edited"], "source": "user"}
    result, researcher, report = await run_research(context, question, depth, rules, plan=plan)
    research_plan.mark_card_run(services, conversation_id, research.get("card_id"))
    attachments: list[dict[str, Any]] = []
    for path in result.files:
        if path.exists() and path.is_file():
            attachments.append(services.files.register(conversation_id, path, origin="generated"))
    text = report if result.ok else (f"Deep research: no useful source found ({rules.dropped_count} results outside "
                                     "the sites): rephrase the question or change the sites.")
    message = services.conversations.add_message(conversation_id, "assistant", text, attachments=attachments,
                                                 model=model)
    for info in attachments:
        await emit(stream_events.attachment(info))
    await emit(stream_events.message_end(message))
    logger.info("Research plan run (%s searches, edited %s): %s, %.0f s, %s dropped by the sites", len(plan["queries"]),
                plan["edited"], "report" if result.ok else "no source", time.monotonic() - started, rules.dropped_count)
    return True
