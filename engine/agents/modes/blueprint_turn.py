"""
A coding turn with a blueprint (agent.blueprints; engine/coding/blueprint/): sized, drafted, questioned, briefed.

Called once per coding turn before the first step (chat/turn_phases/loop_run.py), never in a plan turn, a quick turn,
a turn without an open project:

  1. the chat's active blueprint (work.active); when it has open questions, this message is their answer
     (asking.answer: a choice named or numbered, "ok" = the suggested ones)
  2. the size (sizing.size_of over difficulty.request_features and the turn's effort): direct = nothing more (the
     acceptance-first note already asks for its one acceptance test); an active blueprint only grows
  3. no active blueprint: drafted by the turn's model one part at a time under the parts' JSON schemas (drafting.py),
     with the project's existing facts (facts.render) and the charter's principles; saved, remembered for the chat.
     An active light one grown to full gets its steps only (drafting.add_steps)
  4. open questions: asked through the turn's clarification path (Intent Contract: unknowns + "ask", so the next
     turn is their answer and no second question is asked for the task) when somebody can answer; otherwise each
     takes its suggested answer as a visible assumption (asking.assume)
  5. the proofs' skeletons written before any implementation (only with a verification session: the turn may write
     the project), the review read (trace, drift, audit), and the brief's note: the slice of work of this turn, or the
     reasons it is blocked
The turn-end gate (verification/loop_hooks.turn_end_gate -> work.at_end) runs the proofs; the review's evidence takes
their findings (review/evidence_port.collect_evidence -> work.findings). Never raises into the turn.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from engine.core.service_views import ModelAccess, SettingsView

logger = logging.getLogger(__name__)

ASK_NOTE = ("[Blueprint {slug}] Before any edit, ask the person these questions, as short multiple choice with your "
            "suggested answer, and stop there: their answers decide the code.\n{lines}")
TEMPERATURE = 0.0
FACTS_BUDGET = 3000


CHARS_PER_TOKEN = 4.0          # the side calls' cost, estimated (the chat client gives back the message only)


def enabled(services: SettingsView, loop: Any = None) -> bool:
    """agent.blueprints, or the turn's own choice (the request's "blueprints": the paired benchmark's arms)."""
    chosen = getattr(loop, "blueprints", None) if loop is not None else None
    if chosen is not None:
        return bool(chosen)
    agent = getattr(getattr(services, "settings", None), "agent", None)
    return bool(getattr(agent, "blueprints", False))


def _asker(services: ModelAccess, model: str, usage: dict | None = None):
    async def ask(system: str, user: str, schema: dict, max_tokens: int) -> str:
        reply = await services.ollama.chat(model, [{"role": "system", "content": system},
                                                   {"role": "user", "content": user}],
                                           think=False, options={"temperature": TEMPERATURE, "num_predict": max_tokens},
                                           format=schema)
        text = str((reply or {}).get("content") or "")
        if usage is not None:
            usage["calls"] = usage.get("calls", 0) + 1
            usage["prompt_tokens"] = usage.get("prompt_tokens", 0) + round((len(system) + len(user)) / CHARS_PER_TOKEN)
            usage["eval_tokens"] = usage.get("eval_tokens", 0) + round(len(text) / CHARS_PER_TOKEN)
        return text
    return ask


def _unique_slug(project: Path, title: str) -> str:
    from engine.coding.blueprint import store

    base = store.slugify(title or "blueprint")
    slug, number = base, 2
    while store.path_of(project, slug).exists():
        slug, number = f"{base}-{number}", number + 1
    return slug


def _blocked_by_rules(loop: Any, services: SettingsView) -> bool:
    """Nobody can answer now (clarify.py's rules): autonomous, never ask, a question already asked for this task."""
    agent = getattr(getattr(services, "settings", None), "agent", None)
    contract = getattr(loop, "intent", None)
    return (str(getattr(agent, "ask_clarification", "auto") or "auto").lower() == "never"
            or bool(getattr(loop, "intent_autonomous", False))
            or bool(contract is not None and (getattr(contract, "clarify_asked", False)
                                              or getattr(contract, "follows_up", False))))


async def prepare(loop: Any, services: ModelAccess, request_text: str, effort: str = "normal") -> str:
    """The blueprint step of a coding turn; returns the size used ("" = none). Never raises."""
    if not enabled(services, loop):
        return ""
    usage: dict = {}
    try:
        size = await _prepare(loop, services, request_text, effort, usage)
    except Exception as exc:                            # a help: the turn goes on as without it
        logger.warning("Blueprint step skipped: %s", exc, exc_info=True)
        size = ""
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:                            # the run's record: the benchmark's per-size split and cost
        recorder.decision("blueprint", f"blueprint size {size or 'none'}", size=size, calls=usage.get("calls", 0),
                          prompt_tokens=usage.get("prompt_tokens", 0), eval_tokens=usage.get("eval_tokens", 0),
                          estimated=True)
    return size


async def _prepare(loop: Any, services: ModelAccess, request_text: str, effort: str, usage: dict | None = None) -> str:
    from engine.agents.strategy.difficulty import request_features
    from engine.coding.blueprint import asking, brief, charter as charters, drafting, facts as existing, proofs, \
        review as reviewing, sizing, store, work

    context = loop._ctx
    root = getattr(context, "project_root", None)
    if not root or getattr(context, "plan_mode", False):
        return ""
    project, chat = Path(root), str(getattr(context, "conversation_id", "") or "")
    current = work.active(project, chat) if chat else None
    blueprint = store.load(project, current["slug"]) if current else None
    if blueprint is not None and blueprint.needs and all(need.id in blueprint.settled for need in blueprint.needs) \
            and not request_features(request_text).get("follow_up"):
        current, blueprint = None, None                 # delivered: a new request gets a blueprint of its own
    if blueprint is not None and asking.open_questions(blueprint) and asking.answer(blueprint, request_text):
        store.save(project, blueprint)                  # this message answered them
    chosen = sizing.size_of(request_features(request_text), effort, current["size"] if current else "", request_text)
    if chosen.size == sizing.DIRECT:
        return sizing.DIRECT
    model = loop._config.model.name
    ask = _asker(services, model, usage)
    charter, _ = charters.load(project)
    facts = ""
    drafted: dict = {}
    if blueprint is None or (chosen.size == sizing.FULL and not blueprint.steps):
        found = await asyncio.to_thread(existing.scan, project)
        facts = existing.render(found, FACTS_BUDGET)
    if blueprint is None:
        draft, stats, _ = await drafting.draft(ask, "draft", request_text, chosen.size, facts, charter)
        if not draft.needs:
            logger.info("Blueprint not drafted (no need read in %d calls)", stats.calls)
            return ""
        draft.slug = _unique_slug(project, draft.title)
        blueprint, drafted = draft, stats.to_dict()
        store.save(project, blueprint)
    elif chosen.size == sizing.FULL and not blueprint.steps:
        drafted = (await drafting.add_steps(ask, blueprint, facts)).to_dict()
        store.save(project, blueprint)
    if chat:
        work.remember(project, chat, blueprint.slug, chosen.size)
    state = work.begin(loop, project, blueprint.slug, chosen.size, list(chosen.reasons), drafted)
    if asking.open_questions(blueprint):
        if not _blocked_by_rules(loop, services):
            lines = asking.lines(blueprint)
            contract = getattr(loop, "intent", None)
            if contract is not None:                     # the next turn is their answer; no second question
                contract.unknowns = lines
                contract.clarify = "ask"
            loop.add_note(ASK_NOTE.format(slug=blueprint.slug, lines="\n".join(lines)))
            return chosen.size
        asking.assume(blueprint)
        store.save(project, blueprint)
    if getattr(loop, "verification", None) is not None:   # the turn may write the project: proofs before the code
        made = await asyncio.to_thread(proofs.skeletons, project, blueprint)
        state.millis["skeletons"] = float(len(made.added))
    review = await asyncio.to_thread(reviewing.review, project, blueprint.slug)
    state.states = dict(review.states)
    note = brief.note(review.blueprint, review.states, chosen.size,
                      drafting.blocking(review.report.findings, chosen.size), proofs.file_of(blueprint.slug), charter)
    if note:
        loop.add_note(note)
    logger.info("Blueprint %s (%s: %s): %s", blueprint.slug, chosen.size, ", ".join(chosen.reasons), drafted or "kept")
    return chosen.size


__all__ = ["ASK_NOTE", "enabled", "prepare"]
