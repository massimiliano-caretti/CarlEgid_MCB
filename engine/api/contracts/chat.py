"""Response contracts around a chat turn: stop, interjections, permissions, links between chats, loops, runs."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


class Ok(Contract):
    ok: bool


class Stopped(Contract):
    stopped: bool


class Queued(Contract):
    queued: bool


class Withdrawn(Contract):
    withdrawn: bool                      # false: a safe point had read it already


class Interrupted(Contract):
    interrupted: dict[str, Any] | None   # the cut turn (engine/agents/runs/turn_journal.py), null when none


class Dismissed(Contract):
    dismissed: bool


class AwayState(Contract):
    """SG-9: the chat's away mode and what waits for the user's return (engine/agents/away/desk.py)."""
    away: bool
    since: str | None
    via: str | None                      # phrase | toggle
    items: list[dict[str, Any]]          # held questions and actions, oldest first


class AwayAnswered(Contract):
    message: str                         # the chat's next message ("" = nothing to send)
    approved: int                        # held actions approved once
    cleared: int


class OpenChat(Contract):
    id: str
    title: str
    state: Any
    temporary: bool


class OpenChats(Contract):
    chats: list[OpenChat]
    notices: list[Any]


class SentToChat(Contract):
    delivered: Any
    conversation_id: str | None
    title: str | None


class SideAnswer(Contract):
    answer: str
    model: str | None


class PlanAttachment(Contract):
    """A plan card of an answer (engine/agents/modes/plan_mode.py), after the edit."""

    id: str
    kind: str
    status: str | None = None
    text: str | None = None


class ResearchSites(Contract):
    """A user's default sites of a research and the engine-wide ones (agent.research_allowed_sites / _blocked_sites)."""

    allow: list[str]
    block: list[str]
    saved: bool                        # false = nothing saved yet: the engine-wide lists apply
    engine_allow: list[str]
    engine_block: list[str]            # always blocked, whatever a user saves
    review_plan: bool                  # agent.research_review_plan: the model's research shows its plan first


class LoopReply(Contract):
    """/loop and /goal: a message for the chat (translatable) and the loop(s) or goal concerned."""

    message: str
    loop: dict[str, Any] | None = None
    loops: list[dict[str, Any]] | None = None
    goal: dict[str, Any] | None = None


class RunSummary(Contract):
    id: str
    source: str                        # store | transcript
    status: str
    request: str
    started_at: str | None
    ended_at: str | None
    request_message_id: str | None


class RunList(Contract):
    runs: list[RunSummary]


class RunInfo(Contract):
    id: str
    source: str
    status: str


class ToolTime(Contract):
    name: str
    calls: int
    seconds: Number


class TurnPhases(Contract):
    """Where a turn's time went (engine/agents/runs/phase_split.py): seconds per phase, null = unknown."""

    total_s: Number | None
    waiting_s: Number | None             # GPU, admission, model loading
    prefill_s: Number | None             # the backend reading the prompt (null: no backend reported the split)
    decode_s: Number | None              # the backend writing
    model_unsplit_s: Number              # model calls whose backend did not report the split
    tools_s: Number
    slow_model_s: Number | None = None   # inside prefill / decode: a slow model's time the chat budget did not count
    permission_s: Number | None          # waiting for the user's approval
    overhead_s: Number | None            # CarlEgid's own work: context building, retrieval, the rest
    prompt_tokens: int
    prompt_new_tokens: int | None        # the prompt tokens really read (the rest came from the cache)
    decoded_tokens: int
    prefill_tokens_per_s: Number | None
    decode_tokens_per_s: Number | None
    model_calls: int
    unsplit_calls: int
    by_tool: list[ToolTime]              # the slowest tools, by name


class ResumeStep(Contract):
    action: str                          # continue | resume | allow_and_continue
    message: str                         # the exact text to send in the same chat


class ResumeSection(Contract):
    """A turn that did not finish (engine/agents/review/resume_report.py): what is missing, the next step."""

    status: str
    reason: str                          # a run status, or tests_failing | requirements_unmet | permission_denied
    detail: str
    latest: bool                         # the chat's last turn (Continue applies to it)
    requirements: list[dict[str, Any]]
    todos: list[dict[str, Any]]
    failing: dict[str, Any] | None
    denied: list[dict[str, Any]]
    pending: list[dict[str, Any]]
    next_step: ResumeStep


class RunView(Contract):
    """The Run page of a turn (engine/api/routes/chat/runs.py run_view)."""

    run: RunInfo
    timeline: list[Any]
    state: dict[str, Any]
    cards: list[Any]
    available: dict[str, bool]
    proof: dict[str, Any] | None = None   # CA-3 (engine/coding/verification/proof.py): tree, commands, red_green...
    phases: TurnPhases | None = None     # C4: where the turn's time went (null: nothing recorded)
    resume: ResumeSection | None = None  # what is missing and how to resume (null: the turn completed)


class BackgroundTaskInfo(Contract):
    """One background task of a chat (engine/agents/runs/background_registry.py BackgroundTask.public)."""
    id: str
    kind: str
    label: str
    status: str                          # running | exited | failed | stopped
    exit_code: int | None
    output_path: str


class BackgroundTasks(Contract):
    tasks: list[BackgroundTaskInfo]


class StoppedBackgroundTask(Contract):
    stopped: bool
    task: BackgroundTaskInfo | None


class TerminalState(Contract):
    """The chat's terminals (engine/agents/runs/user_terminal.py terminal_state): the shell and the processes."""
    shell: dict[str, Any]                # {open, cwd, source}
    processes: list[dict[str, Any]]      # {name, source, command, running, exit_code, started, log_path, urls, task_id}


class WorkflowCatalogue(Contract):
    workflows: list[dict[str, Any]]      # engine/agents/workflows/definition.py Workflow.summary()
    errors: list[dict[str, Any]]         # unusable files: {path, problems}
    runs: list[dict[str, Any]]           # the chat's runs, newest first: {run_id, workflow, status, ...}


class WorkflowRunPage(Contract):
    run_id: str
    workflow: str
    status: str                          # pending | running | done | failed | stopped
    steps: dict[str, Any]                # step id -> {status, output, error, attempts, cost...}
    cost: dict[str, Any]
    report: str
    page: str                            # the run page in Markdown


class WorkflowResumed(Contract):
    run_id: str


class TraceFile(Contract):
    """One turn trace file of a chat (engine/agents/runs/turn_trace.list_traces), read by the SDK's TurnResult."""
    name: str                            # the JSONL file name (GET /api/traces/{chat}/{name} downloads it)
    size: int                            # bytes
    modified: float                      # modification time, seconds since the epoch


class TraceTimeline(Contract):
    name: str                            # the trace file
    records: list[dict[str, Any]]        # its records without the prompts (engine/agents/runs/turn_trace.timeline)
    phases: TurnPhases | None = None     # C4: where the turn's time went (phase_split.of_records; null: no call)


class AgentMap(Contract):
    """The chat's agents map (engine/agents/runs/agent_board.py, AGM-1): its root and every agent kept."""
    root: dict[str, Any]                 # {id, title, model}: the chat the agents belong to
    agents: list[dict[str, Any]]         # summaries: id, parent, name, kind, title, state, model, tokens, tools ...
    now: float                           # the engine's clock (the elapsed times are computed against it)


class AgentDetail(Contract):
    """One agent of the map: its summary, prompt, steps (thinking, tool calls with input / output) and result."""
    agent: dict[str, Any]


class AgentMessageSent(Contract):
    via: str                             # "inbox": read at its next step; "chat": send `text` as the chat's message
    text: str | None = None


class AgentRunState(Contract):
    """A sub-agent run of the chat by its run id (engine/agents/delegation/inbox.py)."""

    run: str
    state: str                           # running | waiting (its question waits for the chat) | finished | unknown
    agent: str = ""
    queued: int = 0                      # messages waiting for its next step
    delivered: int = 0                   # messages it read


class AgentRunMessageSent(Contract):
    status: str                          # queued: read at its next step; waiting / finished: send `text` in the chat
    run: str
    agent: str = ""
    text: str | None = None


class AgentsStopped(Contract):
    stopped: list[str]                   # the agents asked to stop (they end at their next safe point)


class AgentsDismissed(Contract):
    dismissed: int                       # the finished agents removed from the map
