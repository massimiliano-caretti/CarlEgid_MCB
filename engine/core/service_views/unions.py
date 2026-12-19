"""
The unions of the narrow service views (AR-11, engine/core/service_views): for the functions that read several groups
(groups.py), since a Protocol has no intersection type. A union adds a member only when no group holds it (the
readiness of EngineReadiness), with the container's annotation as the groups do.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from engine.core.service_views.groups import (ModelAccess, ConversationStorage, MemoryKnowledge, PermissionsSandbox,
    MediaBackends, ToolCatalogue, Scheduling, McpAccess, AgentCatalogue, Presence, BrowserAccess, EditorAccess,
    BackupAccess, ChatActivity, MessagingChannels, ForgeAccess)

if TYPE_CHECKING:
    from engine.app.readiness import Readiness


@runtime_checkable
class ModelTools(ModelAccess, ToolCatalogue, Protocol):
    """The models and the toolbox: a model loaded in advance with the context its core tools' schemas need."""


@runtime_checkable
class ChatMemory(ConversationStorage, MemoryKnowledge, Protocol):
    """A chat and what CarlEgid remembers: proposal cards on the last answer, the user's actions, the archive."""


@runtime_checkable
class ChatModels(ConversationStorage, ModelAccess, Protocol):
    """A chat and the models that answer about it: follow-up suggestions, the workflow examples of a request."""


@runtime_checkable
class ChatContext(ConversationStorage, ModelAccess, MemoryKnowledge, Protocol):
    """A chat, the models and the memories: meaning search in the archive and the agent skills, recorded examples."""


@runtime_checkable
class ChatAgenda(ConversationStorage, MemoryKnowledge, Scheduling, Protocol):
    """A chat, the memories and the time: work in progress, due reminders, the calendar, the interrupted turns."""


@runtime_checkable
class ToolTurn(ToolCatalogue, PermissionsSandbox, ConversationStorage, ModelAccess, Protocol):
    """Offering and running the tools of a chat turn: the toolbox, the permissions, the chat and the models (also
    a turn run again after a restart, whose permission requests are denied)."""


@runtime_checkable
class CompatApi(ChatContext, PermissionsSandbox, Protocol):
    """The OpenAI / Anthropic compatible API: the caller's key, the chat, the models it forwards to and the permission
    requests of an agent turn (denied: nobody can answer them)."""


@runtime_checkable
class CompatMedia(CompatApi, MediaBackends, Protocol):
    """The /v1 image and audio endpoints (UNS-21): the compatible API's key rules plus ComfyUI and the voices."""


@runtime_checkable
class CompatStored(CompatApi, Scheduling, Protocol):
    """/v1/responses with stored and background responses (A63-04): the compatible API plus the turn journal that
    records a background response while it runs."""


@runtime_checkable
class EngineReadiness(ModelAccess, MediaBackends, McpAccess, Scheduling, Protocol):
    """What /api/ready reports on: the start-up steps and cached probes, the models, ComfyUI, the MCP connectors and
    the scheduler."""
    readiness: Readiness


@runtime_checkable
class GateTurn(ChatAgenda, ModelAccess, AgentCatalogue, Protocol):
    """The Agent Gate of a turn: the chat, what the user's ratings taught it, the embeddings that compare the request
    with the agents and the custom agents among the candidates."""


@runtime_checkable
class TurnReview(ConversationStorage, MemoryKnowledge, PermissionsSandbox, Protocol):
    """A chat, the memories and the sandbox: the delivery report of a turn (its plan, its changes and their undo)."""


@runtime_checkable
class ChatWorkspace(ConversationStorage, PermissionsSandbox, Protocol):
    """A chat and the sandbox of its folders: added folders, the chat's worktree, code excerpts, the editor's review
    of the changes, a web page saved into the chat."""


@runtime_checkable
class McpTools(McpAccess, ToolCatalogue, PermissionsSandbox, Protocol):
    """The MCP servers of a chat or a project as tools: the bridge, the registry and the permissions of their tools."""


@runtime_checkable
class Channels(ConversationStorage, PermissionsSandbox, ToolCatalogue, MediaBackends, Scheduling, Protocol):
    """A messaging channel (Telegram, Slack, e-mail...): its chats, the permission requests it relays, the tools it
    offers, the voice messages it transcribes and the reminders it sends."""


@runtime_checkable
class UserExtensions(MemoryKnowledge, McpAccess, AgentCatalogue, Protocol):
    """What the user adds to the assistant: skills, saved prompts, agents, instructions and MCP connectors (the
    packages, the import from another assistant)."""


@runtime_checkable
class PresenceMemory(Presence, MemoryKnowledge, Protocol):
    """The person's day and what the assistant remembers: the diary consolidated into proposals."""


@runtime_checkable
class ChannelChats(ConversationStorage, MessagingChannels, Protocol):
    """The channels started and the chats: a chat watched through a channel (the event triggers, the doctor)."""


@runtime_checkable
class ChannelBridges(Channels, ChannelChats, Protocol):
    """Starting a channel or the Telegram bridge: what a channel needs, kept on the services once made."""


@runtime_checkable
class ModelMemory(ModelAccess, MemoryKnowledge, Protocol):
    """The models and what CarlEgid remembers: the user's actions, detected in what the user writes and kept up to
    date."""


@runtime_checkable
class EditorWork(EditorAccess, ModelMemory, Protocol):
    """The editor and what a turn takes from it: the inline completion with the models it calls, the files in focus
    with the working memory."""


@runtime_checkable
class BrowserChats(BrowserAccess, ConversationStorage, Protocol):
    """The user's browser and the accounts and chats it acts for: the extension's pairing and its pages."""


@runtime_checkable
class ChatTools(ToolCatalogue, ChatActivity, Protocol):
    """The tools that act on the other open chats: the registry they join and the links between the chats."""


@runtime_checkable
class ChatMedia(ConversationStorage, MediaBackends, Protocol):
    """A chat and the media backends: a file attached to it, a voice message transcribed, a picture looked at."""


@runtime_checkable
class ChatAgents(ConversationStorage, AgentCatalogue, Protocol):
    """The custom agents and the accounts and chats they belong to: listing and exporting them."""


@runtime_checkable
class SpokenAnswer(ChatMedia, ChatAgents, Protocol):
    """An answer read aloud: the chat, the voice persona it speaks with and the speech synthesis."""


@runtime_checkable
class ModelMedia(ModelAccess, MediaBackends, Protocol):
    """The models and the media backends that share the machine: one released for another, what the interface
    can offer."""


@runtime_checkable
class SandboxJobs(PermissionsSandbox, Scheduling, Protocol):
    """The sandbox and the background work: a command's process stopped with its background task."""


@runtime_checkable
class ChatProcesses(ChatAgenda, PermissionsSandbox, Protocol):
    """A chat's commands running in the sandbox with their background tasks: the terminal of a chat."""


@runtime_checkable
class ChatRemoval(ChatProcesses, BrowserAccess, ChatActivity, Protocol):
    """Everything a chat holds, for its deletion (engine/api/chat_deletion.forget_chat, a temporary chat's end)."""


@runtime_checkable
class SandboxMedia(PermissionsSandbox, MediaBackends, Protocol):
    """The sandbox and the media backends: a deleted chat's worktree and recordings, the speech model downloaded
    with the owner's OK."""


@runtime_checkable
class ChatPresence(ConversationStorage, PresenceMemory, Protocol):
    """A chat, the memories and the user's day: what the user read in the browser, the cards of work to pick up
    again."""


@runtime_checkable
class FeedbackTurn(ChatPresence, Protocol):
    """The user's rating of an answer: the chat, what it teaches (memories, agent gate) and the settings."""


@runtime_checkable
class UnattendedRun(ChatPresence, ToolCatalogue, PermissionsSandbox, Protocol):
    """Work started outside the chat page (an automation, its trigger or test, a reproduction run, a question asked
    from the browser): the chat, the memories and the user's day, the tools and the sandbox they run in."""


@runtime_checkable
class ProjectSetup(ChatAgenda, ToolCatalogue, Protocol):
    """A project's settings: its chats, the knowledge folder indexed in the background and the toolbox it allows."""


@runtime_checkable
class AccountData(ChatMemory, PermissionsSandbox, AgentCatalogue, Protocol):
    """Everything an account holds, for its deletion: chats, memories, sandbox state, agents, personas and styles."""


@runtime_checkable
class AgentTools(AgentCatalogue, ToolCatalogue, Protocol):
    """The agents the model can call (list_agents): the custom agents and the toolbox each one is given."""


@runtime_checkable
class PresenceMedia(ChatPresence, MediaBackends, Protocol):
    """A photo remembered: the chat's camera frame, what the vision model sees in it, where the person is, the memory."""


@runtime_checkable
class BackgroundWork(ModelAccess, Scheduling, ChatActivity, Protocol):
    """The agents working in the background of a chat: the models they wait for, their tasks and the controller kept
    on the services."""


@runtime_checkable
class AgentJobs(BackgroundWork, PermissionsSandbox, Protocol):
    """An agent run started in the background for an MCP client: the background work and the sandbox that refuses
    its dialogs."""


@runtime_checkable
class ChatWake(ConversationStorage, Scheduling, ChatActivity, Protocol):
    """A finished background task waking its chat: the chat, the task, the links and the notices of the open chats."""


@runtime_checkable
class MemoryTools(MemoryKnowledge, ToolCatalogue, Protocol):
    """An investigation turn: the notebooks of the chat and the tool that keeps them."""


@runtime_checkable
class BatchWork(ChatContext, PermissionsSandbox, Presence, Protocol):
    """The nightly batch jobs: a chat's files run through a model while the engine is idle, the folders allowed, the
    skill applied and the runner kept on the services."""


@runtime_checkable
class Recordings(ChatMedia, ModelAccess, Scheduling, Protocol):
    """The recordings of meetings and calls: the chat they belong to, the transcription, the model that writes the
    notes and the reminders or events taken from them."""


@runtime_checkable
class SideQuestion(ChatModels, Presence, Protocol):
    """A question asked beside a chat: its excerpt, the quick model that answers and where the person is."""


@runtime_checkable
class EngineHealth(ModelAccess, ConversationStorage, McpAccess, MessagingChannels, BackupAccess, Scheduling, Protocol):
    """The doctor and the owner's operations view: models, GPU, open projects, connectors, channels, users, jobs and
    backups."""


@runtime_checkable
class IdleComponents(ModelMedia, ChatActivity, BrowserAccess, PermissionsSandbox, Protocol):
    """What the engine can release while idle: models, speech and ComfyUI memory, browsers, kernels and terminals,
    with the background agents listed."""


@runtime_checkable
class IdlePresence(ChatPresence, ModelAccess, Protocol):
    """The person's cards of work to pick up again, rebuilt while the engine is idle (the residency policy tells)."""


@runtime_checkable
class ForgeWork(ForgeAccess, ConversationStorage, PermissionsSandbox, Scheduling, Protocol):
    """The @carlegid bot of a watched repository: its chat, the guard of what it reads, the inbox and the scheduler."""


@runtime_checkable
class ChatSettings(ChatMemory, ToolCatalogue, Protocol):
    """A chat's settings: its folder, its knowledge collection, its toolbox."""


@runtime_checkable
class ModelJobs(ModelAccess, Scheduling, Protocol):
    """The models and the durable task state: a long media job journaled step by step, its prompts from a model."""


@runtime_checkable
class ToolJobs(ToolTurn, Scheduling, Protocol):
    """Tool turns run as a background job: a recipe started from the web page, a workflow resumed from its run page
    (its chat's turns and checks, the job on the scheduler, the run's saved state)."""


@runtime_checkable
class McpCall(ToolTurn, McpTools, Protocol):
    """One tools/call of an outside MCP client (engine/integrations/mcp_server.py): the tools it is offered, the
    owner's chat and the permission path of a chat turn."""


@runtime_checkable
class ChatDeletion(ChatRemoval, MediaBackends, Protocol):
    """Deleting a chat from the page: everything it holds (ChatRemoval), after asking about its worktree and its
    recordings, and its approved session_end hooks."""


@runtime_checkable
class MediaToolTurn(ToolTurn, MediaBackends, Protocol):
    """A media tool called from the page outside a turn (a painted area of an image edited): the one path of the
    calls from outside a turn, the model that writes its English prompt and ComfyUI."""


@runtime_checkable
class MediaJobs(ChatMedia, ModelJobs, Protocol):
    """A long media job of a chat (a video extended or given a soundtrack): its files, ComfyUI and the voices, the
    model that writes its English prompts, the crash journal that resumes it and the notice when it ends."""


@runtime_checkable
class ForgeReviews(ForgeAccess, ChatModels, Scheduling, Protocol):
    """The forge watcher (engine/integrations/forge/watcher.py): the watched repositories and their drafts, the review
    panel on the chat's models while the engine is idle, the scheduler job and the inbox notice of a ready review."""


@runtime_checkable
class TaskEngines(ModelMedia, MemoryKnowledge, Protocol):
    """Settings > Models and engines (engine/api/models_engines.py): every task's model and engine, the language
    models and their engines, the knowledge index's reranker, speech and ComfyUI."""


@runtime_checkable
class CommentAnswers(ChatModels, Scheduling, Protocol):
    """The comment threads of an artifact (engine/api/routes/files/artifact_runtime.py): the owner's notification of a
    comment for CarlEgid and CarlEgid's answer in its thread, on the chat's models (assistant/artifacts/comment_answer.py)."""


@runtime_checkable
class ChatApprovals(ConversationStorage, PermissionsSandbox, Scheduling, Protocol):
    """A dialog that waits outside a chat turn (a script graph's pause, engine/agents/recipes/graph_pauses.py): its
    chat, its permission request and the bell notice that says it waits."""
