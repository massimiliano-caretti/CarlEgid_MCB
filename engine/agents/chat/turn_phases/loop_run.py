"""
Phase 4 of a chat turn: the loop run (engine/agents/chat/turn_phases/).

The loop's options and step limit, the AgentLoop with its notes (edit format, resume, media, editor review), the
measured profile, the strategy budget, the Intent Contract / requirements / lean preparation, the coding strategies
(safe mode, sequential parts, expert calls, architect -> editor), a waiting sub-agent's answer, then the loop itself.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from engine.agents.loop.agent_loop import AgentConfig, AgentLoop, analysis_worthwhile
from engine.assistant.media_player import state_note
from engine.assistant.artifacts.chat_turn import TOOLS as open_artifact_tools, turn_note as open_artifact_note, \
    withholds as open_artifact_withholds
from engine.assistant.artifacts.notebook_turn import NotebookSteer
from engine.assistant.artifacts.turn_intent import for_open as artifact_open_change, turn_note as artifact_intent_note, \
    withheld as artifact_withheld
from engine.agents.modes.intent_enforcement import (intent_card, wants_intent_card)
from engine.llm.catalogue import model_families
from engine.llm.catalogue.model_profile import on_for_size
from engine.agents.custom import turn as custom_turn
from engine.agents.strategy import pre_step_budget
from engine.agents.strategy.strategy_overrides import agent_of
from engine.agents.runs import task_store as runs
from engine.agents.away import turn as away_turn
from engine.agents.delegation import waiting as waiting_delegation
from engine.coding.turn import work_question
from engine.core import stream_events, telemetry
from engine.core.ids import new_id
from engine.core.settings.agent_coding import TURN_SWITCHES
from engine.agents.chat.turn_phases.state import TurnState
from engine.security.permissions.rule_sources import without_denied_tools
from engine.core.service_views import Scheduling, ToolCatalogue, ToolTurn

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner


# Effort of the answer: "fast" limits the steps, "deep" grants more (besides reasoning and verification)
FAST_MAX_STEPS = 8
DEEP_STEPS_FACTOR = 1.5


def turn_switches(request) -> dict:
    """The agent switches the request sets for this turn only (the coding bench's arms): {} without any."""
    return {name: getattr(request, name) for name in TURN_SWITCHES if getattr(request, name, None) is not None}


def _best_of_n_split(settings, turn: TurnState, request, max_steps: int, quick: bool):
    """The split budget of this turn (engine/agents/strategy/best_of_n.py split_plan); None = the turn as before."""
    if str(getattr(settings, "best_of_n_budget", "full") or "full").lower() != "split" \
            and getattr(request, "best_of_n_budget", None) != "split":
        return None                           # budget full (the default): nothing imported, nothing changed
    from engine.agents.strategy import best_of_n, tree_search

    context = turn.tool_context
    eligible = not (quick or turn.plan_turn or turn.lean or request.restricted or turn.agent_def is not None
                    or not context.computer_access or not turn.project_root)
    return best_of_n.split_plan(
        settings, effort=request.effort, coding=bool(turn.coding_task), eligible=eligible, max_steps=max_steps,
        time_budget_s=getattr(request, "time_budget_s", None),
        difficulty_score=getattr(turn.effort_decision, "score", None), attempts=getattr(request, "best_of_n", None),
        budget=getattr(request, "best_of_n_budget", None),
        tree_search=tree_search.mode_of(settings, getattr(request, "tree_search", None)) == tree_search.MODE_ON)


async def run_loop(runner: "ChatRunner", turn: TurnState) -> None:
    services, request, emit, conversation_id = turn.services, turn.request, turn.emit, turn.conversation_id
    agent_settings = services.settings.agent
    answer_first = None                      # interface.artifact_answer_first (off: not even imported)
    if turn.artifact_intent and getattr(services.settings.interface, "artifact_answer_first", False) is True:
        from engine.assistant.artifacts import answer_first
        await answer_first.speak(services, turn)          # the short answer now, the AppliCE built below
    options = {**dict(turn.profile.options), **custom_turn.agent_options(turn.agent_def)}
    if turn.coding_task:
        # agent.family_sampling on: the vendor's sampling of the model family (unchanged when off / unknown)
        for key, value in model_families.coding_sampling(agent_settings.coding_options, turn.model,
                                                         services.settings).items():
            options.setdefault(key, value)          # the profile chosen by the user takes precedence
    elif str(getattr(agent_settings, "family_sampling_chat", "off")).lower() in ("on", "true", "1", "yes"):
        # agent.family_sampling_chat on: the model card's sampling for the keys nobody set (off: not even loaded)
        from engine.llm.catalogue import family_chat_sampling

        llamacpp = getattr(services, "llamacpp", None)       # llama-server never reads the Ollama Modelfile
        on_llamacpp = bool(llamacpp is not None and llamacpp.handles(turn.model.name))
        options = family_chat_sampling.fill(options, turn.model, services.settings, bool(request.think or turn.deep),
                                            modelfile_applied=not on_llamacpp)
    options = model_families.apply_stops(options, turn.model, services.settings)   # family stops (none by default)
    # agent.work_question_first: a question about the work done skips the pre-act phases, runs read-only and short
    question = turn.work_question
    quick = turn.fast or question
    max_steps = agent_settings.coding_max_steps if turn.coding_task else agent_settings.max_steps
    if turn.fast or question:
        max_steps = min(max_steps, FAST_MAX_STEPS)
    elif turn.deep:
        max_steps = int(max_steps * DEEP_STEPS_FACTOR)
    if turn.agent_def is not None and turn.agent_def.max_steps:
        max_steps = max(1, min(max_steps, turn.agent_def.max_steps))      # a recipe's max_turns only lowers it
    if request.max_steps:
        max_steps = max(1, min(max_steps, int(request.max_steps)))         # carlegid --max-turns only lowers it
    # agent.coding_direct_start (auto: size class small): no no-tool analysis call before step 1 (step 1 plans)
    direct_start = turn.coding_task and on_for_size(agent_settings, "coding_direct_start", turn.model)
    split = _best_of_n_split(agent_settings, turn, request, max_steps, quick)
    if split is not None:                     # agent.best_of_n_budget split: this turn is attempt 1 of N
        max_steps = split.steps
    turn.loop = AgentLoop(
        services,
        AgentConfig(model=turn.model, tools=turn.tools, think=request.think or turn.deep, options=options,
                    max_steps=max_steps, coding=turn.coding_task, lean=turn.lean, lean_mode=turn.lean_mode,
                    program=turn.program_request and not turn.coding_task,
                    fixed_tools=turn.narrowed or request.fixed_tools is not None,
                    agent_overrides=turn_switches(request),
                    initial_analysis=not quick and not turn.plan_turn and not turn.lean and not direct_start
                    and analysis_worthwhile(turn.user_text, getattr(agent_settings, "initial_analysis_min_words", 0))),
        turn.transcript, turn.tool_context, turn.build_prompt,
        on_safe_point=runner._make_safe_point_hook(conversation_id, emit),
    )
    if split is not None:                     # its time share: the loop stops at the next step boundary after it
        turn.loop.best_of_n_plan = split
        turn.loop.attempt_deadline = turn.started_clock + split.seconds
        turn.loop.trace.event("best_of_n", f"split budget: attempt 1 of {split.attempts}, {split.steps} steps, "
                                           f"{split.seconds:.0f} s ({split.reason})", problem=False)
    turn.delegation_turn.intent = lambda: turn.loop.intent     # read when a delegation starts (brief, acceptance)
    turn.delegation_turn.main_loop = turn.loop                 # delegate_task(fork=true) extends its last request
    turn.delegation_turn.chat_turn = not (turn.coding_task or turn.plan_turn)    # engine/agents/loop/chat_budget.py
    if turn.prepare_s:                                        # I219-5: where the preparation's time went (not a problem)
        turn.loop.trace.event("prepare_timings", f"{sum(turn.prepare_s.values()):.2f} s", problem=False,
                              steps=dict(turn.prepare_s))
    loaded = getattr(turn.budgeted, "inline_skill", None)
    if loaded:                                                # the trace, and through it the task's record
        turn.loop.trace.event("skill_loaded", "the procedure of a skill is in the prompt", problem=False,
                              skill=str(loaded.get("name") or ""), similarity=round(float(loaded.get("score") or 0), 3))
    turn.loop.investigation_watch = turn.investigation    # engine/agents/modes/investigation_turn.py (None = none)
    window = turn.transcript.window_state(turn.model) if hasattr(turn.transcript, "window_state") else None
    if window is not None:                                    # agent.step_note_expiry: coding turns only
        window.expire_step_notes = bool(turn.coding_task and getattr(agent_settings, "step_note_expiry", False))
    turn.loop.pre_step_deadline = pre_step_budget.deadline(
        float(getattr(agent_settings, "pre_step_budget_share", 0) or 0) if turn.coding_task else 0,
        getattr(request, "time_budget_s", None), turn.started_clock)
    if direct_start:
        turn.loop.trace.event("direct_start", "small model: no requirements or analysis call before step 1",
                              problem=False)
    if turn.lean_mode:                                        # agent.coding_lean_mode (engine/agents/loop/lean_mode.py)
        turn.loop.trace.event("lean_mode", "terminal, editor, finish; a short prompt; every guard kept", problem=False)
    if turn.coding_task and turn.project_root is not None:    # what the request says not to change: write tools refuse
        from engine.coding.workspace.request_protections import globs_from_request
        turn.tool_context.request_protected = globs_from_request(turn.user_text)
        if turn.tool_context.request_protected:
            turn.loop.trace.event("request_protected", ", ".join(turn.tool_context.request_protected), problem=False)
    keep_callable(services, turn, request)                    # P2-9: the lean base tools stay callable by name
    if turn.artifact_intent:                             # an artifact turn: the file / code rivals stay out
        turn.loop.withheld_tools = artifact_withheld(turn.artifact_intent, turn.tools)
        turn.loop.artifact_intent = turn.artifact_intent          # final_rewrites: one reminder to publish
        for name in turn.loop.withheld_tools:
            turn.loop._hidden_tools.pop(name, None)
    keep_coding_callable(services, turn, request)             # agent.coding_lean_tools / coding_keyword_guard: same
    if turn.lean_mode:                                        # agent.coding_lean_mode: run_tests by name only
        from engine.agents.loop import lean_mode
        lean_mode.keep_callable(services, turn)
    if turn.loop.assist is not None:                      # model-gap assists: constraints of the request
        from engine.coding.assist.loop_hooks import start_turn as start_assist_turn
        start_assist_turn(turn.loop, turn.user_text)
    if turn.edit_format is not None and any(t.name in turn.edit_format.tools for t in turn.tools):
        edit_note = services.tool_selector.take_edit_note(conversation_id)
        if edit_note:
            turn.loop.add_note(edit_note)                # first coding turn of the chat: how this model should edit
    _procedure_gates(services, turn, request, question)   # plan / missing library / untested edits; agents, network
    if question:
        turn.loop.work_question = True                    # the answer's language is checked as in a conversation
        turn.loop.add_note(work_question.NOTE)            # answer the question; the task is not resumed unasked
        facts = work_question.facts_note(services, conversation_id)   # the last coding run's outcome, recorded
        if facts:
            turn.loop.add_note(facts)
        turn.loop.trace.event("work_question", turn.user_text[:120], problem=False)
    if request.resume_note:
        turn.loop.add_note(request.resume_note)          # resume after an interruption: what happened, verify first
    if turn.invocation is not None:                      # /skill or file command: its instructions for this turn
        if turn.invocation.kind == "workflow":            # /workflow:<name>: started now, the note says how it went
            from engine.agents.workflows import slash_turn
            await slash_turn.start(turn.invocation, turn.tool_context)
        turn.loop.add_note(turn.invocation.note_for(turn.tool_context))
    from engine.agents.workflows import ultra             # agent.ultra_effort (off: nothing): deep work fans out
    ultra_note = ultra.note_for(services.settings, turn.tool_context, request.effort, list(turn.loop._tools),
                                turn.plan_turn)
    if ultra_note:
        turn.loop.add_note(ultra_note)
    for line in turn.hook_notes:                         # additionalContext of the chat_start / prompt_submit hooks
        turn.loop.add_note(f"Context from a project hook: {line}")
    for note in away_turn.loop_notes(services, conversation_id, turn.away):   # SG-9: the user away / back from away
        turn.loop.add_note(note)
    if turn.user_edits is not None:                      # agent.learn_from_user_edits: the user rewrote / undid lines
        turn.loop.add_note(turn.user_edits.note())
    if turn.tool_context.media_state:
        turn.loop.add_note(state_note(turn.tool_context.media_state))   # what the player next to the chat is playing
    if turn.artifact_context:                            # the artifact open beside the chat: its current version
        turn.loop.add_note(open_artifact_note(turn.artifact_context))
        if open_artifact_withholds(turn.artifact_context):   # a kind with edit ops: the rivals not brought back
            turn.loop.withheld_tools = artifact_withheld({"kind": turn.artifact_context.get("kind"), "compute": False,
                                                          "pictures": turn.artifact_context.get("pictures")},
                                                         turn.tools) | (frozenset(open_artifact_tools) if
                                                                        turn.artifact_context.get("plan_complete") else frozenset())
        turn.loop.artifact_intent = artifact_open_change(turn.user_text, turn.artifact_context)   # one reminder
        turn.loop.notebook_steer = NotebookSteer.for_turn(turn.artifact_context)   # a CodiCEBook: code into its cells
    if turn.artifact_intent:                             # an artifact asked for by name: the one call to make
        turn.loop.add_note(artifact_intent_note(turn.artifact_intent))
        if answer_first is not None:                     # after the short answer: build, and a change meanwhile
            answer_first.attach(turn)
    if not request.restricted:
        # Hunks / files the user rejected in VS Code since the last turn (engine/integrations/editor_review/)
        from engine.integrations.editor_review import take_review_notes
        for note in take_review_notes(services, conversation_id):
            turn.loop.add_note(note)
    turn.loop.measured_weak = turn.measured.weak               # every repair format for the calls written in the text
    # kind of task of the model x task table (llm/model_tasks.py)
    turn.loop.documents_in_context = bool(turn.documents)
    turn.loop.constrained_recovery = request.constrained_recovery   # X1 A/B (None = the per-model setting)
    turn.loop.blueprints = request.blueprints                         # the blueprints A/B (None = agent.blueprints)
    turn.loop.tool_dialect = request.tool_dialect                     # this turn's dialect (None = agent.tool_dialect)
    turn.loop.tool_dialect_standard_only = request.tool_dialect_standard_only
    desktop = getattr(services.settings, "desktop_agent", None)
    if getattr(desktop, "enabled", False) is True and getattr(desktop, "streaming_planner", False) is True:
        from engine.tools.desktop.plan_turn import owner_request   # DESK-11: only the owner's own turn runs a plan
        turn.loop.desk_owner_turn = owner_request(request)
    if turn.desk_turn is not None:                   # a desktop request: its steps' note, the other tools withheld
        turn.desk_turn.attach(turn.loop, services)
    # scripts for the notebook, result checks (domain_checks.py)
    turn.loop.domain_turn = turn.domain_turn
    turn.loop.self_note_facts = turn.self_note               # the self note as built (nothing reads it now)
    from engine.agents.runs import activity
    turn.loop.trace.activity = activity.current()   # the turn's waiting and total for its phases (phase_split.py)
    if getattr(turn.delegation_turn, "chat_turn", False) is True:    # the budget's slow-model time (slow_model_s)
        turn.loop.trace.model_waits = getattr(turn.delegation_turn, "model_waits", None)
    if telemetry.active():          # telemetry.enabled / .prometheus (off: nothing imported, nothing attached)
        from engine.agents.runs import turn_telemetry
        turn.telemetry = turn_telemetry.start(services, turn.tool_context, turn.model.name, turn.coding_task)
        turn.loop.trace.add_observer(turn.telemetry)
    if turn.recorder is not None:
        turn.loop.task_recorder = turn.recorder                # durable task state at every step boundary
        turn.loop.trace.add_observer(turn.recorder)
        from engine.agents.runs import turn_cost
        turn_cost.attach(turn.loop)                  # checks' cost per turn (measurement only)
        turn.recorder.set_meta(model=turn.model.name, coding=turn.coding_task)
        if turn.measured.weak:
            turn.recorder.decision("measured_model", "; ".join(turn.measured.reasons), calls=turn.measured.calls,
                                   invalid=turn.measured.invalid, repaired=turn.measured.repaired)
    if request.resume_state:
        # requirements, attempts, debug stage...
        runs.restore_into_loop(turn.loop, request.resume_state, turn.recorder)
    # Adaptive strategy budget (engine/agents/strategy/strategy_budget/): measures the model's speed on this machine and
    # gates the extra coding strategies against the time left (inert until the model has measurements)
    from engine.agents.strategy import strategy_budget
    await strategy_budget.start_turn(services, turn.loop, model_name=turn.model.name, user_text=turn.user_text,
                                     time_budget_s=getattr(request, "time_budget_s", None),
                                     started=turn.started_clock, score=getattr(turn.effort_decision, "score", None))
    worthwhile = analysis_worthwhile(turn.user_text, getattr(agent_settings, "initial_analysis_min_words", 0))
    if turn.loop.intent_enabled():
        # Intent Contract (engine/agents/intent): a short follow-up inherits the previous turn's goal/constraints
        from engine.agents.intent import previous_contract
        from engine.agents.intent.detectors import is_follow_up
        from engine.agents.intent.clarify import worth_checking
        turn.loop.previous_intent = previous_contract(runner.task_store, conversation_id,
                                                      getattr(turn.recorder, "run_id", None))
        turn.loop.intent_autonomous = bool(getattr(request, "autonomous", False))   # automation / benchmark
        turn.loop.clarify_spent = turn.stray_asked     # the stray-message question is the task's one question
        turn.loop.reasoning_hard = bool(turn.complex_task)   # the difficulty gate: the reasoning layer acts on hard turns only
    turn.loop.echo_request = turn.user_text                    # the echo guard: "ripeti" asks for a repetition
    turn.loop.written_for = turn.written_for                   # SG-10: the line at the top, never inside the piece
    turn.loop.program_origin = turn.program_origin             # the program task's request (visual check, run push)
    if turn.lean:                                         # the lean mode: nothing before step 1 (lean_mode.py)
        if not quick and not turn.plan_turn and not request.resume_state and not turn.lean_mode:
            await turn.loop.prepare_lean(turn.user_text)          # failing-test pre-fetch + deterministic localization
    elif (turn.coding_task and not quick and not turn.plan_turn and turn.tool_context.verification_level != "off"
            and worthwhile):
        # Requirements checklist (engine/agents/modes/requirements.py): in the note of the turn, checked at the end
        await turn.loop.prepare_requirements(turn.user_text, plan=request.plan_approved)
        if turn.loop.requirements:
            await emit(stream_events.attachment(turn.loop.requirements.card(f"requirements-{new_id()}")))
    elif (turn.loop.intent_enabled() and not turn.plan_turn
            and ((not turn.fast and (worthwhile or (turn.loop.previous_intent is not None and is_follow_up(turn.user_text))))
                 or worth_checking(turn.user_text, turn.loop.previous_intent))):
        # deterministic contract only: one note, no end-of-turn checks (short requests too when a reference,
        # a name or a missing detail may need resolving, or when they answer the previous turn's question)
        await turn.loop.prepare_intent_async(turn.user_text)   # resolution off the loop (review 2026-10-29)
    if (turn.loop.intent_enabled() and not request.resume_state
            and wants_intent_card(turn.loop.intent, request.effort, turn.user_text)):
        # Long task: "here is what I understood" card, once at the start of the turn (never blocking)
        await emit(stream_events.attachment(intent_card(turn.loop.intent, f"intent-{new_id()}")))
    if turn.coding_task and not quick and not turn.plan_turn and not request.resume_state and not turn.lean:
        # Small model + bug fix: Agentless "safe mode" (engine/coding/strategies/agentless.py) tries a validated patch
        # first; the loop then checks it (note) or falls back to the normal procedure
        from engine.coding.strategies.agentless import run_safe_mode
        await run_safe_mode(turn.loop, turn.user_text)
        # Multi-file task: the harness walks it file by file (agent.sequential_decomposition; off = nothing)
        from engine.agents.strategy import sequential_parts
        await sequential_parts.start(turn.loop, turn.user_text)
    if turn.coding_task and not turn.plan_turn and not request.resume_state:
        # Blueprint of the task (agent.blueprints, engine/agents/modes/blueprint_turn.py; off = nothing): a quick turn
        # too, which may be the answer to its questions (a fast effort alone never drafts one)
        from engine.agents.modes import blueprint_turn
        await blueprint_turn.prepare(turn.loop, services, turn.user_text,
                                     "fast" if quick else getattr(turn.effort_decision, "effort", None) or "normal")
    # Opt-in, off by default: external expert calls (None unless enabled, configured and the
    # owner's turn) and architect -> editor
    from engine.agents.strategy import architect_editor, expert_call
    turn.expert_session = expert_call.session_for(services, request, turn.user_text, emit, conversation_id)
    if turn.coding_task:
        turn.loop.expert = turn.expert_session
        turn.loop.architect_plan = await architect_editor.decide(services, turn.model, coding=turn.coding_task,
                                                                 fast=turn.fast, plan_turn=turn.plan_turn)
        if not turn.fast and not turn.plan_turn and not request.resume_state:
            # agent.expert_roles planner (opt-in): a remote plan as a step note, the local model still edits
            await expert_call.start_of_turn(turn.expert_session, turn.loop, turn.tool_context.project_root)
    # A sub-agent asked the user a question last turn: this message is the answer, the same run continues
    # first (engine/agents/delegation/waiting.py; no waiting run = nothing changes)
    waiting_delegation.attach_answer(turn.loop, request, turn.tool_context, turn.user_text)
    # agent.verification_early_baseline: the baseline runs while the model reads and plans (never beside a command)
    from engine.coding.verification import early_baseline
    early_baseline.start(turn.loop, turn.coding_task and not (quick or turn.plan_turn or turn.read_only_request
                                                              or turn.project_read_only or request.resume_state)
                         and turn.loop.opening_call is None and turn.loop.harness_call is None)
    try:
        turn.final_text = await turn.loop.run()
    finally:
        early_baseline.stop(turn.loop)
    if getattr(services.settings.reasoning, "exposure_counters", False) is True:     # RSN-M1 (off: nothing)
        from engine.agents.reasoning import counters
        counters.after_turn(runner, turn)
    from engine.core.temporary_scope import keeps_nothing
    if keeps_nothing():                                  # a temporary chat: no artifact is made or changed after it
        return
    if turn.artifact_intent:                             # asked for by name and not published: made from the answer
        from engine.assistant.artifacts import answer_fallback
        turn.final_text = await answer_fallback.after_loop(services, turn)
    elif turn.artifact_context:                          # a change of the open artifact written in the answer
        from engine.assistant.artifacts import edit_fallback
        turn.final_text = await edit_fallback.after_loop(services, turn)


def _procedure_gates(services: Scheduling, turn, request, question: bool) -> None:
    """
    The procedure gates of a coding turn (engine/coding/strategies/procedure_gates.py): the plan before the first file
    when the difficulty estimate asks for one (or LAB-2's selector measured plan first better: turn.strategy_plan), a
    write on a NOT INSTALLED library, edits without run_tests; and the step notes of a request that asks for sub-agents
    or the network. Off / not coding = nothing is added. The plan arm the turn ran with is marked on the loop
    (plan_arm: measured on every coding turn, engine/agents/strategy/selector/arms.py).
    """
    from engine.coding.strategies import procedure_gates
    from engine.agents.strategy.selector import arms

    if not turn.coding_task:
        return
    user_plan = bool(request.plan_mode or request.plan_approved)
    if turn.plan_turn:
        turn.loop.plan_arm = arms.EXPLICIT                    # the user's plan mode: measured, never compared
        return
    try:
        from engine.tools.code.python_shims import interpreter
        decision = turn.effort_decision
        kept = user_plan or question or bool(request.resume_note)
        plan = bool(getattr(decision, "suggest_plan", False)) and not kept
        if turn.strategy_plan is not None and not kept:         # LAB-2b: plan first or direct, as measured
            plan = turn.strategy_plan.plan_first(plan)
        gates = procedure_gates.for_turn(services.settings, coding=True, plan_suggested=plan,
                                         read_only=bool(question or turn.read_only_request),
                                         python=interpreter(turn.tool_context))
        turn.loop.procedure = gates
        callable_tools = set(turn.loop._tools) | set(getattr(turn.loop, "_hidden_tools", {}) or {})
        planned = gates is not None and gates.plan_required and "update_todos" in callable_tools
        turn.loop.plan_arm = arms.plan_arm(user_plan=user_plan, planned=planned)
        if planned:
            turn.loop.add_note(procedure_gates.PLAN_NOTE)
        if not question:
            for note in procedure_gates.request_notes(turn.user_text, callable_tools):
                turn.loop.add_note(note)
            facts = work_question.facts_note(services, turn.conversation_id, act=True,   # "continua" after a stop
                                             request=turn.user_text)
            if facts and not request.resume_note:
                turn.loop.add_note(facts)
            from engine.coding.turn import project_requests
            if project_requests.enabled(services.settings):   # the earlier requests on this folder, every chat
                earlier = project_requests.note(services.conversations, (turn.conversation or {}).get("code_folder"),
                                                request.user_id, turn.user_text)
                if earlier:
                    turn.loop.add_note(earlier)
        from engine.coding.turn import project_memory   # .carlegid/ of the project: created, its memory given
        kept = project_memory.for_turn(services.settings, turn.tool_context.project_root,
                                       restricted=bool(request.restricted), learn=getattr(turn.tool_context, "learn", True),
                                       conversation_id=turn.conversation_id,
                                       read_only=bool(question or turn.read_only_request or turn.project_read_only))
        if kept:
            turn.loop.add_note(kept)
            if "project_memory" not in turn.loop._tools:   # not sent (no schema tokens): run when the note's call is made
                for tool in services.tools.select(["project_memory"], computer_access=turn.tool_context.computer_access):
                    turn.loop._hidden_tools[tool.name] = tool
    except Exception as exc:                              # a guard: never a reason to fail the turn
        import logging
        logging.getLogger(__name__).warning("Procedure gates not set: %s", exc)


def keep_callable(services: ToolCatalogue, turn, request) -> None:
    """
    P2-9 (agent.lean_core_tools): the base tools left out of a normal chat turn (tool_selector.LEAN_OUT) are the
    loop's hidden tools: not sent (no schema tokens), run when the model names them (the prompt still mentions
    remember). Not in a narrowed, fixed-tool, plan or lean turn, nor where the turn's access would refuse them.
    """
    from engine.agents.tool_choice.tool_selector import LEAN_OUT, core_tools

    if turn.narrowed or request.fixed_tools is not None or turn.plan_turn or turn.lean or set(LEAN_OUT) <= set(core_tools()):
        return
    allowed = {tool.name: tool for tool in services.tools.select(list(LEAN_OUT), computer_access=turn.tool_context.computer_access)}
    for name, tool in allowed.items():
        if name not in turn.loop._tools:
            turn.loop._hidden_tools[name] = tool


def keep_coding_callable(services: ToolTurn, turn, request) -> None:
    """
    The coding tools a compact base or the keyword cap left out (coding_base.py): not sent, run when the model names
    them. Never in a turn that narrows the tools on purpose; the project's toolbox still decides.
    """
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS, keyword_tool_names

    agent = agent_of(services.settings)
    from engine.agents.tool_choice.tool_selector.coding_base import lean_wanted
    guard, compact = getattr(agent, "coding_keyword_guard", False), lean_wanted(agent, getattr(turn, "model", None))
    if (not turn.coding_task or not (guard or compact) or turn.narrowed or request.fixed_tools is not None
            or turn.plan_turn or turn.lean or turn.cpu_lane or turn.read_only_request or turn.project_read_only):
        return
    names = [*(CODING_TOOLS if compact else ()), *(keyword_tool_names(turn.user_text.lower()) if guard else ())]
    names = [name for name in dict.fromkeys(names) if name not in turn.loop._tools and name != "ask_user"]
    pool = services.tools.select(names, computer_access=turn.tool_context.computer_access)
    if turn.project_policy is not None and turn.project_policy.filters_tools:
        pool = turn.project_policy.filter(pool)
    pool = without_denied_tools(services, turn.tool_context, pool)     # the user's whole-tool deny rules
    for tool in pool:
        turn.loop._hidden_tools[tool.name] = tool
