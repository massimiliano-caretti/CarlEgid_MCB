"""
Phase 3 of a chat turn: context and prompt (engine/agents/chat/turn_phases/).

gather_context: instruction packs and playbooks, the measured model profile and examples, the turn notes (hints,
documents, speech, presence, environment, user actions) and the context budget shared by memories, skills,
documents and the repo map.

plan_prompt: the prompt builder (the chat's stable snapshot, D85: decided once per turn at the loop's first
request, byte-identical between the requests of the turn), the tools fitted to a small context, the turn's
classification record, the reply reserve, the planned context and the short-term summary.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
from dataclasses import replace as dataclass_replace
from typing import TYPE_CHECKING, Any

from engine.agents.loop import adaptive_thinking, context_budget, thinking_budget
from engine.agents.virtual_context import decisions, situation
from engine.domains.framework import playbooks as domain_playbooks
from engine.agents.chat import continuity
from engine.core import persons

from engine.agents.prompts.instruction_packs import pack_section
from engine.agents.modes.intent_enforcement import READ_ONLY_TURN_NOTE
from engine.agents.tool_choice import toolbox as project_toolbox
from engine.agents.prompts.prompts import PromptContext, PromptParts, build_orchestrator_prompt
from engine.agents.prompts.prompt_snapshot import VOLATILE_FIELDS
from engine.agents.tool_choice.few_shot import few_shot_section
from engine.agents.prompts.prompt_fragments import coding_fragment_section
from engine.agents.prompts.caller_instructions import with_caller_section, with_model_section
from engine.llm.catalogue import model_families
from engine.agents.modes.documents_only import update_documents_only
from engine.agents.modes import investigation_turn
from engine.agents.modes.hints import update_hints_mode, with_hints_note
from engine.coding.turn import conversation_detection
from engine.agents.custom import turn as custom_turn
from engine.agents.specialists.specialists import specialist_summaries
from engine.agents.runs import compact_history
from engine.agents.runs.transcripts import PersistentTranscript
from engine.agents.tool_choice import workflow_examples
from engine.agents.tool_choice.tool_selector import displacement
from engine.agents.strategy import turn_classification as turn_classes
from engine.agents.strategy.strategy_overrides import agent_of
from engine.llm.catalogue import model_card
from engine.llm.catalogue.model_registry import runs_locally
from engine.integrations.editor_context import same_project
from engine.core import stream_events
from engine.core.i18n import msg
from engine.llm.context.context_builder import expected_reply_tokens
from engine.memory import upcoming, where_now
from engine.assistant.scheduler import asked_callback
from engine.memory.skill_library import skills_prompt_section
from engine.assistant.style import assistant_identity, plain_talk, program_content
from engine.coding.turn import program_task
from engine.agents.prompts import program_steering
from engine.agents.intent import one_turn_format, readings_note
from engine.agents.chat.turn_phases.state import TurnState
from engine.agents.chat.request import frozen_index
from engine.core.service_views import ConversationStorage, MemoryKnowledge, Presence, SettingsView

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger("engine.agents.chat.runner")       # the turn's own log lines keep their logger name

# Per-chat state kept in memory for the most recent chats only (deleted chats do not accumulate)
MAX_TRACKED_CHATS = 256

# The optional features' modules of the turn note, imported at their first use (I217 M3): a turn that needs none of
# them (no voice, no domain agents) never loads speech or the Presence agent; still names of
# this module (PEP 562), so `context.here_now` and a test's patch of it work as before
_LAZY = {"speech_override": "engine.assistant.speech.speech_override",
         "here_now": "engine.domains.everyday.presence.here_now"}



def user_gender(services: ConversationStorage, user_id: str | None) -> str:
    """The account's gender (masculine / feminine / neutral; "" = not chosen, no account): live 2026-11-06 15:21 "come
    se fossimo unite" to a man - the prompt never said who the person is grammatically."""
    users = getattr(services, "users", None)
    if not user_id or users is None:
        return ""
    try:
        return str((users.get(user_id) or {}).get("gender") or "")
    except Exception:                                  # a gender is a help: the turn goes on without it
        return ""

def __getattr__(name: str):
    if name in _LAZY:
        module = importlib.import_module(_LAZY[name])
        globals()[name] = module
        return module
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _optional(name: str):
    """One of the _LAZY modules, read through this module (imported now when it was not)."""
    return getattr(sys.modules[__name__], name)


async def _presence_note(services: Presence, request, turn: TurnState) -> str:
    """"Here and now" of the Presence agent: a domain agent, so only with the agents feature (off: "")."""
    from engine.core.features import active

    if "agents" not in active(services.settings):
        return ""
    from engine.domains.everyday.presence import irony_context     # only with the feature: a minimal engine never loads it

    build = (_optional("here_now").for_turn, services, request, turn.user_text, turn.coding_task, turn.plan_turn)
    if irony_context.rules_of(services):          # R29.4 reads the chat and the cue lists: off the event loop
        return await asyncio.to_thread(*build, self_active=bool(turn.self_note), model=turn.model)
    return build[0](*build[1:], self_active=bool(turn.self_note), model=turn.model)


def _net_blocked_note(request) -> str:
    """The WEB button is red for this turn's user (engine/core/platform/net_block.py): why no tool goes online."""
    from engine.core.platform import net_block
    if not net_block.blocked_for(request.user_id):
        return ""
    from engine.agents.loop.tools import NET_BLOCKED_TURN_NOTE
    return NET_BLOCKED_TURN_NOTE


def _agents_blocked_note(request) -> str:
    """The Agenti button is red for this turn's user (engine/core/platform/agents_block.py): why no agent starts."""
    from engine.core.platform import agents_block
    return agents_block.turn_note(request.user_id)


def _desktop_note(services: SettingsView, conversation_id: str) -> str:
    """The chat's Desktop mode (desktop_agent.enabled, the chip on): its mode and what the desktop tools may do. Off,
    nothing is imported; on, the chips saved across restarts are read (chat_store.py, stdlib only) and the desktop
    tools' module only in a chat with the chip on."""
    if getattr(getattr(services.settings, "desktop_agent", None), "enabled", False) is not True:
        return ""
    from engine.tools.desktop import chat_store
    chat_store.bind(services.settings)
    if not chat_store.on(conversation_id):
        return ""
    from engine.tools.desktop.chat_desktop import turn_note
    note = turn_note(conversation_id)
    if getattr(services.settings.desktop_agent, "streaming_planner", False) is True:   # DESK-11: the step format
        from engine.tools.desktop.plan_turn import TURN_NOTE
        note = f"{note}\n{TURN_NOTE}" if note else TURN_NOTE
    from engine.tools.desktop import app_context       # DESK-13: the owner's desktop instructions ("" without)
    return "\n".join(part for part in (note, app_context.turn_note(conversation_id, services.settings)) if part)


def _stray_note(runner: "ChatRunner", turn: TurnState) -> str:
    """The stray-message note of the turn (agent.stray_message_check; off or nothing to say: "")."""
    from engine.agents.intent import stray_turn
    from engine.memory.correction_learner import clean_user_text

    try:
        return stray_turn.for_turn(turn.services, runner.task_store, turn, clean_user_text(turn.user_text))
    except Exception as exc:                           # a help: never breaks the turn
        logger.warning("Stray-message check failed: %s", exc)
        return ""


def _unanswered_note(turn: TurnState) -> str:
    """The person's messages left unanswered, in a personal turn only (chat/unanswered.py; else "")."""
    if not turn.self_note or turn.coding_task or turn.plan_turn:
        return ""
    from engine.agents.chat import unanswered
    from engine.memory.correction_learner import clean_user_text

    return unanswered.for_turn(turn.services.conversations, turn.conversation_id, clean_user_text(turn.user_text))


def _coding_switch(services: SettingsView, turn: TurnState, name: str) -> bool:
    """A prompt switch of the coding turns (the model's override wins); always False outside them."""
    return bool(turn.coding_task and getattr(agent_of(services.settings), name, False))


def _prompt_diet(services: SettingsView, turn: TurnState) -> bool:
    """agent.prompt_diet for the turn's model (engine/coding/assist/prompt_diet.py); always False outside coding turns."""
    if not turn.coding_task:
        return False
    from engine.coding.assist.prompt_diet import wanted_for_turn
    return wanted_for_turn(services, True, turn.model)


async def gather_context(runner: "ChatRunner", turn: TurnState) -> None:
    services, request, conversation_id = turn.services, turn.request, turn.conversation_id
    from engine.agents.chat.turn_phases.prepare import _timed     # every await timed (turn.prepare_s, PHASES)
    # the account's home folder (engine/storage/media_home.py; CarlEgid's own without a legacy profile)
    persons.speak_as(persons.speaker_of(services.settings.paths.data_dir, request.user_id))
    from engine.core.awareness.calendar_names import dates_in

    dates_in(request.language)                             # every date of this turn's prompt and notes in its language
    turn.available_models = [m.name for m in turn.all_models if runs_locally(m) and "embed" not in m.name]
    turn.transcript = PersistentTranscript(services, conversation_id)
    turn.transcript.preserve_reasoning = bool(request.preserve_reasoning)   # the chat's option (UNS-13; off = stripped)
    turn.location = await _timed(turn, "location", services.location.current())          # always from the cache (refreshed in the background)
    turn.editor = services.editor.current(request.user_id) if turn.coding_task and not request.restricted else None
    if turn.editor is not None and not same_project(turn.editor, turn.project_root):
        turn.editor = None                                     # another project: the model would go and work there
    # Specialised instructions: the pack relevant to the request enters the context of the turn automatically
    turn.packs = services.instruction_packs
    # Packs, playbooks and agent offers share one gate (a model with tools), whatever the effort
    turn.matched_packs = turn.packs.match(turn.user_text) \
        if turn.packs and turn.model.has_tools and turn.desk_turn is None else []    # a desktop request: none
    if turn.language_pack is not None and turn.model.has_tools:
        # The language pack's guide (config/instruction_packs/languages): only in its projects, by keyword
        from engine.coding.language_packs.guides import with_guide
        turn.matched_packs = with_guide(turn.matched_packs, turn.language_pack, turn.user_text)
    # A program turn: the generate_image procedure is not its pack (agent.program_request_soft_image_guide, off)
    turn.matched_packs = program_steering.packs(services.settings, turn, turn.matched_packs)
    # Scientific domain of the turn (engine/domains/framework/playbooks.py): its method guide joins the specialised
    # instructions; no domain = "" and None (prompt unchanged)
    domain_section, turn.domain_turn = await _timed(turn, "playbooks", domain_playbooks.for_turn(
        services, conversation_id, turn.user_text, active=turn.model.has_tools))
    # A playbook and an agent offer never together: the offered agent computes, the playbook would say "compute
    # it yourself with library X" (the offer wins; the domain's result checks stay)
    turn.playbook_dropped = bool(domain_section) and not turn_classes.without_offers(domain_section, turn.on_demand_note)
    domain_section = turn_classes.without_offers(domain_section, turn.on_demand_note)

    # prompt / tool-call profile; small models: examples
    family = model_families.profile_for(turn.model, services.settings)
    # Measured on this machine (engine/llm/catalogue/model_card.py): a model whose tool calls are often
    # invalid gets the examples, the workflow example and every repair format; unmeasured = as before
    turn.measured = await _timed(turn, "model_card", model_card.measured_weak(services, turn.model.name)) \
        if turn.model.has_tools \
        else model_card.MeasuredProfile()
    turn.few_shot = "" if turn.lean else few_shot_section(
        turn.model, turn.coding_task, getattr(services.settings.agent, "few_shot_max_params_b", 0),
        family.few_shot_rules, turn.measured.weak)
    turn.hints_note = update_hints_mode(services.conversations, turn.conversation, request.hints)
    # "Documents only" switch and the standing instructions of the chat's document collection: turn note too
    documents_note = update_documents_only(services.conversations, turn.conversation, request.documents_only)
    collection_note = runner._collection_note(turn.conversation, request.user_id, request.knowledge_collection)
    # "Speak shorter" said in a voice conversation (engine/assistant/speech/speech_override.py): voice turns only
    speech_note = _optional("speech_override").turn_note(turn.conversation, request.voice_mode) \
        if request.voice_mode else ""                         # turn_note: "" outside a voice turn
    turn.self_note, turn.continuity_line = continuity.for_turn(services, conversation_id,      # off: as before
                                                               turn.coding_task or turn.plan_turn, turn.self_note)
    if not (turn.coding_task or turn.plan_turn):             # what is coming: the time orientation of the turn note
        callback_line = asked_callback.for_turn(services, request, conversation_id)    # a callback asked, with a time
        reminder_line = "" if callback_line else _asked_reminder(services, request, conversation_id)    # or none
        turn.upcoming_line = "\n".join(line for line in (upcoming.for_turn(services, request), callback_line,
                                                          reminder_line) if line)
        turn.told_location = where_now.for_turn(services, request, turn.location)     # he said where he is
    # /investigate, or an investigation open in this chat: the method and the notebook's summary, and its tool
    investigation_note = investigation_turn.for_turn(services, turn)
    # "Here and now" of the Presence agent (engine/domains/everyday/presence/here_now.py, presence.here_and_now; off = "")
    presence_note = await _timed(turn, "presence", _presence_note(services, request, turn))
    # R15.1 the situation model of a personal chat (engine/agents/virtual_context/situation.py): what is still open
    # in the turn note, the record of the dropped part next to the summary; off = "" and the window as before
    turn.transcript.pin_situation = situation.applies(services.settings, request, turn.coding_task, turn.plan_turn)
    # A coding / plan session: the decisions and their reasons of the dropped part after the summary (decisions.py)
    turn.transcript.pin_decisions = decisions.applies(services.settings, turn.coding_task, turn.plan_turn)
    # A program request outside a code folder: its own short window (agent.program_request_compact_context, off = None)
    compact = compact_history.for_turn(services.settings, turn.program_request, turn.project_root is not None,
                                       turn.plan_turn)
    if compact is not None and hasattr(turn.transcript, "compact_history"):
        turn.transcript.compact_history = compact
    situation_note = await _timed(turn, "situation", asyncio.to_thread(
        situation.for_turn, services, request, conversation_id, turn.coding_task, turn.plan_turn)) \
        if turn.transcript.pin_situation else ""                       # PERF1: 70-650 ms
    # A piece for other people (SG-10): its audience fitted, one correctable line outside it (agent.written_for)
    from engine.agents.intent.written_for import turn as written_for  # loaded at the first turn, not at start-up
    turn.written_for = written_for.for_turn(services.settings, request, turn, services.conversations, conversation_id)
    # A rule in the user's message: saved before the answer, which confirms it (correction_learner/early.py)
    rule_note = await _timed(turn, "rule_note", runner._rule_note_before_answer(turn))
    # A message that may be a mistake ("CARLEGID_CODING" mid-task): one question, or its answer (intent/stray_turn.py)
    stray_note = _stray_note(runner, turn)
    # A personal message whose answer never reached the person (interrupted): answered in this reply too (24 Nov)
    unanswered_note = _unanswered_note(turn)
    # Family prompt-style hint: in the note of the turn (dynamic part), never in the stable prompt
    turn.hints_note = "\n\n".join(note for note in (turn.hints_note, rule_note, stray_note, unanswered_note,
                                                    investigation_note,
                                                    documents_note,
                                                      collection_note, speech_note,
                                                    model_families.turn_hint(turn.model, services.settings),
                                                    displacement.note(   # a 3D video: Blender's tool (or "")
                                                        turn.user_text, [t.name for t in turn.tools or []],
                                                        turn.coding_task),
                                                    READ_ONLY_TURN_NOTE if turn.read_only_request else "",
                                                    _net_blocked_note(request),
                                                    _agents_blocked_note(request),
                                                    _desktop_note(services, conversation_id),   # DESK (off: "")
                                                    project_toolbox.READ_ONLY_PROJECT_NOTE
                                                    if turn.project_read_only and not turn.read_only_request else "",
                                                    conversation_detection.CONVERSATION_NOTE
                                                    if turn.conversation_turn else "", turn.on_demand_note,
                                                    presence_note,
                                                    _name_note(services.conversations, services.long_term_memory,
                                                               request, conversation_id),
                                                    plain_talk.used_note(   # B2 (off: "")
                                                        services, request, turn.coding_task, turn.plan_turn,
                                                        turn.agent_def, conversation_id), situation_note,
                                                    program_content.note(   # a program's length is its own (C)
                                                        services, request, turn.coding_task, turn.plan_turn,
                                                        turn.agent_def, turn.program_request),
                                                    program_task.picture_hint(   # craft of a picture (off: "")
                                                        services.settings, turn.program_request, turn.program_origin),
                                                    *program_steering.notes(services.settings, turn),   # off: none
                                                    readings_note.note(   # two readings (off: "")
                                                        services.settings, request, turn, services.conversations,
                                                        conversation_id),
                                                    compact_history.NOTE
                                                    if getattr(turn.transcript, "compact_history", None) else "",
                                                    one_turn_format.note(   # launch report 4 (off: "")
                                                        services.settings, request, turn.user_text,
                                                        services.conversations, conversation_id),
                                                    written_for.note(turn.written_for))   # SG-10 (none: "")
                               if note)
    # Coding on a project: installed versions / package managers, in the turn note once per chat (prefix stable)
    turn.environment_note = await _timed(turn, "environment", runner._environment_note(
        conversation_id, turn.project_root, turn.language_pack)) \
        if turn.coding_task else ""
    # A chat bound to a remote workspace: the turn note says where its files and commands are (engine/coding/remote)
    if turn.tool_context is not None and turn.tool_context.remote is not None:
        from engine.coding.remote.binding import turn_note as remote_note
        turn.environment_note = "\n\n".join(n for n in (remote_note(turn.tool_context.remote), turn.environment_note) if n)
    # "To do for you": open items of the user on the first turn of a chat or when asked "what's left?"; a coding turn
    # (agent.coding_no_personal_context) only when asked (night trial 2026-12-20: ~3,000 characters of unrelated to-do
    # items, with sudo commands, in the first prompt of a refactor task)
    turn.user_actions_note = runner._user_actions_note(
        request, turn.conversation, turn.user_text, turn.previous_user_at,
        unsolicited=not _coding_switch(services, turn, "coding_no_personal_context"))
    turn.instructions_section = "\n\n".join([pack_section(pack) for pack in turn.matched_packs]
                                            + ([domain_section] if domain_section else []))
    # Context budget of the turn (engine/agents/loop/context_budget.py): memories, skills, documents and repo map share
    # one budget scaled to the context window; the other dynamic sections are never dropped (counted only)
    # Small model, coding: one similar verified workflow, a low-priority candidate (P21, agent.workflow_examples;
    # off = not looked up, the prompt as before)
    workflow_example = await _timed(turn, "workflow_example", workflow_examples.lookup(
        services, turn.model, request, turn.user_text, turn.coding_task, turn.measured.weak)) \
        if workflow_examples.enabled(services.settings) and not turn.lean else None
    turn.budgeted = runner._budget_context(
        turn.model, context_budget.turn_kind(turn.coding_task, turn.complex_task, turn.deep),
        turn.relevant_memories, turn.skills, turn.document_hits, turn.code_map,
        memory_floor=context_budget.HIGH_SIMILARITY if _coding_switch(services, turn, "coding_no_personal_context") else 0,
        protected=[turn.environment_note, turn.user_actions_note, turn.instructions_section,
                   turn.editor.describe() if turn.editor else "",
                   services.working_memory.active(conversation_id, request=turn.user_text) or ""],
        workflow_example=workflow_example)
    budgeted = turn.budgeted
    turn.relevant_memories, turn.skills, turn.documents, turn.code_map = (budgeted.memories, budgeted.skills,
                                                                          budgeted.documents, budgeted.repo_map)
    # The automatic excerpts are fenced; suspicious ones escalate the sensitive actions (fixed before the 1st request)
    if turn.documents and services.guard.for_conversation(conversation_id).observe_document_context(turn.documents):
        logger.warning("Possible instruction injection in the automatic document excerpts")
    if workflow_example:
        if turn.budgeted.workflow_example:               # in the turn note (dynamic part), fixed for the whole turn
            turn.hints_note = "\n\n".join(note for note in (turn.hints_note, turn.budgeted.workflow_example) if note)
        if turn.recorder is not None:
            turn.recorder.decision("workflow_example", f"similar verified workflow, similarity {workflow_example[1]:.2f}",
                                   similarity=round(workflow_example[1], 3), kept=bool(turn.budgeted.workflow_example))



def _name_note(conversations, long_term_memory, request, conversation_id) -> str:
    """The last answers said the person's name: not in this one (engine/assistant/style/name_use.py)."""
    from engine.assistant.style import name_use
    try:
        index = long_term_memory.index_text(request.user_id) if request.use_memory else ""
    except Exception:
        index = ""
    return name_use.name_note(conversations, conversation_id, name_use.first_name(request.user_display_name, index))


async def plan_prompt(runner: "ChatRunner", turn: TurnState) -> None:
    services, request, emit, conversation_id = turn.services, turn.request, turn.emit, turn.conversation_id
    from engine.agents.chat.turn_phases.prepare import _timed     # every await timed (turn.prepare_s, PHASES)
    # Read once per turn: the stable prompt stays byte-identical between the requests of the turn
    user_instructions = runner._instructions_for(request.user_id, frozen=request.freeze_memory,
                                                 restricted=request.restricted)
    # Run page: exactly which instruction files this turn's prompt carries (the prompt does not change)
    runner._record_instruction_files(turn.recorder, turn.chat_files, turn.project_files, user_instructions, request)

    def prompt_context() -> PromptContext:
        return PromptContext(
            model_name=turn.model.name, model_has_vision=turn.model.has_vision, model_has_tools=turn.model.has_tools,
            workspace=turn.tool_context.workspace, computer_access=turn.tool_context.computer_access,
            restricted=request.restricted,
            specialists={**specialist_summaries(), **turn.custom_delegates}, available_models=turn.available_models,
            user_instructions=user_instructions,
            memory_index=frozen_index(services.long_term_memory.index_text(request.user_id),
                                      request.freeze_memory) if request.use_memory else "",
            user_display_name=request.user_display_name, user_gender=user_gender(services, request.user_id),
            relevant_memories=turn.relevant_memories,
            # a finished task's plan is not, nor one this turn's request has clearly left
            working_memory=services.working_memory.active(conversation_id, request=turn.user_text),
            conversation_summary=services.short_term_memory.dated(conversation_id, turn.transcript.conversation_summary),
            complex_in_note=bool(getattr(services.settings.agent, "stable_prompt_per_chat", True)),
            calendar_known=turn_calendar.get("known", False),
            profile_directives=turn.profile.directives,
            conversation_created_at=turn.conversation["created_at"], previous_user_message_at=turn.previous_user_at,
            location_summary=turn.told_location or turn.location.short(), continuity_line=turn.continuity_line,
            upcoming_line=turn.upcoming_line,
            complex_task=turn.complex_task,
            skills_section=skills_prompt_section(turn.skills, inline=turn.budgeted.inline_skill),
            documents_section=turn.documents,
            project_section=runner._project_section(turn.conversation),
            coding_task=turn.coding_task, project_root=turn.project_root, project_notes=turn.project_notes,
            repo_map=turn.code_map,
            chat_notes=turn.chat_notes,
            extra_folders=turn.extra_roots, worktree_note=turn.worktree_note,
            editor_context=turn.editor.describe() if turn.editor else "",
            reply_language=request.language or "en",
            instructions_index=turn.packs.index_text() if turn.packs else "",
            instructions_section=turn.instructions_section,
            plan_mode=turn.plan_turn,
            few_shot=turn.few_shot,
            no_personal_context=_coding_switch(services, turn, "coding_no_personal_context"),
            short_coding_method=_coding_switch(services, turn, "coding_short_method"),
            prompt_diet=_prompt_diet(services, turn),        # agent.prompt_diet (off): no general method
            coding_fragment=coding_fragment_section(getattr(services.settings.agent, "coding_prompt_fragment", ""))
            if turn.coding_task and not turn.lean else "",
            lean=turn.lean,
            lean_mode=turn.lean_mode,
            edit_tools=tuple(getattr(turn.edit_format, "tools", None) or ()),
            environment_note=turn.environment_note,
            user_actions_note=turn.user_actions_note,
            # the agent's section, the request's instructions (carlegid --system-prompt: caller_instructions.py), then
            # the owner's base instructions for this model (caller_instructions.py; none by default)
            agent_section=with_model_section(with_caller_section(custom_turn.agent_prompt_section(
                turn.agent_def, custom_turn.preloaded_skills(services, turn.agent_def, turn.project_root)
                if turn.agent_def is not None else ""),
                                                                 request.system_prompt_append),
                                             services.settings, turn.model.name),
            # how CarlEgid speaks of itself
            **assistant_identity.prompt_fields(services, request, turn.coding_task, turn.plan_turn, turn.agent_def),
        )

    # Short-term memory: the stored summary of the part of the chat outside the window (no model call here:
    # it is updated after the answer, in the background), with the same context and window as the steps
    # D85: the stable part is the chat's snapshot (engine/agents/prompts/prompt_snapshot.py); changes of the memory
    # index, language, complex-task mode and project notes go in the turn note. Decided once per turn, at the
    # loop's first request (after the summary of this turn start); first_parts is a preview for sizing only
    snapshot_key = (conversation_id, turn.model.name)
    snapshot_flags = (bool(request.use_memory), bool(request.freeze_memory), bool(turn.project_notes))
    turn_snapshot: dict = {}
    turn_calendar: dict = {}

    def turn_prompt(commit: bool) -> PromptParts:
        stable_per_chat = getattr(services.settings.agent, "stable_prompt_per_chat", True)
        if commit and stable_per_chat and not turn_calendar:     # once per turn: its own note must not change later
            known = getattr(turn.transcript, "calendar_in_window", None)
            turn_calendar["known"] = bool(known and known(turn.model, request.language or "en"))
        live = prompt_context()
        if not stable_per_chat:
            return with_hints_note(build_orchestrator_prompt(live), turn.hints_note)
        if turn_snapshot:
            chosen = dataclass_replace(live, **turn_snapshot["values"], context_updates=turn_snapshot["updates"])
        else:
            resolution = runner._prompt_snapshots.resolve(
                snapshot_key, live, build_orchestrator_prompt, flags=snapshot_flags,
                note_frontier=runner._note_frontier(conversation_id, turn.model.name),
                window_cut=runner._window_cut(conversation_id, turn.model.name), commit=commit)
            chosen = dataclass_replace(resolution.context, context_updates=resolution.updates)
            if commit:
                turn_snapshot.update(values={name: getattr(resolution.context, name) for name in VOLATILE_FIELDS},
                                     updates=resolution.updates)
                if turn.recorder is not None:
                    turn.recorder.decision("stable_prompt", "system prompt snapshot taken" if resolution.refreshed
                                           else "chat's system prompt snapshot kept", refreshed=resolution.refreshed,
                                           updates=bool(resolution.updates))
        return with_hints_note(build_orchestrator_prompt(chosen), turn.hints_note)

    first_parts = turn_prompt(commit=False)
    if request.fixed_tools is None:
        # Small-context model: the least relevant optional tools are left out so the request fits its largest
        # context (engine/agents/tool_choice/tool_fit.py); a request that fits is unchanged
        tools_before_fit = turn.tools
        turn.tools = await _timed(turn, "fit_tools", runner._fit_tools(
            turn.model, first_parts, turn.user_text, turn.tools, conversation_id, turn.coding_task, turn.tool_context,
            turn.recorder, emit))
    else:
        tools_before_fit = turn.tools
    # One record of the turn's classification: one INFO line + the Run page (engine/agents/strategy/turn_classification.py)
    selector_provenance = getattr(services.tool_selector, "provenance", None)
    turn_classes.finish(
        turn.classification, kind=getattr(turn.turn_kind, "kind", "") or "", coding=turn.coding_task, plan=turn.plan_turn,
        read_only=turn.read_only_request or turn.project_read_only, packs=turn.matched_packs,
        playbooks=list(getattr(turn.domain_turn, "domains", None) or []), playbook_dropped=turn.playbook_dropped,
        offers=list(getattr(turn.delegation_turn, "offers", None) or []), gate=getattr(turn.delegation_turn, "gate", None),
        selected=selector_provenance(conversation_id)
        if callable(selector_provenance) and not turn.selection_skipped else None,     # skipped: every tool is the turn's
        tools_before_fit=tools_before_fit, tools=turn.tools, recorder=turn.recorder, services=services)
    # Same reply reserve as the steps of the agent loop (AgentLoop._reply_tokens): same window
    coding_predict = services.settings.agent.coding_options.get("num_predict") if turn.coding_task else None
    # thinking exactly as AgentLoop._think_mode decides it (adaptive thinking reserves for it too)
    think_mode = adaptive_thinking.think_mode(
        has_thinking=model_families.thinking_supported(turn.model, services.settings), coding=turn.coding_task,
        effort=request.effort,
        explicit_think=bool(request.think or turn.deep) and request.effort not in ("deep", "heavy"),
        adaptive_enabled=bool(getattr(services.settings.agent, "adaptive_thinking", True)),
        fast_mode=request.fast_mode,
        program=turn.program_request and bool(getattr(services.settings.agent, "program_request_thinking", True)))
    reply_tokens = expected_reply_tokens(
        coding=turn.coding_task, thinking=think_mode in (adaptive_thinking.ALWAYS, adaptive_thinking.ADAPTIVE),
        num_predict=turn.profile.options.get("num_predict") or coding_predict,
        tool_names=tuple(tool.name for tool in turn.tools),
        thinking_tokens=thinking_budget.reserve_tokens(services.settings.agent, turn.model, turn.coding_task))
    runner._reply_tokens[conversation_id] = reply_tokens
    runner._reply_tokens.move_to_end(conversation_id)
    while len(runner._reply_tokens) > MAX_TRACKED_CHATS:
        runner._reply_tokens.popitem(last=False)
    if turn.beside_slot_ctx:
        # 3a: a light turn in a parallel slot never grows the busy model's context (a reload): its tools are trimmed
        # to the light set, else it waits in the queue (engine/llm/residency/parallel_slot.py)
        from engine.llm.residency import beside_lane, parallel_slot
        turn.tools, fits, _need = parallel_slot.fit_light_tools(
            turn.model.name, turn.beside_slot_ctx, turn.tools,
            lambda tools: runner._indispensable_context(turn.model, first_parts, tools, reply_tokens))
        if not fits:
            await beside_lane.leave_slot(runner, turn, request, emit)
    num_ctx, reserved = await _timed(turn, "planned_context", runner._planned_context(
        turn.model, first_parts, turn.tools, reply_tokens))
    await _timed(turn, "summary", turn.transcript.prepare_summary(turn.model, first_parts.stable, num_ctx,
                                                                  reserved_tokens=reserved))
    if getattr(turn.transcript, "folded_messages", 0) and \
            getattr(getattr(services.settings, "memory", None), "fold_notice", True):
        # Visible only (a status of the chat): the prompt is exactly the one without the notice
        await emit(stream_events.status(msg("Older messages folded into the summary")))

    async def build_prompt() -> PromptParts:
        return turn_prompt(commit=True)
    turn.build_prompt = build_prompt


def _asked_reminder(services: MemoryKnowledge, request: Any, conversation_id: str | None) -> str:
    """"Remind me now and then that ...": saved before the answer (engine/memory/user_actions/asked.py, lazy)."""
    from engine.memory.user_actions import asked

    return asked.for_turn(services, request, conversation_id)
