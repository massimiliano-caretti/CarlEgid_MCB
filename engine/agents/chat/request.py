"""
Request of one chat turn and the errors that refuse it before the stream opens.

ChatTurnRequest carries the options of a turn (model, effort, profile, persona, plan mode, resume data...);
ChatAccessError is raised by ChatRunner.validate and passed on unchanged by the API routes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ChatTurnRequest:
    conversation_id: str | None
    message: str = ""
    attachment_ids: list[str] = field(default_factory=list)
    model: str | None = None
    think: bool = False
    profile: str | None = None
    computer_access: bool = True
    full_access: bool = False
    regenerate: bool = False                 # regenerates the last answer
    edit_message_id: str | None = None       # edits a user message and restarts from there
    user_id: str | None = None               # signed-in user (None = guest)
    user_display_name: str | None = None
    project_id: str | None = None            # project in which the chat is created (only for new chats)
    # accepted and ignored: older clients (the VS Code extension sends "carlegid") still name who a chat talks with
    interlocutor: str | None = None
    temporary: bool = False                  # temporary chat: no history and no memory
    # Evaluation / benchmark turn: nothing learned is used (lessons, skills, learned feedback rules, knowledge proposals)
    # and nothing is learned from it, so repeated runs do not contaminate each other
    freeze_memory: bool = False
    # Nobody is there to answer a question (benchmarks, automations, scheduled tasks): the Intent Contract
    # (engine/agents/intent) declares assumptions instead of asking. Independent of freeze_memory (an evaluation may
    # freeze the memory and still allow questions)
    autonomous: bool = False
    # Repeatable turn (notebooks, benchmarks: carlegid_sdk.repeatable(seed=...)): every model call of the turn samples
    # with this seed (Ollama / llama.cpp options "seed"); None = the backend's own
    seed: int | None = None
    restricted: bool = False                 # user connected from the network: only their files, only public sites
    # Scope of a per-user API key (engine/security/auth/api_keys.py): read-only tools only (as a read-only request), and no
    # memories of the user in the prompt (a key limited to one document collection). Defaults: unchanged turns
    read_only: bool = False
    use_memory: bool = True
    effort: str = "normal"                   # effort: "fast" (quick), "normal", "deep" (in-depth), "heavy" (deep + judged answers),
                                             # "auto" (estimated per request: engine/agents/strategy/difficulty.py)
    language: str | None = None              # interface language (default language of the answers)
    persona: str | None = None               # voice personality / companion of the chat (engine/assistant/style/personas.py)
    output_style: str | None = None          # how the answers are written (engine/assistant/style/output_styles.py; None = default)
    voice_mode: bool = False                 # voice conversation: the answer is read aloud (spoken style)
    media_state: dict | None = None          # player panel of the interface: title, position, playing... (media_player.py)
    artifact_id: str | None = None           # the artifact open beside the chat (engine/assistant/artifacts/chat_turn.py)
    artifact_selection: str | None = None    # text the user selected in it and asks about (its lines go in the note)
    artifact_action: str | None = None       # a quick action on that selection: improve | explain | shorten | translate | refactor | tests | bugs | fix
    artifact_element: dict | None = None     # the element pointed at in it: {selector, id, tag, html, text} (element_target.py)
    artifact_kind: str | None = None         # the composer's "Artifact" choice: make this kind (turn_intent.py)
    client: str | None = None                # interface sending the turn: "vscode" | None (web interface)
    plan_mode: bool = False                  # "Plan first" switch of the chat: read-only tools, the answer is a plan
    # Permission mode of the turn: ask | accept_edits | plan | full (engine/security/permissions/permission_modes.py);
    # None = an older client: plan_mode / full_access over the chat's stored mode. It sets plan_mode and full_access
    permission_mode: str | None = None
    plan_approved: bool = False              # the message is a plan the user approved: carry it out (plan mode off for this turn)
    hints: bool = False                      # "Explain my choices" switch of the chat: occasional "> **Hint:**" notes
    documents_only: bool = False             # "Documents only" switch of the chat (engine/agents/modes/documents_only.py)
    verification: str | None = None          # coding: off | light | standard | thorough (None = settings; project overrides)
    arena_attempts: int = 0                  # "Try N approaches" (composer): 2-4 = run as an Arena (arena_turn.py)
    tree_search: bool | None = None          # coding: tree search for this turn (None = agent.tree_search; agents/tree_search.py)
    time_budget_s: float | None = None       # time budget of the turn when the caller has one (benchmark task timeout):
                                             # extra coding strategies must fit it (agents/strategy_budget.py)
    constrained_recovery: bool | None = None # A/B of the coding bench (None = agent.constrained_recovery_models)
    blueprints: bool | None = None           # A/B of the coding bench (None = agent.blueprints; blueprint_turn.py)
    # A/B of the coding bench (scripts/bench/harness_compare.py): agent.evidence_ledger / task_ledger /
    # debug_experiment_gate for this turn only (None = the setting; engine/core/settings/agent_coding.turn_setting)
    evidence_ledger: bool | None = None
    task_ledger: bool | None = None
    debug_experiment_gate: str | None = None
    harness: str | None = None               # coding: full | lean for this turn (None = agent.harness; harness_profile.py)
    coding_lean_mode: str | None = None      # coding: off | auto | on for this turn (None = agent.coding_lean_mode)
    # A/B arms (None = the setting): the turn's tool extras, full | core (agent.tool_extras; tool_selector.extras_mode);
    # best-of-N's attempts, 0 = off, 2-4 = exactly N on a coding turn that changed files (agent.best_of_n); their
    # budget, full | split (agent.best_of_n_budget; engine/agents/strategy/best_of_n.py)
    tool_extras: str | None = None
    best_of_n: int | None = None
    best_of_n_budget: str | None = None
    # coding: the tool dialect of this turn only, over agent.tool_dialect / tool_dialect_standard_only (None = the
    # setting; engine/agents/loop/dialect_hooks.py). Set by the owner's local requests only (the chat route checks)
    tool_dialect: str | None = None
    tool_dialect_standard_only: bool | None = None
    # Fast mode on the same model (the chat's "/fast" switch, engine/agents/strategy/fast_mode.py): set at the start
    # of the turn from the chat; no thinking, lean coding, light verification. Not the "fast" effort
    fast_mode: bool = False
    knowledge_collection: str | None = None  # document collection of the chat ("" = all documents; None = unchanged)
    resume: bool = False                     # Continue after an interrupted turn (crash-safe resume, turn_journal.py)
    resume_note: str = ""                    # set by TurnJournal.prepare_resume: note for the model
    resume_request: str = ""                 # original request of the interrupted turn
    resume_request_seq: int | None = None
    resume_state: dict | None = None         # saved task state of the interrupted turn (task_store.py)
    # Remote channel (Telegram bridge): exactly these Tool instances, nothing can be enabled with find_tools
    fixed_tools: list | None = None
    # Remote channel the message was written on (engine/integrations/channels): shown on the PC, never mirrored back
    channel: str | None = None
    # The owner is recognised in this restricted turn (engine/assistant/language/turn_owner.py): a remote channel PAIRED
    # to the owner (set by the channel bridge only, never by a client). It changes nothing else: the turn stays
    # restricted for tools, files and permissions
    self_owner: bool = False
    # The turn comes from another host than this computer (set by the server from the connection, never by a client's
    # body): the person may be away from this computer. Nothing else reads it
    remote: bool = False
    # File-less cards attached to the user message (a shared location); validated by channels/cards.py
    cards: list[dict] = field(default_factory=list)
    # Custom agent of the turn (engine/agents/custom/turn.py): a name chosen in the composer ("@name" in the message
    # works too), or a definition given by the engine itself (a recipe run); None = no agent, the turn as before
    agent: str | None = None
    agent_definition: Any = None
    # "Redo as coding" (thumbs down on a Conversation turn, engine/coding/turn/turn_kind_votes.py): "coding" = this turn is
    # a coding turn without classifying it; None = classified as usual (engine/coding/turn/conversation_detection.py)
    turn_kind: str | None = None
    # A callback the person asked for (engine/assistant/scheduler/callbacks.py; set by the scheduler only, never by a
    # client): the card of the request message; the turn's own self note joins, it teaches the memory nothing
    callback: dict | None = None
    # A message from another chat that woke this idle chat (engine/agents/chat/chat_links.py; set by the engine only,
    # never by a client): the card of the request message ("From the chat ...")
    chat_message: dict | None = None
    # Background tasks that finished while this chat was idle and woke it (engine/agents/chat/background_wake.py; set
    # by the engine only, never by a client): the card of the request message ("Background task finished ...")
    background_task: dict | None = None
    # A test turn (scripts/release/smoke_live.py and the evaluation clients send false): the turn gets no self note, so
    # a smoke run never consumes what that note tells only once. True = as before
    self_note: bool = True
    # Headless clients (carlegid --allowed-tools / --disallowed-tools / --permission-mode accept_edits): rules of this
    # request ({allow, deny, ask}, engine/security/permissions/request_rules.py), instructions for the stable prompt
    # (engine/agents/prompts/caller_instructions.py) and a step limit that only lowers the engine's. None = as before
    permission_rules: dict | None = None
    system_prompt_append: str | None = None
    max_steps: int | None = None
    # MCP servers a script hosts for this chat (carlegid_sdk custom tools; engine/integrations/mcp_chat.py): loopback
    # Streamable HTTP only, owner only, joined to the bridge for this turn; None = as before
    mcp_servers: dict | None = None
    # "Preserve reasoning" (the chat options of the model panel, UNS-13): the earlier answers go back to the model with
    # their saved reasoning; False = stripped, as before
    preserve_reasoning: bool = False
    # A deep research the user asked for with its plan to review (UNS-14, engine/agents/specialists/research_turn.py):
    # {"step": "plan" | "run", queries, depth, sites...}, checked by research_plan.clean_request; None = as before
    research: dict | None = None

    def __post_init__(self) -> None:
        # Claude's effort names (low / medium / high / xhigh / max: effort_names.py) become CarlEgid's; the others
        # are kept as they came, as before
        from engine.agents.strategy.effort_names import CLAUDE_NAMES

        name = self.effort.strip().lower() if isinstance(self.effort, str) else ""
        if name in CLAUDE_NAMES:
            self.effort = CLAUDE_NAMES[name]


def frozen_index(index: str, frozen: bool) -> str:
    """Memory index of the prompt; with frozen memory the learned feedback rules are left out."""
    if not frozen or not index:
        return index
    return "\n".join(line for line in index.splitlines() if not line.startswith("- [feedback]"))


class ChatAccessError(PermissionError):
    """The chat does not exist for this user, is already busy or the user has too many answers in progress."""

    def __init__(self, message: str, status_code: int = 404, headers: dict[str, str] | None = None):
        super().__init__(message)
        self.message = message         # msg() text: the API routes pass it on unchanged (detail=exc.message)
        self.status_code = status_code
        self.headers = headers         # e.g. Retry-After of a quota's 429 (PC-4.4)
