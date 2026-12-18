"""
The groups of the narrow service views (AR-11, engine/core/service_views): each group of components of
EngineServices is a typing.Protocol the container satisfies structurally; unions.py combines them. Each member is
declared with EXACTLY the container's annotation; the types are imported for the type checker only, so this module
imports nothing of the engine at run time (engine.core stays at the bottom, .importlinter).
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
    from engine.memory.rule_hooks.store import RuleHookStore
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
    rule_hooks: RuleHookStore | None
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

