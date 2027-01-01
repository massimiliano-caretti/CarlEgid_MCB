"""
Phase 1 of a chat turn: prepare (engine/agents/chat/turn_phases/).

The instant media answer, the instant desktop command (DESK-09), the turn slot, the user message saved and journaled,
the custom agent and the effort, the routing and the model (its queue and residency), the tool context (folders,
permissions, verification level, plan mode, the delegation context), the kind of turn (coding / conversation) and the
harness profile, the turn's checkpoint, todo list and hooks, and the request's embedding. False when the turn ends
here (answered instantly, run as an Arena, a missing model, a prompt_submit hook): the cleanup still runs.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from engine.agents.strategy import fast_mode, harness_profile, strategy_overrides
from engine.agents.chat import turn_hooks, turn_skills
from engine.agents.loop import lean_mode, remote_gate
from engine.agents.strategy.heavy_mode import HEAVY_EFFORT
from engine.agents.review.todos import TODO_STORE, restore_from_runs as restore_todos
from engine.assistant.media_player import answer_instantly, normalize_state
from engine.agents.tool_choice import toolbox as project_toolbox
from engine.agents.specialists import arena_turn
from engine.coding.workspace import chat_worktree, scratch
from engine.coding.turn import conversation_detection
from engine.coding.workspace.added_folders import extra_roots_for
from engine.coding.turn.task_detection import is_coding_request
from engine.coding.turn.program_request import is_program_request
from engine.coding.turn import program_task
from engine.agents.custom import turn as custom_turn
from engine.agents.custom.definition import SOURCE_ROLE
from engine.agents.runs.turn_journal import turn_options
from engine.agents.away import turn as away_turn
from engine.agents.delegation import unattended
from engine.agents.runs import activity, task_store as runs
from engine.agents.delegation import turn as delegation_state
from engine.agents.strategy import turn_classification as turn_classes
from engine.core import stream_events, temporary_scope
from engine.core.perf import PHASES
from engine.llm.residency import model_waits
from engine.core.i18n import msg
from engine.security.permissions import request_rules
from engine.tools.framework.base import ToolContext
from engine.agents.chat.turn_phases.state import TurnState
from engine.storage.conversation_store.turn_snapshot import chat_messages

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)
SLOW_PREPARE_S = 5.0                     # a preparation this long names its slowest steps in the log


async def prepare(runner: "ChatRunner", turn: TurnState) -> bool:
    services, request, emit, conversation_id = turn.services, turn.request, turn.emit, turn.conversation_id
    residency = turn.residency
    # A media player is open and the message is a short command ("pausa", "louder"): no model turn at all
    if await answer_instantly(services, request, conversation_id, runner._record_user_message, emit):
        return False
    # DESK-09: one desktop command ("scorri in basso") in a chat with the Desktop chip on runs without a model turn
    if await _desktop_instant(runner, turn):
        return False
    await _timed(turn, "wait_slot", runner._wait_for_turn_slot(emit, conversation_id))
    turn.slot_taken = True
    if residency:
        residency.turn_started()                  # auxiliary work that would evict the model waits for idle
    # an artifact's own chat (its pane): the persona's self off for this request only, never the global switch
    if request.self_note and request.artifact_id:
        from engine.assistant.artifacts.chats import is_artifact_chat
        if await asyncio.to_thread(is_artifact_chat, services, conversation_id):
            request.self_note = False
    planner_turn = getattr(services.memory_planner, "turn_opened", None)
    if planner_turn is not None:
        planner_turn(id(turn))                    # a model's context never shrinks inside the turn; the turn's
        #                                           identity: the llama-server hold is counted per turn (review 2026-10-29)
    turn.started_clock = time.monotonic()               # the time spent waiting in the queue is not counted
    # "Try N approaches" from the composer: the request runs as an Arena (agents/arena_turn.py)
    if await arena_turn.run_if_requested(runner, request, turn.conversation, emit):
        return False
    # A deep research with its plan to review ("/research", the plan card): agents/specialists/research_turn.py
    if getattr(request, "research", None):
        from engine.agents.specialists import research_turn
        if await research_turn.run_if_requested(runner, request, turn.conversation, emit):
            return False
    turn.previous_user_at = runner._last_user_message_time(conversation_id)
    turn.user_text = runner._record_user_message(request, conversation_id)
    runner._mark_turn_start(conversation_id)
    runner.journal.begin(conversation_id, request.user_id, turn_options(request),
                         owner=request, request_text=request.resume_request or None,
                         request_seq=request.resume_request_seq)
    git_head = await asyncio.to_thread(runner._git_head, conversation_id)   # git off the event loop (review 2026-10-29)
    turn.recorder = runner._begin_run(request, conversation_id, git_head)
    await emit(stream_events.history(chat_messages(services, conversation_id),
                                     full=bool(request.edit_message_id or request.regenerate),
                                     run_id=getattr(turn.recorder, "run_id", None)))
    turn.invocation = await _slash_invocation(runner, turn)   # "/skill-name args", "/frontend:test" (None = neither)

    services.sources.begin_turn(conversation_id)         # web sources of the turn, numbered for the citations
    if getattr(services.knowledge, "evidence", None) is not None:
        services.knowledge.evidence.end_turn(conversation_id)   # document evidence: a clean record per turn
    # Fast mode on the same model (the chat's "/fast"): no thinking, lean coding, light checks; off = nothing changes
    if fast_mode.apply(request, turn.conversation) and turn.recorder is not None:
        turn.recorder.decision("fast_mode", "fast mode: same model, no thinking, lean harness, light verification",
                               harness=request.harness, verification=request.verification)
    # Effort "auto": estimated now (no model call); request.effort becomes fast / normal / deep
    # Custom agent of the turn ("@name", the composer, a recipe): engine/agents/custom/turn.py (None = as before)
    request.agent_definition = custom_turn.resolve_turn_agent(
        services, request, turn.user_text, None if request.restricted else runner._code_folder(turn.conversation))
    if request.agent_definition is not None and request.agent_definition.source == SOURCE_ROLE:
        # a role's own turn: what code establishes first (its snapshot, the integration dry run) joins its section
        from engine.agents.roles.turn_facts import with_turn_facts
        request.agent_definition = await asyncio.to_thread(
            with_turn_facts, request.agent_definition, turn.user_text,
            None if request.restricted else runner._code_folder(turn.conversation))
    turn.agent_def = request.agent_definition
    custom_turn.apply_effort(request, turn.agent_def)        # its effort replaces only "auto"; think: true turns it on
    turn.effort_decision = await _timed(turn, "effort", runner._resolve_auto_effort(request, turn.conversation,
                                                                                     turn.user_text, emit))
    _program_effort(turn, request)              # before routing: an automatic "fast" never starves a program task
    await turn_skills.raise_effort(turn, None if request.restricted else runner._code_folder(turn.conversation))
    # heavy = deep + judged answers
    turn.fast, turn.deep = request.effort == "fast", request.effort in ("deep", HEAVY_EFFORT)
    turn.conversation = custom_turn.apply_collection(services, turn.conversation, request, runner._turn_profile(request))
    model_name, routing_note, routing_part = await _timed(turn, "route", runner._route(request, conversation_id,
                                                                                       turn.user_text))
    if turn.recorder is not None:
        turn.recorder.decision("effort", f"effort {request.effort}", effort=request.effort,
                               auto=turn.effort_decision is not None,
                               reason=getattr(turn.effort_decision, "reason", ""),
                               score=getattr(turn.effort_decision, "score", None))
        turn.recorder.decision("routing", str(routing_note or f"model {model_name}"), model=model_name,
                               auto=routing_part["auto"], reason=routing_part["reason"], escalated=routing_part["escalated"])
        turn.recorder.set_part("routing", routing_part)             # read by the next turn (route_outcomes.py)
        for signal in routing_part["signals"]:
            turn.recorder.decision("route_signal", signal, signal=signal, previous_reason=routing_part["previous_reason"],
                                   previous_model=routing_part["previous_model"])
    # Complex task: from the difficulty decision and the router's reason, never from the model's identity
    turn.complex_task = turn_classes.complex_task_of(turn.fast, turn.deep, routing_part, turn.effort_decision) \
        and turn.desk_turn is None                     # a desktop request: its steps, no plan-and-review procedure
    turn.classification = turn_classes.begin(request.effort, turn.effort_decision, routing_part, turn.complex_task)
    if routing_note:
        await emit(stream_events.status(routing_note))
    turn.model = await _timed(turn, "model_info", services.models.get(model_name))
    if turn.model is None:          # RT-3: a server model only its stopped server would list, started by the selector
        from engine.llm.engines.model_states import stand_in
        turn.model = stand_in(services, model_name)
    # steered: engine/llm/activation_steering; remote: the user's OpenAI-compatible endpoint (both opt-in)
    if not turn.model or turn.model.source not in ("ollama", "steered", "remote", "llamacpp"):   # llamacpp: local GGUF
        requested = request.model or services.settings.ollama.default_model
        await emit(stream_events.error(msg("Model not available: {model}. Import it or choose another one.",
                                           model=requested)))
        turn.run_status, turn.run_detail = runs.ERROR, f"model not available: {requested}"
        return False
    engines = getattr(services.settings, "engines", None)
    if getattr(engines, "selector", False):                       # off: nothing imported or read
        from engine.llm.engines import routing as engine_routing    # the user's engine for this model (Auto = today)
        workload = None
        if getattr(engines, "total_time_selector", False):        # RT-6: "auto" on the turn's total time
            from engine.agents.chat.context_usage import latest
            from engine.llm.engines.turn_workload import of_turn
            try:
                workload = of_turn(turn, request, list(chat_messages(services, conversation_id)),
                                   coding=is_coding_request(turn.user_text), last_request=latest(conversation_id))
            except Exception as exc:                              # never a broken turn: the old rule decides
                logger.warning("Turn workload not estimated: %s", exc, exc_info=True)
        turn.model = await _timed(turn, "engine", engine_routing.apply(services, turn.model, request, emit,
                                                                       workload=workload))
        asked = engine_routing.turn_route.attributed(turn.model.name)     # RT-3: what the turn asked, in its trace
        if asked is not None and turn.recorder is not None:
            turn.recorder.decision("engine", asked.text(), **asked.to_dict())
    from engine.llm.residency.chat_priority import make_room, yield_background
    from engine.llm.residency import beside_lane, cpu_lane   # 3a: a light turn not queued behind another model
    beside = on_cpu = False
    remote_model = turn.model.source == "remote"
    # C1a: colibrì on this computer holds its own VRAM: the GPU room as for a local model, but no local lane
    local_gpu = remote_model and getattr(getattr(services, "remote_models", None), "uses_local_gpu",
                                         lambda name: False)(turn.model.name)
    if not remote_model or local_gpu:                    # a remote model needs no GPU room
        await _timed(turn, "yield_background", yield_background(services, turn.model.name))   # a fine-tuning run gives the VRAM back
        await _timed(turn, "make_room", make_room(services, turn.model.name))   # idle llama-server out, a split chat model whole
    if not remote_model:                                 # ... and no local lane
        signals = {"coding": is_coding_request(turn.user_text),
                   "project": runner._code_folder(turn.conversation) is not None}
        beside = await beside_lane.reroute(services, turn, request, **signals)   # a parallel slot of the busy model
        on_cpu = not beside and await cpu_lane.reroute(services, turn, request, **signals)
    # After the reroute: a CPU-lane turn records (and marks busy) the lane model, not the GPU one it replaced
    # (review 2026-10-29); before the queue, as it was
    runner._turn_models[conversation_id] = turn.model.name     # /btw answers on the model already loaded
    if residency and hasattr(residency, "chat_turn_on"):
        from engine.llm.residency.side_calls import make_way
        await make_way(residency, turn.model.name)           # a side call its load would wait for stops
        residency.chat_turn_on(turn.model.name)              # side calls on it wait or continue the chat (D86)
        turn.chat_model = turn.model.name
    if beside:
        await emit(stream_events.status(msg("Answering with {model} while {other} is busy.", model=turn.model.name,
                                            other=msg("another chat's model"))))
    if on_cpu:
        await emit(stream_events.status(msg("Answering on the CPU with {model} while {other} is busy: slower, and "
                                            "without tools for this answer.", model=turn.model.name,
                                            other=msg("another chat's model"))))
    else:
        turn.model_ticket = await _timed(turn, "wait_model", runner._wait_for_model(turn.model.name, request, emit,
                                                                                    turn.recorder, conversation_id))
    await _timed(turn, "safe_point", runner._context_safe_point(turn.model))

    turn.profile = runner._turn_profile(request)            # behaviour profile with the output style applied
    # A chat bound to ssh://host/path (engine/coding/remote/binding.py) works there: no local project in that turn
    remote = None
    if not request.restricted and (turn.conversation or {}).get("remote_workspace"):
        # imported here: the SSH workspace package (14 modules) loads only for a chat bound to a remote host
        from engine.coding.remote import binding as remote_binding
        remote = remote_binding.workspace_for(services, turn.conversation, request.restricted)
    turn.project_root = None if request.restricted or remote else runner._code_folder(turn.conversation)
    if turn.project_root is not None:
        # The folder the user opened as the project is trusted (a repository cloned there is no longer external)
        services.guard.for_conversation(conversation_id).trust_folder(turn.project_root)
    # Folders added with /add-dir (engine/coding/workspace/added_folders.py): trusted and checked exactly like the project
    turn.extra_roots = extra_roots_for(turn.conversation, request.restricted, turn.project_root)
    for root in turn.extra_roots:
        services.guard.for_conversation(conversation_id).trust_folder(root)
    # A temporary chat's turn changes them even inside the system's temporary folder (write_guard; nothing otherwise)
    temporary_scope.open_projects([turn.project_root, *turn.extra_roots])
    # "" = no isolated worktree
    turn.worktree_note = chat_worktree.note_for(services, turn.conversation, turn.project_root)
    # Permission preset / toolbox of the chat's project (engine/agents/tool_choice/toolbox.py): None = nothing changes
    turn.project_policy = project_toolbox.policy_for_conversation(services, turn.conversation)
    turn.tool_context = ToolContext(
        conversation_id=conversation_id, model_name=turn.model.name, services=services, emit=emit,
        computer_access=(request.computer_access and not request.restricted
                         and not project_toolbox.blocks(turn.project_policy, "computer_access")),
        user_updates=lambda: list(runner._turn_updates.get(conversation_id, [])),
        user_id=request.user_id, restricted=request.restricted, project_root=turn.project_root,
        extra_roots=turn.extra_roots, remote=remote,
    )
    remote_gate.bind(turn.tool_context)                 # what goes to a remote model follows the chat's privacy rules
    if turn.invocation is not None:
        turn.tool_context.allowed_tools = turn.invocation.allowed_tools   # narrows only (refused at every call)
    # The request's own permission rules (a headless client's --allowed-tools / --disallowed-tools): one more rule
    # layer of this chat until its next turn (engine/security/permissions/request_rules.py); none = dropped
    request_rules.begin(conversation_id, request.permission_rules)
    turn.tool_context.language = request.language or ""
    # Somebody can answer a tool's question (e.g. fast or accurate transcription): not in unattended turns
    # (automations, scheduled tasks), remote channels or network users' turns
    turn.tool_context.interactive = not (request.autonomous or request.channel or request.restricted
                                         or request.fixed_tools is not None)
    # Nobody at all can answer (benchmark, automation, API "autonomous"): sub-agents never ask (delegation/unattended.py)
    unattended.mark(turn.tool_context, bool(request.autonomous))
    # SG-9: "I'm away, go on" (engine/agents/away/): questions and dialogs wait for the user's return; his next message
    # brings him back. One set lookup and the phrase check when nobody is away
    turn.away = away_turn.begin(services, request, conversation_id, turn.user_text)
    turn.tool_context.media_state = normalize_state(request.media_state)   # player panel of the interface
    turn.tool_context.client = request.client or ""
    # Frozen memory: no learned material used in this turn; temporary chats, frozen turns and callbacks learn nothing
    turn.tool_context.freeze_memory = request.freeze_memory
    turn.tool_context.seed = request.seed                 # a repeatable turn: every model call samples with it (S4)
    turn.learn = not (request.freeze_memory or request.temporary or turn.conversation.get("temporary") or request.callback)
    turn.tool_context.learn = turn.learn                       # the remember tool honours it too
    turn.tool_context.effort = request.effort             # e.g. deep_research goes deeper with deep / heavy effort
    turn.tool_context.fast_mode = request.fast_mode       # the chat's fast mode: the loop never thinks
    # Delegation context of the turn (engine/agents/delegation): the user's request, attachments and Intent
    # Contract for the sub-agents' brief, the offers and outcomes for the run page. Changes no prompt by itself
    turn.delegation_turn = delegation_state.from_chat(services, conversation_id, turn.user_text,
                                                      language=turn.tool_context.language, effort=request.effort,
                                                      recorder=turn.recorder)
    # From here the turn's clock runs (chat_budget.py): its waits for a model to load or start, and for the GPU, are
    # not its work, nor a slow model's time beyond the reference speeds. The meter is this task's, so the delegated
    # runs it starts share it (engine/llm/residency/model_waits.py)
    tracker = activity.current()
    agent_settings = services.settings.agent
    turn.delegation_turn.model_waits = model_waits.ModelWaits(
        on_wait=tracker.model_waited if tracker is not None else None,
        prefill_tps=getattr(agent_settings, "chat_turn_reference_prefill_tps", 0),
        decode_tps=getattr(agent_settings, "chat_turn_reference_decode_tps", 0))
    model_waits.install(turn.delegation_turn.model_waits)
    turn.tool_context.delegation = turn.delegation_turn
    # Coding verification level of this turn: project override > user's choice > settings (review/levels.py)
    turn.tool_context.verification_level = runner._verification_level(request, turn.conversation)
    # A custom agent / the chat's custom assistant may ask for more verification, never for less
    for source in (turn.agent_def, turn.profile):
        turn.tool_context.verification_level = custom_turn.raised_level(turn.tool_context.verification_level, source)
    # Plan first: read-only exploration, the answer is a plan to approve (off while carrying out an approved plan)
    turn.plan_turn = request.plan_mode and not request.plan_approved and turn.model.has_tools
    turn.tool_context.plan_mode = turn.plan_turn
    # Coding mode: dedicated prompt, precise sampling, more steps, code tools
    # In a chat bound to a folder, a message that is not about the code is a conversation: answered directly,
    # the folder stays attached (engine/coding/turn/conversation_detection.py; None = decided as before)
    turn.turn_kind = await _timed(turn, "turn_kind", conversation_detection.for_turn(
        services, runner.task_store, request, conversation_id, turn.user_text, turn.project_root, turn.plan_turn)) \
        if turn.model.has_tools else None
    turn.conversation_turn = turn.turn_kind is not None and turn.turn_kind.kind == conversation_detection.CONVERSATION
    turn.coding_task = turn_classes.coding_of(
        turn.turn_kind, turn.user_text, turn.project_root is not None, turn.model.has_tools, keyword_rules=is_coding_request) \
        and turn.desk_turn is None                     # a desktop request is never a coding task (desk_turn.py)
    # Made by writing a program, in any chat (engine/coding/turn/program_request.py): not coding mode; the thinking,
    # the plain-talk rules, the history and the visual check follow it, each behind its own switch
    turn.program_request = turn.coding_task or (turn.model.has_tools and is_program_request(turn.user_text))
    turn.program_origin = turn.user_text if turn.program_request else _program_follow_up(turn)
    turn.program_request = turn.program_request or bool(turn.program_origin)
    _tell_request_kind(turn)                            # INF-6: n-gram speculation per turn kind (off: nothing)
    # Default output style of the conversation turns (agent.default_output_style_conversation): in a chat bound
    # to a folder only a CONVERSATION turn, elsewhere a turn that is not coding; never a plan, an automation or
    # an API call
    if (turn.conversation_turn or (turn.project_root is None and not turn.coding_task and not turn.plan_turn)) \
            and (not request.autonomous or request.callback) and request.fixed_tools is None:
        turn.profile = runner._turn_profile(request, conversation=True)
    # Strategy switches of the model (agent.strategy_overrides, engine/agents/strategy/strategy_overrides.py) and the
    # harness profile (engine/agents/strategy/harness_profile.py): lean = few model calls, short prompt, context by code;
    # auto = the profile measured better for this model (engine/agents/strategy/harness_choice.py)
    # LAB-2 (lab.strategy_selector, off by default; engine/agents/strategy/selector/): the coding turn's strategies from
    # the verified solutions per hour measured for the model, the kind of task and this machine; off = two attribute
    # reads (lab.strategy_force: the lab's A/B arms, set only by scripts/eval/lab_ab.py's isolated engine)
    lab = getattr(services.settings, "lab", None)
    if turn.coding_task and (getattr(lab, "strategy_selector", False)
                             or any((getattr(lab, "strategy_force", None) or {}).values())):
        from engine.agents.strategy.selector import plan as selector_plan
        turn.strategy_plan = await _timed(turn, "selector", selector_plan.plan_turn(services, turn, request,
                                                                                     routing_part))
    turn.turn_strategies = await _timed(turn, "strategies", strategy_overrides.begin_turn(
        services, turn.model, turn.coding_task, turn.user_text, request.harness, turn.recorder,
        harness=getattr(turn.strategy_plan, "harness", None)))
    turn.lean = turn.turn_strategies.profile == harness_profile.LEAN
    # agent.coding_lean_mode (engine/agents/loop/lean_mode.py): the lean profile's turn with three tools and a short
    # prompt, the verification level kept (baseline and impact tests)
    turn.lean_mode = lean_mode.applies(turn, request, services.settings.agent)
    if turn.lean_mode:
        turn.lean = True
        if turn.recorder is not None:
            turn.recorder.decision("lean_mode", "lean coding mode: terminal, editor, finish")
    elif turn.lean and turn.turn_strategies.cap_verification:
        turn.tool_context.verification_level = harness_profile.capped_level(turn.tool_context.verification_level)
    if turn.recorder is not None:
        turn.recorder.context = turn.tool_context
        if turn.turn_kind is not None:
            conversation_detection.record(turn.recorder, turn.turn_kind)
            conversation_detection.show_on_turn(turn.recorder, turn.turn_kind, services.settings)   # label + thumbs
        turn.recorder.decision("verification_level", f"verification {turn.tool_context.verification_level}",
                               level=turn.tool_context.verification_level, coding=turn.coding_task, plan=turn.plan_turn)
    if turn.conversation_turn:                          # visible only: the prompt does not change
        await emit(stream_events.status(msg("Conversation: answering without exploring the project")))
    if services.checkpoints:
        checkpoint_number = services.checkpoints.begin(conversation_id, turn.user_text)   # restore point of this turn
        if turn.recorder is not None:
            turn.recorder.set_part("checkpoint", {"id": checkpoint_number})
    try:                                                            # after a restart: the open items come back
        restore_todos(getattr(services, "task_store", None), conversation_id)
    except Exception as exc:
        logger.warning("Todo list not restored: %s", exc)
    TODO_STORE.begin_turn(conversation_id)                          # todo list: finished items are dropped
    if hasattr(services.permissions, "begin_turn"):
        services.permissions.begin_turn(conversation_id)            # "this command / this turn" grants end
    # probes left in the project: flagged at the end
    await asyncio.to_thread(scratch.begin_turn, turn.tool_context)
    # chat_start / prompt_submit hooks (engine/agents/chat/turn_hooks.py): none configured = nothing runs
    stopped_by_hook = await _timed(turn, "hooks", turn_hooks.at_turn_start(
        services, turn.tool_context, turn.user_text, turn.previous_user_at is None, notes=turn.hook_notes))
    if stopped_by_hook:
        await emit(stream_events.error(stopped_by_hook))
        turn.run_status, turn.run_detail = runs.ERROR, "stopped by a prompt_submit hook"
        return False
    if turn.coding_task and not turn.plan_turn and turn.project_root is not None and turn.learn \
            and getattr(services.settings.agent, "learn_from_user_edits", False) and services.checkpoints:
        # agent.learn_from_user_edits (off: nothing runs): the lines CarlEgid wrote that the user rewrote or undid
        from engine.coding.knowledge import user_edit_learning
        turn.user_edits = await _timed(turn, "user_edits", asyncio.to_thread(
            user_edit_learning.at_turn_start, services, conversation_id, turn.project_root, turn.user_text))
    # The request is embedded ONCE (one batched call); tools, memories, skills and documents reuse the vector. A
    # desktop request looks none of them up (desk_turn.py, tools.py): no embedding (measured: 4.2 s)
    if turn.desk_turn is None:
        capped = turn.coding_task and getattr(services.settings.agent, "coding_embed_wait_cap", False) is True
        from engine.llm.backends.embed_guard import CODING_WAIT_S
        await _timed(turn, "embed", runner._embed_turn_text(turn.user_text, **({"wait_s": CODING_WAIT_S} if capped else {})))
    _report(turn)
    return True


async def _desktop_instant(runner: "ChatRunner", turn: TurnState) -> bool:
    """An instant desktop command, done and answered (engine/tools/desktop/instant.py). desktop_agent.enabled off:
    nothing is imported nor read, the turn is exactly as before."""
    if getattr(getattr(turn.services.settings, "desktop_agent", None), "enabled", False) is not True:
        return False
    from engine.tools.desktop import note_commands
    if await note_commands.answer(runner, turn):          # DESK-13: "ricorda per <program>: ..." kept, no model
        return True
    from engine.tools.desktop import instant
    return await instant.answer(runner, turn)


def _program_effort(turn: TurnState, request) -> None:
    """
    An AUTOMATIC "fast" effort of a program request or of a follow-up of its task becomes "normal"
    (agent.program_request_min_effort): fast thinks never, caps the turn at 8 steps, skips the analysis and routes to
    the
    fast model, so a short "do it in python" was starved. An effort the user chose (or /fast) is left as it is.
    """
    if turn.effort_decision is None or request.effort != "fast" or getattr(request, "fast_mode", False):
        return
    if not getattr(turn.services.settings.agent, "program_request_min_effort", True):
        return
    if not (is_program_request(turn.user_text) or _program_follow_up(turn, need_tools=False)):
        return
    request.effort = "normal"
    if turn.recorder is not None:
        turn.recorder.decision("program_effort", "automatic fast effort raised to normal: a program task",
                               effort="normal", was="fast")


def _tell_request_kind(turn: TurnState) -> None:
    """The kind of this turn's answer for the model backends (engine/agents/strategy/output_kind.py), only with
    llamacpp.speculation_per_turn or llamacpp.draft_rule on; set in the turn's task, so its requests (and child tasks)
    carry it."""
    settings = getattr(turn.services.settings, "llamacpp", None)
    if not (getattr(settings, "speculation_per_turn", False) or getattr(settings, "draft_rule", False)):
        return
    from engine.agents.strategy import output_kind
    from engine.llm.context import request_kind

    follow_up = bool(turn.program_origin) and turn.program_origin.strip() != (turn.user_text or "").strip()
    request_kind.set_kind(output_kind.of_turn(
        coding=turn.coding_task, plan=turn.plan_turn, program_follow_up=follow_up, user_text=turn.user_text,
        attached=bool(getattr(turn.request, "attachment_ids", None)), program=is_program_request(turn.user_text)))


def _program_follow_up(turn: TurnState, need_tools: bool = True) -> str:
    """The program request a follow-up of its task carries on ("run it" after "do it in python":
    engine/coding/turn/program_task.py, agent.program_request_follow_ups); "" for every other turn. The chat's messages
    are read only when the message itself reads as a follow-up. need_tools False: before routing (no model yet)."""
    agent = turn.services.settings.agent
    if not ((not need_tools or turn.model.has_tools) and getattr(agent, "program_request_follow_ups", True)
            and program_task.follow_up(turn.user_text)):
        return ""
    try:
        said = [str(m.get("content") or "") for m in chat_messages(turn.services, turn.conversation_id)
                if m.get("role") == "user" and not m.get("step_note")]
    except Exception as exc:                            # a help: the turn goes on as an ordinary one
        logger.debug("Program follow-up not read: %s", exc)
        return ""
    if said and said[-1].strip() == turn.user_text.strip():
        said = said[:-1]                                # the message of this turn itself
    return program_task.carried(said, turn.user_text, int(getattr(agent, "program_request_follow_up_turns", 3))) or ""


async def _slash_invocation(runner: "ChatRunner", turn: TurnState):
    """
    The skill or file command the message invokes (engine/agents/custom/slash_invocation.py): its model when it is
    installed, and its request as the text the routing, the tools and the memories of the turn read.
    """
    request = turn.request
    if request.restricted or not (turn.user_text or "").lstrip().startswith("/"):
        return None
    from engine.agents.custom import slash_invocation

    invocation = await asyncio.to_thread(slash_invocation.resolve, turn.services, turn.user_text,
                                         runner._code_folder(turn.conversation), request.restricted)
    if invocation is None:
        return None
    if invocation.model:
        info = await turn.services.models.get(invocation.model)
        if info is not None and info.source in ("ollama", "steered", "llamacpp"):
            request.model = invocation.model             # the command's model; an unknown name is ignored
    turn.user_text = invocation.prompt or turn.user_text
    if turn.recorder is not None:
        turn.recorder.decision("slash_invocation", f"/{invocation.name} ({invocation.kind})", name=invocation.name,
                               invoked=invocation.kind, tools=list(invocation.allowed_tools or []))
    await turn.emit(stream_events.status(msg("Running /{name}", name=invocation.name)))
    return invocation


async def _timed(turn: TurnState, name: str, awaitable):
    """An awaited step of the preparation timed (I219-5: the report saw a preparation of 274 s with no culprit):
    turn.prepare_s[name] for the turn's trace, PHASES "turn.prepare.<name>" for the read-out."""
    started = time.perf_counter()
    try:
        return await awaitable
    finally:
        took = time.perf_counter() - started
        turn.prepare_s[name] = round(took, 3)
        PHASES.add(f"turn.prepare.{name}", took)


def _report(turn: TurnState) -> None:
    total = sum(turn.prepare_s.values())
    if total >= SLOW_PREPARE_S:
        slowest = sorted(turn.prepare_s.items(), key=lambda item: -item[1])[:4]
        logger.info("Turn preparation %.1f s: %s", total, ", ".join(f"{name} {s:.1f} s" for name, s in slowest))
