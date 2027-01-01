"""
The state of one chat turn, handed from phase to phase (engine/agents/chat/turn_phases/).

Each group of fields is written by the phase named in its comment and only read afterwards; the run record (status,
detail, error, the slot and the model ticket) is what the cleanup reads, whatever phase the turn stopped in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.agents.runs import task_store as runs

if TYPE_CHECKING:
    from engine.agents.chat.request import ChatTurnRequest
    from engine.agents.loop.agent_loop import AgentLoop
    from engine.agents.prompts.prompts import PromptParts
    from engine.agents.runs.transcripts import PersistentTranscript
    from engine.app.container import EngineServices
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import Tool, ToolContext


@dataclass
class TurnState:
    # Inputs (ChatRunner._run_turn)
    services: "EngineServices"
    request: "ChatTurnRequest"
    conversation: dict                                 # replaced by the prepare phase (the custom collection applied)
    emit: Callable[[Any], Awaitable[Any]]
    conversation_id: str
    residency: Any                                     # ResidencyPolicy or None
    started_at: str
    started_clock: float                               # reset once the turn slot is taken (the queue is not counted)
    messages: Any = None                               # the turn's read-only message snapshot (storage turn_snapshot)

    # Run record: read by the cleanup whatever phase the turn stopped in
    slot_taken: bool = False
    recorder: "runs.TaskRecorder | None" = None
    run_status: str = runs.FINISHED
    run_detail: str = ""
    run_error: BaseException | None = None
    model_ticket: Any = None                           # model queue (two users, two models: llm/model_queue.py)
    cpu_lane: bool = False                             # answered on the CPU instead of queueing (llm/residency/cpu_lane.py)
    beside_lane: str = ""                              # the models a small one answered beside (llm/residency/beside_lane.py)
    beside_slot_ctx: int = 0                           # a light turn in a parallel slot: its context cap (parallel_slot.py)
    slot_cap_token: Any = None                         # the cap set for this turn's task (parallel_slot.cap_turn)
    chat_model: str | None = None                      # model whose cache this chat holds (D86)
    turn_strategies: Any = None                        # strategy overrides + harness profile of the turn
    strategy_plan: Any = None                          # LAB-2 strategy selector's plan (None = off / not a coding turn)
    delegation_turn: Any = None                        # what this turn's delegations know (agents/delegation)

    # prepare: the request, the model and the tool context
    prepare_s: dict = field(default_factory=dict)      # seconds of each awaited step of prepare (I219-5)
    user_text: str = ""
    previous_user_at: str | None = None
    agent_def: Any = None                              # custom agent of the turn (None = none)
    invocation: Any = None                             # /skill or file command of the turn (slash_invocation.py)
    hook_notes: list = field(default_factory=list)     # additionalContext of the chat_start / prompt_submit hooks
    away: bool = False                                 # SG-9: the user is away (engine/agents/away/turn.py)
    user_edits: Any = None                             # agent.learn_from_user_edits: what the user did to CarlEgid's lines
    effort_decision: Any = None
    fast: bool = False
    deep: bool = False
    complex_task: bool = False
    classification: Any = None
    model: "ModelInfo | None" = None
    profile: Any = None                                # behaviour profile with the output style applied
    project_root: Any = None
    extra_roots: list = field(default_factory=list)
    worktree_note: str = ""
    project_policy: Any = None                         # project preset / toolbox (None = nothing changes)
    tool_context: "ToolContext | None" = None
    learn: bool = True
    plan_turn: bool = False
    turn_kind: Any = None
    conversation_turn: bool = False
    coding_task: bool = False
    program_request: bool = False            # made by writing a program (engine/coding/turn/program_request.py)
    program_origin: str = ""                 # the request the program task began with (coding/turn/program_task.py)
    lean: bool = False
    lean_mode: bool = False                            # agent.coding_lean_mode (agents/loop/lean_mode.py)
    desk_turn: Any = None                              # a desktop request's steps (tools/desktop/desk_turn.py)

    # tool selection: the turn's tools and the independent lookups that ran with them
    tools: "list[Tool]" = field(default_factory=list)
    relevant_memories: list = field(default_factory=list)
    all_models: list = field(default_factory=list)
    skills: list = field(default_factory=list)
    document_hits: Any = None
    project_notes: str = ""
    project_files: list = field(default_factory=list)
    chat_notes: str = ""
    chat_files: list = field(default_factory=list)
    code_map: str = ""
    edit_format: Any = None
    narrowed: bool = False                             # a custom assistant / agent restricts the tools
    selection_skipped: bool = False                    # fixed / assistant tools: the selector never ran
    language_pack: Any = None
    custom_delegates: dict = field(default_factory=dict)
    read_only_request: bool = False
    work_question: bool = False          # agent.work_question_first: a question about the work done
    project_read_only: bool = False
    on_demand_note: str = ""
    artifact_context: Any = None                       # the user's artifact open beside the chat (artifacts/chat_turn.py)
    artifact_intent: Any = None                        # an artifact asked for by name (artifacts/turn_intent.py)
    answer_first: Any = None                           # the short answer given before the build (artifacts/answer_first.py)
    written_for: Any = None                            # a piece for others and its audience (intent/written_for/)

    # context: notes, packs and the budgeted dynamic sections
    available_models: list = field(default_factory=list)
    transcript: "PersistentTranscript | None" = None
    location: Any = None
    editor: Any = None
    packs: Any = None
    matched_packs: list = field(default_factory=list)
    domain_turn: Any = None
    playbook_dropped: bool = False
    measured: Any = None                               # model_card.MeasuredProfile
    few_shot: str = ""
    self_note: str = ""
    continuity_line: str = ""
    told_location: str = ""                  # engine/memory/where_now.py ("" = the IP's own line)
    upcoming_line: str = ""                  # engine/memory/upcoming.py ("" = nothing coming, or off)
    hints_note: str = ""
    stray_asked: bool = False                # the stray-message check spent the task's one question (intent/stray_turn.py)
    investigation: Any = None                # engine/agents/modes/investigation_turn.py Watch (None = none in this chat)
    environment_note: str = ""
    user_actions_note: str = ""
    instructions_section: str = ""
    budgeted: Any = None
    documents: str = ""

    # prompt: the builder the loop calls at every request (the stable part decided at its first call)
    build_prompt: "Callable[[], Awaitable[PromptParts]] | None" = None

    # loop run
    loop: "AgentLoop | None" = None
    expert_session: Any = None
    telemetry: Any = None                         # the OpenTelemetry trace of the turn (turn_telemetry.py; None = off)
    final_text: str = ""
