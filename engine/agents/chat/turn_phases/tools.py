"""
Phase 2 of a chat turn: tool selection (engine/agents/chat/turn_phases/).

The independent lookups run together (tools, memories, models, skills, documents, project and chat notes, repo map),
then the tool list is narrowed in a fixed order: custom assistant / agent allowlists, plan mode, project and media
tools, the language pack, fixed tools, previews, the lean profile, read-only requests and project presets, the
toolbox, agents offered on demand, delegation resume.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from engine.domains.framework import on_demand
from engine.agents.strategy import harness_profile
from engine.agents.strategy.strategy_overrides import agent_of
from engine.agents.tool_choice.tool_selector.coding_base import is_large_project, lean_wanted
from engine.assistant.media_player import with_media_tools
from engine.assistant.artifacts import chat_turn as open_artifact, proactive, turn_intent as artifact_intent
from engine.agents.modes.plan_mode import plan_tools
from engine.agents.prompts import program_steering
from engine.agents.modes.intent_enforcement import (contract_enabled, read_only_tools,
                                              read_only_turn)
from engine.agents.specialists.project_assistant import with_project_tools
from engine.coding import language_packs
from engine.coding.turn import work_question
from engine.coding.analysis.code_map import repo_map, turn_focus_files
from engine.coding.workspace.project import chat_notes_with_files, project_notes_with_files
from engine.agents.custom import turn as custom_turn
from engine.tools.framework.tool_variants import sync_tool_variants
from engine.agents.delegation import options as delegation_options
from engine.memory import agent_skills, reference_checks, state_memories, turn_recall
from engine.assistant.style import behavior_profiles
from engine.tools.orchestration.delegation import LIVE_RUN_PROPERTY, runs_at_work, with_resume
from engine.tools.orchestration.ask_user import with_previews as ask_user_previews
from engine.tools.code.worktree import with_exit_tool
from engine.agents.chat.turn_phases.state import TurnState
from engine.security.permissions.rule_sources import without_denied_tools
from engine.integrations import mcp_chat as chat_mcp, mcp_project as project_mcp
from engine.core import stream_events
from engine.core.i18n import msg
from engine.core.service_views import SettingsView

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner


async def _coding_switches(services: SettingsView, turn: TurnState) -> dict:
    """The selector's arguments of a coding turn from agent.coding_lean_tools and agent.coding_keyword_guard."""
    if not turn.coding_task:
        return {}
    agent = agent_of(services.settings)
    switches: dict = {}
    if getattr(agent, "coding_keyword_guard", False):
        switches["keyword_guard"] = True
    if lean_wanted(agent, getattr(turn, "model", None)):     # coding_lean_tools, or a small model (G1.11)
        switches["compact_base"] = True
        switches["large_project"] = await asyncio.to_thread(is_large_project, turn.project_root)
    return switches


def _extras_switch(services: SettingsView, request) -> dict:
    """{"extras": "core"} when the turn (request.tool_extras) or agent.tool_extras asks for the base set alone; {} =
    the selector's call exactly as before (I217 M0 e, the tool-count A/B)."""
    from engine.agents.tool_choice.tool_selector import EXTRAS_CORE, extras_mode

    setting = extras_mode(getattr(agent_of(services.settings), "tool_extras", None))
    return {"extras": EXTRAS_CORE} if extras_mode(getattr(request, "tool_extras", None), setting) == EXTRAS_CORE else {}


def _coding_offers_note(services: SettingsView, turn: TurnState) -> str:
    """The offered agents' note; in a coding turn (agent.coding_no_personal_context) not for a mere text similarity,
    the noise of the audit (a teacher agent on a bug fix): a mention, a file or a trigger ("my ESP32 sketch") stays."""
    if not (turn.coding_task and getattr(agent_of(services.settings), "coding_no_personal_context", False)):
        return turn.on_demand_note
    grounded = any(offer.reason != on_demand.R_SIMILARITY
                   for offer in getattr(turn.delegation_turn, "offers", None) or [])
    return turn.on_demand_note if grounded else ""


async def select_tools(runner: "ChatRunner", turn: TurnState) -> None:
    services, request, conversation_id = turn.services, turn.request, turn.conversation_id
    async def nothing() -> str:
        return ""

    async def relevant_skills() -> list:
        # Procedural memory: skills already developed and relevant to this task
        if request.freeze_memory or not turn.complex_task:
            return []
        found = await services.skills.search(turn.user_text, request.user_id) if services.skills else []
        # Portable SKILL.md folders of the project / home (agent.portable_skills): only the relevant ones,
        # name + description; no folder = `found` unchanged (engine/memory/agent_skills.py)
        return await agent_skills.with_agent_skills(services, found, turn.user_text, turn.project_root, request.restricted)

    sync_tool_variants(services)               # a settings change applies from this turn (tool_variants.py)
    if turn.project_root is not None:          # the folder's .mcp.json: asked once per version of the file (owner)
        await project_mcp.offer_project_servers(services, turn.tool_context, turn.project_root)
    if request.mcp_servers and not request.restricted:     # a script's own tools, for this chat's turn (mcp_chat.py)
        try:
            problem = await chat_mcp.register(services, conversation_id, chat_mcp.validated(request.mcp_servers))
        except ValueError as exc:                          # checked by the route; another caller's wrong value
            problem = str(exc)
        if problem:
            await turn.emit(stream_events.status(msg("The MCP servers of the request are not available: {problem}",
                                                     problem=problem)))
    # Coding: the edit tools of this model (block / diff format), decided at the chat's first coding turn
    turn.edit_format = None
    if turn.coding_task and hasattr(services.tool_selector, "edit_format_for"):
        from engine.coding.assist.edit_format import decide_for_model
        turn.edit_format = services.tool_selector.edit_format_for(
            conversation_id, lambda: decide_for_model(services, turn.model))
    # Repo map personalized towards the files of the turn (edited earlier in the chat, open in the editor)
    map_focus = turn_focus_files(services, conversation_id, request.user_id, request.restricted) \
        if turn.project_root and turn.coding_task else []
    # Independent lookups run together. Only the relevant tools (all together they would exceed the context window)
    async def no_notes() -> tuple[str, list]:
        return "", []

    async def none() -> list:
        return []

    # Work whose result would be thrown away is not done (I218 P1-5): fixed tools (API keys, channels) and a custom
    # assistant's own list replace the selection (its embedding request, the chat's sticky list); use_memory off
    # empties the memories (and the search would count them as used)
    turn.selection_skipped = request.fixed_tools is not None or bool(turn.profile.tools)
    coding_switches = await _coding_switches(services, turn)
    # A desktop request (desk_turn.py): its desktop tools in place of the selector, no memories, no documents (the
    # steps are the owner's own words; the request is not embedded either, prepare.py)
    desk = turn.desk_turn is not None and not turn.selection_skipped
    turn.selection_skipped = turn.selection_skipped or desk

    async def desk_tools() -> list:
        from engine.tools.desktop.desk_turn import DESK_TOOLS
        return services.tools.select(list(DESK_TOOLS), computer_access=turn.tool_context.computer_access)

    (turn.tools, turn.relevant_memories, turn.all_models, turn.skills, turn.document_hits,
     (turn.project_notes, turn.project_files), (turn.chat_notes, turn.chat_files), turn.code_map) = await asyncio.gather(
        desk_tools() if desk else none() if turn.selection_skipped else services.tool_selector.select(
            turn.user_text, turn.tool_context.computer_access, conversation_id=conversation_id, coding=turn.coding_task,
            **coding_switches, **_extras_switch(services, request),
            **({"edit_format": turn.edit_format} if turn.edit_format is not None else {}),
            **({"toolbox": turn.project_policy}
               if turn.project_policy is not None and turn.project_policy.filters_tools else {})),
        none() if not request.use_memory or turn.desk_turn is not None else turn_recall.recall(
            services.long_term_memory, services.settings.memory, turn.user_text,
            services.settings.memory.recall_top_k, services.settings.memory.min_similarity, request.user_id),
        services.models.list_models(),
        relevant_skills(),
        none() if turn.desk_turn is not None else runner._relevant_document_hits(turn.user_text, request.user_id,
                                                                                  turn.conversation),
        # Open code project: detected profile + CarlEgid.md / CLAUDE.md / AGENTS.md (stable for the whole turn);
        # coding turns ONLY: never a conversation or media turn, never a model without tools
        asyncio.to_thread(project_notes_with_files, turn.project_root)
        if turn.project_root and turn.coding_task else no_notes(),
        # CarlEgid.chat.md, the general notes: EVERY turn of a chat bound to the folder, whatever its kind (a
        # misclassified turn can only get more rules, never fewer); no file = "" and the prompt unchanged
        asyncio.to_thread(chat_notes_with_files, turn.project_root) if turn.project_root else no_notes(),
        asyncio.to_thread(repo_map, turn.project_root, turn.user_text, focus_files=map_focus)
        if turn.project_root and turn.coding_task else nothing(),
    )
    if turn.profile.tools:
        # Custom assistant limited to some tools (names or groups): nothing else, and no way to enable more
        allowed = [t for t in services.tools.select(computer_access=turn.tool_context.computer_access)
                   if (t.name in turn.profile.tools or t.group in turn.profile.tools) and t.name != "find_tools"]
        turn.tools = allowed[:behavior_profiles.MAX_ASSISTANT_TOOLS]
    # Custom agent with a tool allowlist: only those, among what the user already has (restrict-only)
    turn.tools = custom_turn.agent_tool_pool(services, turn.tools, turn.agent_def, turn.tool_context.computer_access,
                                             narrowed=bool(turn.profile.tools))
    turn.narrowed = bool(turn.profile.tools) or custom_turn.restricts_tools(turn.agent_def)
    if turn.tool_context.allowed_tools is not None:      # a /skill or file command with allowed-tools: those only
        from engine.agents.custom.slash_invocation import narrowed_tools
        pool = turn.tools if turn.narrowed else services.tools.select(computer_access=turn.tool_context.computer_access)
        turn.tools = narrowed_tools(pool, turn.tool_context.allowed_tools)
        turn.narrowed = True
    if turn.plan_turn:
        turn.tools = plan_tools(services, turn.tools, turn.tool_context.computer_access,
                                allowed={t.name for t in turn.tools} if turn.narrowed else None)
    elif request.fixed_tools is None:
        # shared project memory
        turn.tools = with_project_tools(services, turn.conversation, request.user_id, turn.tools)
        # player open: media_control
        turn.tools = with_media_tools(services, turn.tools, turn.tool_context.media_state)
        # an artifact of the user's open beside the chat: it is read now, its tools are offered without keywords
        turn.artifact_context = await asyncio.to_thread(open_artifact.for_turn, services, request)
        if turn.artifact_context:            # the sure part of the request made at once (request_plan.py), then the model
            from engine.assistant.artifacts import request_plan
            from engine.core.temporary_scope import keeps_nothing
            if not keeps_nothing():          # a temporary chat never writes a new version of an artifact
                turn.artifact_context = await asyncio.to_thread(request_plan.prepare, services, request,
                                                                turn.artifact_context)
            turn.tool_context.open_artifact_id = turn.artifact_context["id"]     # a mistyped id means this one
            turn.tool_context.open_artifact_message = turn.user_text or ""      # what it asks: scope_guard.py
            if turn.artifact_context.get("plan_card"):
                await turn.emit(stream_events.attachment(turn.artifact_context["plan_card"]))
        turn.tools = open_artifact.with_tools(services, turn.tools, turn.artifact_context)
        # an artifact asked for by name (no artifact open): artifact_publish offered, the code tools left out
        turn.artifact_intent = None if turn.artifact_context else artifact_intent.for_turn(
            turn.user_text, turn.coding_task or turn.plan_turn, len(request.attachment_ids or []),
            kind_hint=getattr(request, "artifact_kind", None), plan=turn.plan_turn,
            lists=bool(getattr(getattr(services.settings, "interface", None), "artifact_list_guess", False)))
        if not turn.artifact_context and not turn.artifact_intent:   # long, self-contained: proposed (off by default)
            turn.artifact_intent = proactive.for_turn(services.settings, turn.user_text, turn.coding_task or
                                                      turn.plan_turn, len(request.attachment_ids or []))
        turn.tools = artifact_intent.with_tools(services, turn.tools, turn.artifact_intent)
        if turn.artifact_intent:              # the panel shows it being written at once (before the model loads)
            await turn.emit(stream_events.artifact_writing(turn.artifact_intent.get("kind"),
                                                           bool(turn.artifact_intent.get("chosen"))))
        # the chat works in its isolated worktree: the way out is offered (engine/tools/code/worktree.py)
        turn.tools = with_exit_tool(services, turn.tools, bool(turn.worktree_note))
    # Language pack of the project (engine/coding/language_packs: Julia, Python): decided once per chat at its
    # first coding turn; its tools (and the keyword tools the request asks for) join the coding turns, its note
    # the turn note. No pack = tools and prompt unchanged
    pack_turn = turn.coding_task and turn.project_root is not None and request.fixed_tools is None and not turn.plan_turn
    turn.language_pack = await language_packs.for_chat(services, conversation_id, turn.project_root) if pack_turn else None
    turn.tools = language_packs.with_pack_tools(services, turn.tools, turn.language_pack, turn.tool_context.computer_access,
                                                conversation_id=conversation_id if pack_turn else "",
                                                request_text=turn.user_text)
    if request.freeze_memory:
        turn.relevant_memories = [m for m in turn.relevant_memories or [] if m.get("type") != "feedback"]
    turn.relevant_memories = state_memories.for_turn(turn.relevant_memories, turn.user_text)   # asked how SHE is
    # SG-8: a file, function, setting, program or local address a memory names is checked; a stale one marked
    turn.relevant_memories = await reference_checks.for_turn(
        services, turn.relevant_memories, user_id=request.user_id, computer=turn.tool_context.computer_access,
        project_root=turn.project_root, remote=turn.tool_context.remote is not None)
    if request.fixed_tools is not None:
        from engine.tools.framework.registry import COMPUTER_ACCESS_GROUPS
        turn.tools = [t for t in request.fixed_tools
                      if turn.tool_context.computer_access or t.group not in COMPUTER_ACCESS_GROUPS]
    # Also after the channel / project / media tools
    turn.tools = custom_turn.filter_tools(turn.tools, turn.agent_def)
    from engine.core.platform import net_block
    if net_block.blocked_for(request.user_id):           # the WEB button is red: the Internet tools are not offered
        from engine.agents.loop.tools import NET_GROUPS
        turn.tools = [t for t in turn.tools if t.group not in NET_GROUPS]
    from engine.core.platform import agents_block       # the Agenti button is red: no tool that starts a sub-agent
    turn.tools = agents_block.without_spawn_tools(turn.tools, request.user_id)
    # Custom agents offered to delegate_task (agent.custom_agents_delegate; off = {} and nothing changes): listed
    # in the prompt's specialists; the delegate_task schema stays the same in every turn (no per-turn enum)
    turn.custom_delegates = custom_turn.delegate_summaries(services, request.restricted, turn.project_root)
    turn.tools = ask_user_previews(turn.tools, services.settings)     # agent.ask_user_previews (off: unchanged)
    if turn.lean_mode:                                           # agent.coding_lean_mode: terminal, editor, finish
        from engine.agents.loop import lean_mode
        turn.tools = lean_mode.turn_tools(services, turn)
    elif turn.lean:
        turn.tools = harness_profile.lean_tools(turn.tools)      # read, search, edit, test, run (restrict-only)
    # A program turn's small tool set (agent.program_request_small_toolset, off until the A/B: program_steering.py)
    turn.tools = program_steering.toolset(services, turn)
    if turn.cpu_lane:
        turn.tools = []                                          # 3a: on the CPU the tools' prompt would dominate
    # Intent Contract read-only ("explain only", "don't change anything"): read-only tools, fixed before the first
    # request; plan_mode on the context refuses any write at run time (engine/agents/modes/intent_enforcement.py)
    turn.read_only_request = read_only_turn(services.settings, turn.user_text, plan_turn=turn.plan_turn,
                                            plan_approved=request.plan_approved, has_tools=turn.model.has_tools)
    # A read-only API key: the same read-only turn, whatever the request says
    turn.read_only_request = turn.read_only_request or (request.read_only and turn.model.has_tools and not turn.plan_turn)
    # A question about the work in a coding chat: answered read-only (measured: the task was otherwise resumed)
    turn.work_question = bool(turn.coding_task and turn.model.has_tools and not turn.plan_turn
                              and not request.plan_approved and work_question.enabled(services.settings)
                              and work_question.is_work_question(turn.user_text))
    turn.read_only_request = turn.read_only_request or turn.work_question
    if turn.read_only_request:
        turn.tools = read_only_tools(services, turn.tools, turn.tool_context.computer_access, coding=turn.coding_task,
                                     allowed={t.name for t in turn.tools}
                                     if turn.narrowed or request.fixed_tools is not None else None)
        if turn.work_question:                             # reading the code and its git state, nothing else
            turn.tools = [tool for tool in turn.tools if tool.name in work_question.TOOLS]
            turn.tool_context.verification_level = "off"   # nothing changes: no report check under the answer
        turn.tool_context.plan_mode = True
        turn.tool_context.read_only_request = True
        if turn.recorder is not None:
            turn.recorder.decision("read_only", "read-only request: read-only tools only",
                                   tools=[t.name for t in turn.tools])
    # Autonomous request (automation, benchmark): nobody can answer, so ask_user is not offered (Intent Contract)
    if getattr(request, "autonomous", False) and contract_enabled(services.settings):
        turn.tools = [t for t in turn.tools if t.name != "ask_user"]
    # Project preset "analysis only": the read-only rules of "Plan first"; the project's toolbox last of all
    turn.project_read_only = turn.project_policy is not None and turn.project_policy.read_only and not turn.plan_turn
    if turn.project_read_only and not turn.read_only_request:
        # The same allowlist as a read-only request: a custom agent's tools are never widened by plan_tools
        turn.tools = read_only_tools(services, turn.tools, turn.tool_context.computer_access, coding=turn.coding_task,
                                     allowed={t.name for t in turn.tools}
                                     if turn.narrowed or request.fixed_tools is not None else None)
        turn.tool_context.plan_mode = True
    if turn.project_policy is not None and turn.project_policy.filters_tools:
        turn.tools = turn.project_policy.filter(turn.tools)
        if turn.recorder is not None:
            turn.recorder.decision("toolbox", "project preset / toolbox applied", tools=[t.name for t in turn.tools],
                                   preset=turn.project_policy.preset.key if turn.project_policy.preset else "",
                                   allow=sorted(turn.project_policy.allow), deny=sorted(turn.project_policy.deny))
    # Agents offered on demand (domain agents; custom agents with agent.custom_agents_delegate: on_demand): only
    # when the request matches, fixed for the turn; no match = tools and prompt unchanged (agents/on_demand.py)
    turn.on_demand_note = ""
    if turn.model.has_tools and request.fixed_tools is None and not turn.plan_turn and turn.desk_turn is None:
        from engine.agents.chat.turn_phases.prepare import _timed
        turn.tools, turn.on_demand_note = await _timed(turn, "agent_offers", on_demand.for_turn(
            services, request, conversation_id, turn.user_text, turn.tools, turn.project_root, turn.agent_def,
            turn.recorder, turn.delegation_turn, coding=turn.coding_task))   # coding: agents the user names only
        turn.on_demand_note = _coding_offers_note(services, turn)
    if delegation_options.resume_enabled(services.settings):
        # delegate_task(continue=<run>) (agent.delegation_resume)
        turn.tools = [with_resume(tool) for tool in turn.tools]
    elif runs_at_work(conversation_id):
        # a run of this chat at work: continue=<run> sends it a message (delegation/inbox.py); no run, no parameter
        turn.tools = [with_resume(tool, LIVE_RUN_PROPERTY) for tool in turn.tools]
    # A script's request servers (mcp_chat.py): another chat's never; this chat's added unless the turn is read-only
    # (plan mode, a read-only request or project), has fixed tools or a model without tools
    turn.tools = chat_mcp.with_chat_tools(services, turn.tools, conversation_id, add=bool(
        request.mcp_servers and turn.model.has_tools and request.fixed_tools is None and not turn.plan_turn
        and not turn.read_only_request and not turn.project_read_only))
    if turn.desk_turn is not None:                   # a desktop request: the desktop tools only (desk_turn.py)
        turn.tools = turn.desk_turn.scoped(services, turn)
    # The user's whole-tool deny rules (engine/security/permissions/rule_sources.py): the model never sees those tools
    turn.tools = without_denied_tools(services, turn.tool_context, turn.tools)
    turn.tools = project_mcp.scoped_tools(turn.tools, turn.project_root)    # another project's .mcp.json servers: out
