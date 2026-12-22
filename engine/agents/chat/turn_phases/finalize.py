"""
Phase 5 of a chat turn: finalize and save (engine/agents/chat/turn_phases/).

Unfinished todos, the final verification (code or answer), the expert review, the turn's measured profile and tool
telemetry, tree search / best-of-N, the heavy final answer, skills and lessons learned, the working memory's code
state, the delivery report, knowledge proposals, the notebook, previews, sources, grounding and evidence (with its
label, EV-3), probe files, the plan card, the chat prefix for side calls, the after-turn work (title, memory, presence
diary, user actions), the short-term summary and the turn_stop hooks.
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import time
from typing import TYPE_CHECKING

from engine.agents.chat import turn_hooks
from engine.agents.modes import investigation_turn
from engine.agents.strategy.heavy_mode import HEAVY_EFFORT, heavy_applies
from engine.agents.review import resume_report
from engine.agents.review.coordinator import remind_unfinished_todos
from engine.coding.workspace import scratch
from engine.coding.turn.work_state import update_code_state
from engine.agents.tool_choice import tool_telemetry
from engine.agents.chat.turn_phases.state import TurnState

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner


def __getattr__(name: str):
    """`presence_proactive`, the Presence agent's diary (I217 M3): imported at its first use, still a name here."""
    if name == "presence_proactive":
        module = importlib.import_module("engine.domains.everyday.presence.proactive")
        globals()[name] = module
        return module
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


async def finalize(runner: "ChatRunner", turn: TurnState) -> None:
    from engine.agents.strategy import expert_call, strategy_budget        # already loaded by the loop run

    services, request, emit, conversation_id = turn.services, turn.request, turn.emit, turn.conversation_id
    residency = turn.residency
    loop, model, tool_context = turn.loop, turn.model, turn.tool_context
    user_text, transcript = turn.user_text, turn.transcript
    if not turn.plan_turn and not loop.closed_by_system:
        # Todo list (update_todos): unfinished items are flagged to the model once
        turn.final_text = await remind_unfinished_todos(loop, conversation_id, emit) or turn.final_text
    if turn.fast or turn.plan_turn:
        pass                                              # fast effort or plan only: no final verification
    elif turn.coding_task and loop.modified_files:
        turn.final_text = await runner._verify_code_and_fix(loop, tool_context, user_text, turn.final_text, model.name,
                                                            emit, transcript=transcript, request=request,
                                                            conversation=turn.conversation)
    elif turn.complex_task and loop.tool_log:
        turn.final_text = await runner._verify_and_fix(loop, user_text, turn.final_text, model.name, emit)
    if turn.coding_task and not turn.plan_turn and (turn.fast or not loop.modified_files):
        # No review rounds here, but the final report is still checked against the evidence (claims, card)
        turn.final_text = await runner._verify_code_and_fix(loop, tool_context, user_text, turn.final_text, model.name,
                                                            emit, transcript=transcript, request=request,
                                                            conversation=turn.conversation, review=False)
    if turn.coding_task and not turn.plan_turn and not turn.fast and turn.expert_session is not None:
        # agent.expert_roles reviewer (opt-in): the remote model reviews the diff, one fix round on problems
        turn.final_text = await expert_call.final_review(turn.expert_session, loop, tool_context, turn.final_text)
    if not turn.plan_turn:                                # news: told with the headlines' own words only
        from engine.agents.chat import faithful_answer
        turn.final_text = await faithful_answer.after_answer(services, turn)
    if turn.desk_turn is not None:                        # a desktop request: the steps done at once come first
        turn.final_text = await turn.desk_turn.finish(services, turn)
    strategy_budget.finish_turn(loop, turn.coding_task)         # the turn's measured profile (before the extras)
    await asyncio.to_thread(tool_telemetry.flush, services)  # the turn's tool-call counts reach the file (fsync: off
    #                                                          the loop, 10-13 ms measured 2026-10-28)
    search, heavy = "none", False                          # what ran, for the strategy selector's measure (LAB-2)
    if turn.coding_task and not turn.plan_turn and not turn.fast and not turn.lean and loop.modified_files:
        # Tree search (engine/agents/strategy/tree_search.py, opt-in) or best-of-N (engine/agents/strategy/best_of_n.py):
        # deep/heavy effort or a failed verification -> more attempts in isolated copies, the hybrid verifier picks the
        # winner (switching asks permission). The strategy selector's plan (lab.strategy_selector) may pick the arm
        from engine.agents.strategy.best_of_n import maybe_best_of_n
        from engine.agents.strategy.tree_search import maybe_tree_search
        mode = turn.strategy_plan.search_mode() if turn.strategy_plan is not None else None
        tree = request.tree_search if mode is None else mode == "tree_search"
        searched = await maybe_tree_search(services, loop, tool_context, task=user_text, final_text=turn.final_text,
                                           effort=request.effort, model_name=model.name, emit=emit,
                                           transcript=transcript, turn_seconds=time.monotonic() - turn.started_clock,
                                           override=tree)
        if searched is not None:
            search = "tree_search"
        elif mode != "none":
            picked = await maybe_best_of_n(services, loop, tool_context, task=user_text, final_text=turn.final_text,
                                           effort=request.effort, model_name=model.name, emit=emit,
                                           transcript=transcript,
                                           difficulty_score=getattr(turn.effort_decision, "score", None),
                                           turn_seconds=time.monotonic() - turn.started_clock,
                                           attempts=request.best_of_n, mode="on" if mode == "best_of_n" else None)
            search = "best_of_n" if picked is not None else search
    if request.effort == HEAVY_EFFORT and heavy_applies(loop, turn.final_text, turn.plan_turn, turn.coding_task):
        turn.final_text = await runner._heavy_final_answer(loop, transcript, model.name, turn.final_text, emit)
        heavy = True
    if turn.coding_task and turn.recorder is not None:
        from engine.agents.strategy.selector import arms
        arms.mark_turn(turn.recorder, route=arms.route_arm(turn.effort_decision, request.effort), search=search,
                       heavy=heavy)
    if turn.complex_task and loop.tool_log and turn.learn:
        await runner._learn_skill(loop, user_text, request.user_id, conversation_id, emit)
    if loop.solved_errors and services.lessons and turn.learn:
        # Errors solved in this turn -> lessons for next time (in the background, fast model, without evicting)
        runner._spawn_background(runner._learn_lessons(loop.solved_errors, request.user_id, model.name))
    if turn.coding_task and loop.modified_files:
        # Working memory: "Code state" section always up to date (files touched, outcome of the tests)
        memory = services.working_memory.get(conversation_id)
        services.working_memory.set(conversation_id, update_code_state(
            memory, loop.modified_files, loop.last_test_ok, tool_context.project_root,
            tried=loop.attempts.tried_lines() if loop.attempts is not None and loop.attempts.stopped else None))
    if getattr(loop, "task_ledger", None) is not None:
        # agent.task_ledger: the chat's structured task state, written back into the working memory
        from engine.agents.loop.task_ledger_hooks import persist as persist_ledger
        persist_ledger(services, conversation_id, loop)
    await investigation_turn.after_turn(services, turn)   # the report at its end or at a wall; the suggestion, once
    if not turn.plan_turn and not turn.coding_task and getattr(services.settings.agent, "deliverable_checks", False) \
            and (loop.produced_files or any(name == "artifact_publish" and ok for name, ok in loop.tool_log)):
        # EV-1 agent.deliverable_checks (off: nothing imported): the requested properties of the turn's results
        # (a total, the parts, a length, a size, a format) checked against what the results hold, no model call
        from engine.agents.review import deliverable_check
        turn.final_text = await deliverable_check.after_turn(services, turn)
    if not turn.plan_turn and (loop.modified_files or getattr(loop, "deliverable_properties", None)
                               or (turn.coding_task and resume_report.for_turn(loop, turn.recorder))):
        # Engineer-style delivery report card (goal, files, decisions, tests, undo, how to try it); a coding turn that
        # changed nothing gets it only when it did not finish (what is missing and how to resume)
        from engine.agents.review.delivery import attach_delivery_report
        await attach_delivery_report(services, loop, tool_context, user_text, emit, recorder=turn.recorder)
    if turn.coding_task and not turn.plan_turn and tool_context.project_root is not None and turn.learn:
        # decisions / incidents proposals
        await runner._knowledge_from_turn(loop, tool_context, user_text, emit)
    if turn.coding_task and not turn.plan_turn and tool_context.project_root is not None and turn.learn \
            and getattr(services.settings.agent, "learn_from_user_edits", False) and services.checkpoints:
        # agent.learn_from_user_edits (off: nothing runs): proposals from what the user did to CarlEgid's lines, then
        # the lines this turn wrote are remembered for the next one
        from engine.coding.knowledge import user_edit_learning
        await user_edit_learning.after_turn(services, conversation_id, tool_context.project_root, turn.user_edits,
                                            loop.modified_files, user_text, request.user_id,
                                            user_edit_learning.aux_ask(services, model.name), emit,
                                            spawn=runner._spawn_background)
    if turn.coding_task and not turn.plan_turn and tool_context.project_root is not None:
        # agent.auto_carlegid_md: the project's CarlEgid.md (or its missing sections) proposed on a card, as /init would
        # draft it; written only when the user confirms, never during the turn
        from engine.coding.knowledge.auto_init import write_after_turn
        await write_after_turn(services, loop, tool_context, emit)
    if turn.domain_turn is not None and turn.domain_turn.notebook and not turn.plan_turn:
        from engine.domains.framework.checks import attach_notebook
        await attach_notebook(services, loop, tool_context, user_text, emit)   # never overwrites a file
    await runner._show_automatic_preview(conversation_id, user_text, turn.final_text, loop, emit)
    await runner._attach_sources(conversation_id, turn.final_text, emit)
    grounding_report = None
    if not turn.coding_task and not turn.plan_turn and (not turn.fast or request.documents_only):
        # Document-QA turn: sentences not backed by a retrieved excerpt are flagged in a note after the answer
        from engine.knowledge.grounding import check_document_answer
        grounding_report = await check_document_answer(services, loop, turn.documents, turn.final_text, model.name,
                                                       emit, transcript, documents_only=request.documents_only)
    if not turn.plan_turn:
        records = await runner._attach_evidence(conversation_id, grounding_report, request.documents_only, emit)
        if getattr(services.settings.agent, "evidence_labels", False) is True:
            # EV-3: one label from the checks that ran (document check, verification card, receipts), in the footer
            from engine.agents.review.evidence_label import label_turn
            label_turn(loop, grounding_report, records, request.documents_only)
    if not turn.plan_turn:
        await scratch.flag_probe_files(services, tool_context, emit)   # "move or delete?" card, non-blocking
    if turn.plan_turn:
        await runner._attach_plan(conversation_id, turn.final_text, emit)
    if residency and hasattr(residency, "register_chat_prefix"):
        # D86 (a): the side calls after the answer may continue the chat's prompt (the next turn's prefix)
        residency.register_chat_prefix(model.name, runner._chat_prefix_provider(loop))
    if not turn.conversation.get("temporary"):
        await runner._after_turn(conversation_id, user_text, turn.final_text, emit, request.user_id,
                                 main_model=model.name, learn=turn.learn)
        if turn.learn and not turn.coding_task and not turn.plan_turn and not request.restricted \
                and not request.autonomous:
            # Diary of the day / last activity of the Presence agent (presence.diary / proactive; off = nothing).
            # Never for a scheduled / automated turn: the user said nothing and was not there
            from engine.core.features import active

            if "agents" in active(services.settings):        # a domain agent's: only with the agents feature
                getattr(sys.modules[__name__], "presence_proactive").after_turn(
                    services, request.user_id, conversation_id, user_text, turn.final_text)
        if not turn.plan_turn:
            await runner._user_actions_after_turn(request, turn.conversation, user_text, turn.final_text, loop, emit)
    # Short-term memory: the summary is brought up to date AFTER the answer (the next turn reads it)
    runner._spawn_background(runner._update_summary(conversation_id, transcript, model, turn.build_prompt, turn.tools))
    await turn_hooks.at_turn_stop(services, tool_context,        # turn_stop hooks, unless the loop ran them
                                  already_ran=bool(getattr(turn.loop, "stop_hooks_ran", False)))
