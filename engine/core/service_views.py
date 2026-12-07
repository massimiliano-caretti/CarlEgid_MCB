"""
Narrow views of the engine services (AR-11).

EngineServices (engine/app/container.py) is the composition root: one object with every component, handed to the
tools (ToolContext.services), the agents and the routes. A function that needs two of its seventy fields should not
depend on all of them, so each group below is a typing.Protocol that EngineServices satisfies STRUCTURALLY: nothing
is wrapped, nothing changes at run time, no dependency-injection framework, no cost (the container is passed as it
is; only the annotation of the parameter is narrower). New and touched code declares the narrowest view it uses;
the code moves over one area per round (tools/framework first).

Each member is declared with EXACTLY the container's annotation (tests/unit/core/test_service_views.py checks it and
that a built container is an instance of every view). The types are imported for the type checker only, so this
module imports nothing of the engine at run time (engine.core stays at the bottom, .importlinter).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from engine.agents.custom.library import AgentLibrary
    from engine.agents.custom.saved_prompts import SavedPromptStore
    from engine.agents.prompts.instruction_packs import InstructionPackLibrary
    from engine.agents.prompts.source_registry import SourceRegistry
    from engine.agents.runs.background_registry import BackgroundTaskRegistry
    from engine.agents.chat.attention import AttentionNotifier
    from engine.agents.chat.background_wake import BackgroundWake
    from engine.agents.chat.chat_links import ChatLinks
    from engine.agents.delegation.background import BackgroundAgents
    from engine.agents.runs.task_store import TaskStore
    from engine.agents.runs.turn_journal import TurnJournal
    from engine.agents.specialists.project_assistant import ProjectMemoryStore
    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.app.readiness import Readiness
    from engine.assistant.artifacts.store import ArtifactStore
    from engine.assistant.personal.calendar_store import CalendarStore
    from engine.assistant.personal.pick_up import PickUpStore
    from engine.assistant.scheduler.batch_jobs import BatchJobRunner
    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.assistant.speech.recording import RecordingService
    from engine.assistant.speech.speech_to_text import SpeechToText
    from engine.assistant.speech.text_to_speech import TextToSpeech
    from engine.assistant.speech.wake_word import WakeWordDetector
    from engine.assistant.style.behavior_profiles import BehaviorProfileStore
    from engine.assistant.style.output_styles import OutputStyleStore
    from engine.assistant.style.personas import PersonaStore
    from engine.assistant.vision_service import VisionService
    from engine.coding.strategies.arena import ArenaStore
    from engine.coding.turn.lessons import LessonStore
    from engine.coding.turn.turn_kind_votes import TurnKindVotes
    from engine.coding.workspace.checkpoints import CheckpointStore
    from engine.coding.workspace.read_tracker import FileReadTracker
    from engine.coding.workspace.shell_sessions import ShellSessionManager
    from engine.coding.workspace.worktrees import WorktreeManager
    from engine.core.awareness.location_awareness import LocationAwareness
    from engine.core.settings import Settings
    from engine.domains.everyday.garmin.live import LiveManager
    from engine.domains.everyday.presence.diary import DiaryStore
    from engine.domains.everyday.presence.proactive import PresenceState
    from engine.domains.framework.gate_learning import GateMarks
    from engine.domains.framework.online import OnlineConsentStore
    from engine.integrations.browser.sessions import BrowserSessionManager
    from engine.integrations.browser.user_channel import UserBrowserChannel
    from engine.integrations.browser_extension import BrowserTokenStore
    from engine.integrations.channels.manager import ChannelManager
    from engine.integrations.channels.telegram import TelegramBridge
    from engine.integrations.comfyui.comfyui_client import ComfyUIClient
    from engine.integrations.comfyui.server_manager import ComfyUIServerManager
    from engine.integrations.editor_completion import EditorCompletion
    from engine.integrations.editor_context import EditorContextStore
    from engine.integrations.forge.bot import ForgeBot
    from engine.integrations.forge.watcher import ForgeWatcher, WatchStore
    from engine.integrations.mcp_bridge import McpBridge
    from engine.integrations.mcp_catalog import McpConfigStore
    from engine.integrations.mcp_oauth import McpOAuthManager
    from engine.integrations.push_notifications import PushService
    from engine.integrations.webhooks import WebhookStore
    from engine.knowledge.knowledge_index import KnowledgeIndex
    from engine.llm.activation_steering.backend import SteeringBackend
    from engine.llm.backends.llamacpp.backend import LlamaCppBackend
    from engine.llm.backends.openai_compatible.backend import OpenAICompatibleBackend
    from engine.llm.backends.ollama_client import OllamaClient
    from engine.llm.catalogue.model_queue import ModelQueue
    from engine.llm.catalogue.model_registry import ModelRegistry
    from engine.llm.catalogue.model_router import ModelRouter
    from engine.llm.context.context_builder import ContextBuilder
    from engine.llm.residency.memory_planner import MemoryPlanner
    from engine.llm.residency.ollama_power import OllamaPower
    from engine.llm.residency.residency import ResidencyPolicy
    from engine.maintenance.audit_log import AuditLog
    from engine.maintenance.backup_manager import BackupManager
    from engine.maintenance.usage_stats import UsageStats
    from engine.memory.agent_skills import AgentSkillLibrary
    from engine.memory.chat_topics import ChatTopics
    from engine.memory.conversation_recall import ConversationRecall
    from engine.memory.long_term_memory import LongTermMemory
    from engine.memory.memory_extractor import MemoryExtractor
    from engine.memory.proposals import ProposalStore
    from engine.memory.short_term_memory import ShortTermMemory
    from engine.memory.skill_library import SkillLibrary
    from engine.memory.user_actions.store import UserActionStore
    from engine.memory.user_instructions import UserInstructions
    from engine.memory.investigations import Investigations
    from engine.memory.working_memory import WorkingMemory
    from engine.memory.workflow_recording import WorkflowRecorder
    from engine.security.auth.api_keys import ApiKeyStore
    from engine.security.auth.user_store import UserStore
    from engine.security.guards.injection_guard import InjectionGuardStore
    from engine.security.permissions.path_rules import PathRuleStore
    from engine.security.permissions.permission_manager import PermissionManager
    from engine.storage.canvas_store import CanvasStore
    from engine.storage.conversation_store import ConversationStore
    from engine.storage.database import Database
    from engine.storage.file_store import FileStore
    from engine.storage.project_store import ProjectStore
    from engine.storage.share_store import ShareStore
    from engine.tools.code.python_session import KernelManager
    from engine.tools.framework.registry import ToolRegistry


@runtime_checkable
class SettingsView(Protocol):
    """Only the settings (every view below includes them)."""
    settings: Settings


@runtime_checkable
class ModelAccess(SettingsView, Protocol):
    """Talking to the models: the clients, the catalogue, the router, the context, the residency policy and the switch
    that stops and restarts Ollama."""
    ollama: OllamaClient
    models: ModelRegistry
    router: ModelRouter | None
    context_builder: ContextBuilder
    memory_planner: MemoryPlanner
    residency: ResidencyPolicy | None
    model_queue: ModelQueue | None
    llamacpp: LlamaCppBackend | None
    steering: SteeringBackend | None
    remote_models: OpenAICompatibleBackend | None
    ollama_power: OllamaPower | None


@runtime_checkable
class ConversationStorage(SettingsView, Protocol):
    """The stores of the chats and of what belongs to them: database, conversations, files, users (and their API
    keys), projects, the accounts' artifacts, the web sources cited in a chat's turn."""
    database: Database
    conversations: ConversationStore
    files: FileStore
    users: UserStore
    api_keys: ApiKeyStore | None
    projects: ProjectStore | None
    shares: ShareStore | None
    canvas: CanvasStore | None
    project_memory: ProjectMemoryStore | None
    artifacts: ArtifactStore | None
    sources: SourceRegistry


@runtime_checkable
class MemoryKnowledge(SettingsView, Protocol):
    """What the assistant remembers and knows: the memories, instructions, recall, knowledge index, skills, and what
    it learned from the user's labels (the kind of a turn, the agent gate's misses)."""
    working_memory: WorkingMemory
    investigations: Investigations
    short_term_memory: ShortTermMemory
    long_term_memory: LongTermMemory
    memory_extractor: MemoryExtractor
    user_instructions: UserInstructions
    recall: ConversationRecall | None
    knowledge: KnowledgeIndex | None
    skills: SkillLibrary | None
    lessons: LessonStore | None
    chat_topics: ChatTopics | None
    proposals: ProposalStore | None
    user_actions: UserActionStore | None
    agent_skill_library: AgentSkillLibrary | None
    workflow_recorder: WorkflowRecorder | None
    turn_kind_votes: TurnKindVotes | None
    agent_gate_marks: GateMarks | None


@runtime_checkable
class PermissionsSandbox(SettingsView, Protocol):
    """Deciding and confining what runs: permissions, path rules, guards, audit, kernels, shells, worktrees, the Arena
    attempts waiting to be applied and the user's OK to online services."""
    permissions: PermissionManager
    path_rules: PathRuleStore | None
    file_reads: FileReadTracker
    checkpoints: CheckpointStore | None
    guard: InjectionGuardStore
    audit: AuditLog
    kernels: KernelManager | None
    shells: ShellSessionManager
    worktrees: WorktreeManager | None
    online_consents: OnlineConsentStore | None
    arenas: ArenaStore | None


@runtime_checkable
class MediaBackends(SettingsView, Protocol):
    """Images, vision and speech: ComfyUI, the vision service, speech to text and back, the wake word, the
    recordings of meetings and calls."""
    comfy: ComfyUIClient | None                 # None: the media feature is off (I217 M2)
    comfy_server: ComfyUIServerManager | None
    vision: VisionService
    stt: SpeechToText
    tts: TextToSpeech
    wake_word: WakeWordDetector | None
    recordings: RecordingService | None


@runtime_checkable
class ToolCatalogue(SettingsView, Protocol):
    """The registered tools and the selector that offers them to the model."""
    tools: ToolRegistry
    tool_selector: ToolSelector | None


@runtime_checkable
class Scheduling(SettingsView, Protocol):
    """The scheduled tasks, the chats' background work, the durable task state and the turns' crash-safe journal, the
    calendar, push notices and the signed outbound webhooks."""
    scheduler: SchedulerService | None
    task_store: TaskStore | None
    turn_journal: TurnJournal | None
    background_tasks: BackgroundTaskRegistry
    calendar: CalendarStore | None
    push: PushService | None
    webhooks: WebhookStore | None


@runtime_checkable
class McpAccess(SettingsView, Protocol):
    """The MCP bridge to the connected servers, the connectors added from the interface and their sign-in."""
    mcp: McpBridge | None
    mcp_config: McpConfigStore | None
    mcp_oauth: McpOAuthManager | None


@runtime_checkable
class AgentCatalogue(SettingsView, Protocol):
    """The custom agents, the behaviour profiles they build on, the instruction packs of the specialists, the user's
    saved prompts, the voice personas and the output styles."""
    agent_library: AgentLibrary | None
    profiles: BehaviorProfileStore
    instruction_packs: InstructionPackLibrary | None
    saved_prompts: SavedPromptStore | None
    personas: PersonaStore | None
    output_styles: OutputStyleStore | None


@runtime_checkable
class Presence(Scheduling, Protocol):
    """The user's here and now: the day (the diary), the last activity and nudges, the running batch jobs, the
    live workout session, where the user is (the location) and what to pick up again, with the time (scheduler,
    calendar)."""
    location: LocationAwareness
    presence_diary: DiaryStore | None
    presence_state: PresenceState | None
    batch_jobs: BatchJobRunner | None
    garmin_live: LiveManager | None
    pick_up: PickUpStore | None


@runtime_checkable
class BrowserAccess(SettingsView, Protocol):
    """The browsers: the agent's sessions of the chats, the user's own browser (the extension) and its pairing."""
    browsers: BrowserSessionManager
    user_browser: UserBrowserChannel
    browser_tokens: BrowserTokenStore | None


@runtime_checkable
class EditorAccess(SettingsView, Protocol):
    """The editor (VS Code): what the user is looking at and the inline completion."""
    editor: EditorContextStore
    editor_completion: EditorCompletion | None


@runtime_checkable
class BackupAccess(SettingsView, Protocol):
    """The backups of the data folder."""
    backups: BackupManager


@runtime_checkable
class ChatActivity(SettingsView, Protocol):
    """The life of the open chats: the links between them, a finished background task waking its chat, the notices
    of a chat that needs the person, the background agents and the per-turn usage statistics."""
    chat_links: ChatLinks | None
    background_wake: BackgroundWake | None
    attention: AttentionNotifier | None
    background_agents: BackgroundAgents | None
    usage: UsageStats | None


@runtime_checkable
class MessagingChannels(SettingsView, Protocol):
    """The messaging channels started (Telegram, Slack, e-mail...) and the Telegram bridge among them."""
    channels: ChannelManager | None
    telegram: TelegramBridge | None


@runtime_checkable
class ForgeAccess(SettingsView, Protocol):
    """The forges (GitHub, GitLab...) watched, created on first use: the repositories and their review drafts, the
    reviews of their pull requests and the @carlegid bot."""
    forge_watch_store: WatchStore | None
    forge_watcher: ForgeWatcher | None
    forge_bot: ForgeBot | None


# Unions of views, for the functions that read several groups (a Protocol has no intersection type).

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


VIEWS = (SettingsView, ModelAccess, ConversationStorage, MemoryKnowledge, PermissionsSandbox, MediaBackends,
         ToolCatalogue, Scheduling, McpAccess, AgentCatalogue, Presence, ChatMemory, ChatModels, ChatContext,
         ChatAgenda, ToolTurn, ChatWorkspace, McpTools, Channels, UserExtensions, PresenceMemory, ModelTools,
         TurnReview, GateTurn, CompatApi, EngineReadiness, BrowserAccess, EditorAccess, BackupAccess,
         ChatActivity, MessagingChannels, ChannelChats, ChannelBridges, EditorWork, BrowserChats, ChatTools, SpokenAnswer,
         ChatPresence, FeedbackTurn, UnattendedRun, AccountData, ModelMemory, ChatMedia, ChatAgents, ModelMedia,
         SandboxJobs, ChatProcesses, SandboxMedia, ProjectSetup, ForgeAccess, BackgroundWork, ChatWake, MemoryTools,
         BatchWork, Recordings, SideQuestion, EngineHealth, IdleComponents, IdlePresence, ForgeWork,
         ChatSettings, ModelJobs, CompatMedia, AgentTools, PresenceMedia)
