"""
Container of the engine services (composition root).

Creates every component only once and wires them together. The tools, the agents and the APIs receive this object
instead of creating their own dependencies: so every module stays independent and easy to test.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING

from engine.agents.prompts.instruction_packs import InstructionPackLibrary
from engine.agents.prompts.source_registry import SourceRegistry
from engine.agents.chat.title_generator import TitleGenerator
from engine.app.readiness import Readiness
from engine.agents.runs.background_registry import BackgroundTaskRegistry
from engine.agents.runs.transcripts import load_turn_notes
from engine.security.auth.api_keys import ApiKeyStore
from engine.security.auth.user_store import UserStore
from engine.coding.strategies.arena import ArenaStore
from engine.coding.workspace.checkpoints import CheckpointStore
from engine.coding.workspace.worktrees import WorktreeManager
from engine.coding.turn.lessons import LessonStore
from engine.integrations.editor_context import EditorContextStore
from engine.integrations.mcp_catalog import McpConfigStore
from engine.integrations.mcp_oauth import build_mcp_oauth
from engine.integrations.push_notifications import PushService
from engine.memory.conversation_recall import ConversationRecall
from engine.security.guards.injection_guard import InjectionGuardStore
from engine.coding.workspace.read_tracker import FileReadTracker
from engine.coding.workspace.shell_sessions import ShellSessionManager
from engine.integrations.browser.sessions import BrowserSessionManager
from engine.integrations.browser.user_channel import UserBrowserChannel
from engine.assistant.vision_service import VisionService
from engine.core.awareness.location_awareness import LocationAwareness
from engine.core.settings import PROJECT_ROOT, Settings
from engine.llm.context.context_builder import ContextBuilder
from engine.llm.residency.memory_planner import ContextPolicy, MemoryPlanner
from engine.llm.catalogue.model_router import ModelRouter
from engine.maintenance.audit_log import AuditLog
from engine.maintenance.backup_manager import BackupManager
from engine.llm.catalogue.model_registry import ModelRegistry
from engine.llm.backends.ollama_client import OllamaClient
from engine.memory.long_term_memory import LongTermMemory
from engine.assistant.personal.calendar_store import CalendarStore
from engine.memory.memory_extractor import MemoryExtractor
from engine.memory.short_term_memory import ShortTermMemory
from engine.memory.skill_library import SkillLibrary
from engine.memory.user_instructions import UserInstructions
from engine.memory.investigations import Investigations
from engine.memory.working_memory import WorkingMemory
from engine.security.permissions.path_rules import PathRuleStore
from engine.security.permissions.permission_manager import PermissionManager
from engine.assistant.speech.speech_to_text import SpeechToText
from engine.assistant.speech.text_to_speech import TextToSpeech
from engine.assistant.speech.wake_word import WakeWordDetector
from engine.assistant.style.behavior_profiles import BehaviorProfileStore
from engine.assistant.style.output_styles import OutputStyleStore
from engine.assistant.style.personas import PersonaStore
from engine.maintenance.usage_stats import UsageStats
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.share_store import ShareStore
from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database
from engine.storage.file_store import FileStore
from engine.storage.project_store import ProjectStore
from engine.tools.code.python_session import KernelManager
from engine.tools.framework.registry import ToolRegistry
from engine.core.service_views import ConversationStorage, ModelAccess, ResidencyWiring

if TYPE_CHECKING:                 # the components created after the container (at start-up, by their owner, lazily)
    from engine.knowledge.knowledge_index import KnowledgeIndex
    from engine.integrations.browser_extension import BrowserTokenStore
    from engine.integrations.comfyui.comfyui_client import ComfyUIClient
    from engine.integrations.comfyui.server_manager import ComfyUIServerManager
    from engine.agents.chat.attention import AttentionNotifier
    from engine.agents.chat.background_wake import BackgroundWake
    from engine.agents.chat.chat_links import ChatLinks
    from engine.agents.delegation.background import BackgroundAgents
    from engine.agents.custom.library import AgentLibrary
    from engine.agents.custom.saved_prompts import SavedPromptStore
    from engine.agents.runs.task_store import TaskStore
    from engine.agents.specialists.project_assistant import ProjectMemoryStore
    from engine.agents.runs.turn_journal import TurnJournal
    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.assistant.personal.pick_up import PickUpStore
    from engine.assistant.scheduler.batch_jobs import BatchJobRunner
    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.coding.turn.turn_kind_votes import TurnKindVotes
    from engine.domains.everyday.garmin.live import LiveManager
    from engine.domains.everyday.presence.diary import DiaryStore
    from engine.domains.everyday.presence.proactive import PresenceState
    from engine.domains.framework.gate_learning import GateMarks
    from engine.domains.framework.online import OnlineConsentStore
    from engine.assistant.speech.recording import RecordingService
    from engine.integrations.channels.manager import ChannelManager
    from engine.integrations.channels.telegram import TelegramBridge
    from engine.integrations.forge.bot import ForgeBot
    from engine.integrations.forge.watcher import ForgeWatcher, WatchStore
    from engine.integrations.editor_completion import EditorCompletion
    from engine.integrations.mcp_bridge import McpBridge
    from engine.integrations.mcp_oauth import McpOAuthManager
    from engine.integrations.webhooks import WebhookStore
    from engine.llm.activation_steering.backend import SteeringBackend
    from engine.llm.backends.llamacpp.backend import LlamaCppBackend
    from engine.llm.backends.openai_compatible.backend import OpenAICompatibleBackend
    from engine.llm.engines.registry import EngineSelector
    from engine.llm.loaders.folders import ModelFolders
    from engine.llm.loaders.mlx import MlxBackend
    from engine.llm.catalogue.model_queue import ModelQueue
    from engine.llm.residency.ollama_power import OllamaPower
    from engine.llm.residency.residency import ResidencyPolicy
    from engine.memory.agent_skills import AgentSkillLibrary
    from engine.memory.chat_topics import ChatTopics
    from engine.memory.proposals import ProposalStore
    from engine.memory.rule_hooks.store import RuleHookStore
    from engine.memory.user_actions.store import UserActionStore
    from engine.memory.workflow_recording import WorkflowRecorder


def _comfyui(settings: Settings) -> tuple["ComfyUIClient | None", "ComfyUIServerManager | None"]:
    """ComfyUI's client and server manager, only with the media feature (a reduced profile never imports them)."""
    from engine.core.features import active

    if "media" not in active(settings):
        return None, None
    from engine.integrations.comfyui.comfyui_client import ComfyUIClient
    from engine.integrations.comfyui.self_heal import before_trash
    from engine.integrations.comfyui.server_manager import ComfyUIServerManager
    from engine.storage.trash import add_keep_hook

    add_keep_hook(before_trash)          # a model folder CarlEgid trashes stops its own ComfyUI first
    return (ComfyUIClient(settings.comfyui.base_url),
            ComfyUIServerManager(settings.comfyui, settings.paths.data_dir / "comfyui.log"))


def _browser_tokens(settings: Settings, database: Database) -> "BrowserTokenStore | None":
    """The browser extension's tokens, only with the browser feature."""
    from engine.core.features import active

    if "browser" not in active(settings):
        return None
    from engine.integrations.browser_extension import BrowserTokenStore

    return BrowserTokenStore(database)


def _plugin_servers(settings: Settings):
    """The approved MCP servers of the enabled plugins, read when the connectors (re)start (plugins/mcp_servers.py)."""
    def servers() -> dict:
        from engine.integrations.plugins.mcp_servers import plugin_server_configs
        return plugin_server_configs(settings)
    return servers


def _knowledge(settings: Settings, database: Database, ollama: OllamaClient, vision: VisionService):
    """The document index, only with the knowledge feature (97 modules; every user of services.knowledge accepts None)."""
    from engine.core.features import active

    if "knowledge" not in active(settings):
        return None
    from engine.knowledge.knowledge_index import KnowledgeIndex
    from engine.llm.residency.memory_planner import query_gpu_memory

    return KnowledgeIndex(database, ollama, settings.memory.embedding_model, [settings.paths.data_dir],
                          options=settings.knowledge, vision=vision, gpu_probe=query_gpu_memory)


def _cold_notes_after(settings) -> float | None:
    """ollama.cold_drops_past_notes: the keep_alive in seconds (a turn after it drops the past turns' notes), else None;
    ollama.latest_note_only: 0 (every turn drops them: only the note of now stays)."""
    if getattr(settings.ollama, "latest_note_only", False):
        return 0.0
    if not getattr(settings.ollama, "cold_drops_past_notes", False):
        return None
    from engine.llm.residency.external_turns import keep_alive_seconds
    return keep_alive_seconds(settings.ollama.keep_alive)


def _frame_labeler(current_settings):
    """The camera / screen frame labels of the history while interface.camera_frame_labels is on (read per build:
    current_settings() is the live settings)."""
    from engine.storage.camera_frames import frame_labels
    return lambda history: frame_labels(history) if getattr(current_settings().interface, "camera_frame_labels",
                                                            False) else {}


def _tool_registry(settings: Settings) -> ToolRegistry:
    """Every built-in tool (profile full, as before), or only the active features' tools: their modules stay unloaded."""
    from engine.core.features import FEATURES, active
    from engine.tools.framework.registry import default_tools

    running = active(settings)
    return ToolRegistry() if running >= set(FEATURES) else ToolRegistry(default_tools(running))


@dataclass
class EngineServices:
    settings: Settings
    database: Database
    conversations: ConversationStore
    files: FileStore
    ollama: OllamaClient
    models: ModelRegistry
    context_builder: ContextBuilder
    vision: VisionService
    permissions: PermissionManager
    tools: ToolRegistry
    comfy: ComfyUIClient | None                                           # None: the media feature is off (I217 M2)
    comfy_server: ComfyUIServerManager | None
    working_memory: WorkingMemory
    investigations: Investigations
    short_term_memory: ShortTermMemory
    long_term_memory: LongTermMemory
    memory_extractor: MemoryExtractor
    user_instructions: UserInstructions
    profiles: BehaviorProfileStore
    title_generator: TitleGenerator
    stt: SpeechToText
    tts: TextToSpeech
    location: LocationAwareness
    memory_planner: MemoryPlanner
    users: UserStore
    audit: AuditLog
    backups: BackupManager
    kernels: KernelManager | None = None
    calendar: CalendarStore | None = None
    projects: ProjectStore | None = None
    wake_word: WakeWordDetector | None = None
    file_reads: FileReadTracker = field(default_factory=FileReadTracker)   # "read before you modify" rule
    checkpoints: CheckpointStore | None = None                            # restore points of the modified files
    shells: ShellSessionManager = field(default_factory=ShellSessionManager)  # persistent terminals of the chats
    background_tasks: BackgroundTaskRegistry = field(default_factory=BackgroundTaskRegistry)  # chats' background work
    browsers: BrowserSessionManager = field(default_factory=BrowserSessionManager)  # browser agent sessions of the chats
    user_browser: UserBrowserChannel = field(default_factory=UserBrowserChannel)  # the user's own browser (extension, opt-in)
    lessons: LessonStore | None = None                                    # lessons learned from coding errors
    editor: EditorContextStore = field(default_factory=EditorContextStore)  # what the user is looking at in VS Code
    browser_tokens: BrowserTokenStore | None = None                       # pairing of the browser extension
    recall: ConversationRecall | None = None                              # search in past conversations
    personas: PersonaStore | None = None                                  # voice personalities / companions
    output_styles: OutputStyleStore | None = None                         # how the answers are written
    guard: InjectionGuardStore = field(default_factory=InjectionGuardStore)  # defence against instruction injection
    sources: SourceRegistry = field(default_factory=SourceRegistry)          # web sources of the turn ([n] citations)
    readiness: Readiness = field(default_factory=Readiness)                # start-up steps + cached probes (/api/ready)
    instruction_packs: InstructionPackLibrary | None = None                # specialised instructions by kind of task
    artifacts: ArtifactStore | None = None                                 # the accounts' artifacts (docs/ARTIFACTS.md)
    push: PushService | None = None                                        # Web Push notifications
    shares: ShareStore | None = None                                       # read-only links to conversations
    api_keys: ApiKeyStore | None = None                                    # per-user API keys of /v1 (scope, expiry)
    webhooks: WebhookStore | None = None                                   # signed outbound webhooks (owner only)
    mcp_config: McpConfigStore | None = None                               # MCP connectors added from the interface
    mcp_oauth: McpOAuthManager | None = None                               # sign-in of remote MCP servers
    usage: UsageStats | None = None                                        # per-turn usage statistics
    path_rules: PathRuleStore | None = None                                # allow / ask / deny rules per folder
    worktrees: WorktreeManager | None = None                               # isolated copies of the project (Arena)
    arenas: ArenaStore | None = None                                       # Arena attempts waiting to be applied
    tool_selector: ToolSelector | None = None
    skills: SkillLibrary | None = None
    knowledge: KnowledgeIndex | None = None
    router: ModelRouter | None = None
    scheduler: SchedulerService | None = None  # created at start-up (it needs the services themselves)
    mcp: McpBridge | None = None               # started when the engine starts
    llamacpp: LlamaCppBackend | None = None    # optional backend for big MoE models (off unless a model is opted in)
    steering: SteeringBackend | None = None    # optional directional steering (only for registered steered models)
    remote_models: OpenAICompatibleBackend | None = None   # the user's OpenAI-compatible endpoints (remote_models)
    engines: EngineSelector | None = None     # the engine selector (engines.selector), made at its first use
    model_folders: ModelFolders | None = None  # Hugging Face folders of the models folder (engine/llm/loaders, UNS-27)
    mlx: MlxBackend | None = None              # MLX folders on Apple silicon (model_folders.mlx; None elsewhere)
    turn_journal: TurnJournal | None = None    # crash-safe resume, created by the ChatRunner
    task_store: TaskStore | None = None        # durable task state (Run page), created by the ChatRunner
    residency: ResidencyPolicy | None = None   # auxiliary models never evict the loaded one
    model_queue: ModelQueue | None = None      # two users on two models that do not fit together, lazy
    chat_links: ChatLinks | None = None        # open chats, messages between chats, side questions
    background_wake: BackgroundWake | None = None    # a finished background task wakes its idle chat (ChatRunner)
    attention: AttentionNotifier | None = None       # a chat that needs the person tells them (ChatRunner)
    background_agents: BackgroundAgents | None = None    # delegate_task(background=true) runs (ChatRunner)
    chat_topics: ChatTopics | None = None      # topics + one-line summary of the chats (chat archive)
    editor_completion: EditorCompletion | None = None    # VS Code inline completion, lazy
    agent_library: AgentLibrary | None = None            # custom agents (files + assistants)
    saved_prompts: SavedPromptStore | None = None        # personal prompts with {{variables}}
    online_consents: OnlineConsentStore | None = None    # the user's OK to online services
    # created on first use by their accessor (proposal_store, rule_hook_store, user_action_store, recorder_of,
    # agent_skills.library_of, project_assistant._store, turn_kind_votes.store_for, gate_learning.store_for,
    # diary_store, presence_state, garmin live.manager_of, recording_service, pick_up_store, the Ollama power switch;
    # batch_jobs, the channels and the Telegram bridge at start-up or by their routes), declared so a view can name them
    proposals: ProposalStore | None = None               # pending proposal cards (rules, skills, workflows, labels)
    rule_hooks: RuleHookStore | None = None              # learned rules installed as automatic checks (SG-5)
    user_actions: UserActionStore | None = None          # what the user said they would do
    agent_skill_library: AgentSkillLibrary | None = None  # the agent skills (SKILL.md folders)
    workflow_recorder: WorkflowRecorder | None = None    # the chats recording a workflow
    project_memory: ProjectMemoryStore | None = None     # the shared memory of the projects
    turn_kind_votes: TurnKindVotes | None = None         # the user's coding / conversation labels of turns
    agent_gate_marks: GateMarks | None = None            # what the agent gate learned from the user's ratings
    presence_diary: DiaryStore | None = None             # the diary of the person's day (presence)
    presence_state: PresenceState | None = None          # last activity and nudges per person (presence)
    batch_jobs: BatchJobRunner | None = None             # the nightly batch jobs, started with the scheduler
    garmin_live: LiveManager | None = None               # the live workout session of the watch
    recordings: RecordingService | None = None           # the recordings of meetings and calls
    pick_up: PickUpStore | None = None                   # what to pick up again (cards of interrupted work)
    ollama_power: OllamaPower | None = None              # the switch that stops and restarts Ollama
    channels: ChannelManager | None = None               # the messaging channels (Telegram, Slack, e-mail...)
    telegram: TelegramBridge | None = None               # the Telegram bridge among the channels
    forge_watch_store: WatchStore | None = None          # the watched repositories and their review drafts
    forge_watcher: ForgeWatcher | None = None            # the pull-request reviews of the watched repositories
    forge_bot: ForgeBot | None = None                    # the @carlegid bot of the watched repositories


def build_services(settings: Settings) -> EngineServices:
    from engine.core import persons
    persons.configure(settings.paths.data_dir, legacy=settings.storage.legacy_persons)   # the Entity's home
    from engine.storage import temporary_chat
    temporary_chat.configure(settings.paths.data_dir)   # where the temporary chats keep what they make (TEMPORARY_CHAT)
    from engine.storage import media_home
    media_home.configure(settings.paths.data_dir)   # every file in the media folder of its person or of CarlEgid
    from engine.assistant.corrections import registry

    registry.configure(settings.paths.data_dir)   # the one registry of the persons' errors (TODO_LIST R28.7)
    from engine.assistant.corrections import languages as correction_languages   # R28.5, each off until checked

    correction_languages.configure(getattr(getattr(settings, "agent", None), "correction_languages", None))
    from engine.sandbox.network.settings import load_saved
    load_saved(settings)          # the limited sandbox network chosen in Settings, over the configuration files
    from engine.assistant.style.gender_choice import load_saved as load_gender
    load_gender(settings)         # the grammatical gender CarlEgid uses about itself, chosen in the interface
    from engine.integrations import mcp_stats
    mcp_stats.configure(settings.paths.data_dir)   # measured quality of every connector (Settings > Connectors)
    from engine.integrations.mcp_web import load_saved as load_mcp_web
    load_mcp_web(settings)        # the MCP-W chip's switch, chosen in the interface
    if (settings.paths.data_dir / "openapi_connectors.json").is_file():   # FEAT-5: none imported, nothing read
        from engine.integrations.connectors.openapi_import import load as load_imported
        load_imported(settings)
    if (settings.paths.data_dir / "connectors.json").is_file():   # none saved: nothing of the package imported
        from engine.integrations.connectors.saved import load_saved as load_connectors
        load_connectors(settings)  # the native connectors set in Settings > Connectors, over settings.yaml
    from engine.core.platform import net_activity
    net_activity.install()        # the WEB icon: httpx requests to the Internet are counted (no I/O)
    from engine.integrations.comfyui.music_choice import load_saved as load_music_choice
    load_music_choice(settings)   # the song generator chosen in Settings (none saved: the configured one)
    services = _build_core_services(settings)
    from engine.storage import media_owner
    media_home.use_lookup(media_owner.lookup(services.database, settings.paths.data_dir))   # a chat's owner by its id
    _configure_net_block(services)    # the WEB button: a user's Internet block, for his work only
    _attach_telemetry(settings)   # telemetry.enabled: the OTLP export of the turns (off: nothing of it imported)
    from engine.core.features import active as active_features
    if "backends" in active_features(settings):   # llama.cpp server and steering (a profile without them: None, unloaded)
        from engine.llm.backends.llamacpp import attach_llamacpp_backend
        services.llamacpp = attach_llamacpp_backend(services)
        from engine.agents.loop.tool_call_repair import parse_text_tool_calls
        from engine.llm.activation_steering.backend import attach_steering_backend
        services.steering = attach_steering_backend(services, parse_text_tool_calls)
    from engine.agents.tool_choice.tool_selector import ToolSelector
    services.tool_selector = ToolSelector(services.tools, services.ollama, settings.memory.embedding_model,
                                          cache_path=settings.paths.data_dir / "cache" / "tool_embeddings.npz")
    from engine.tools.code.octave import KEYWORDS as OCTAVE_KEYWORDS
    services.tool_selector.add_keyword_tools(OCTAVE_KEYWORDS, ("octave_run",))     # GNU Octave (D109): keyword only
    from engine.memory.chat_topics import ChatTopics
    services.chat_topics = ChatTopics(services.database, services.ollama, settings.ollama.title_model)
    from engine.agents.custom.library import AgentLibrary
    from engine.agents.custom.saved_prompts import SavedPromptStore
    services.agent_library = AgentLibrary(services.profiles)            # custom agents: files + assistants
    services.saved_prompts = SavedPromptStore(settings.paths.data_dir / "saved_prompts.json")
    from engine.domains.framework import online as domain_online, registry as domain_agents
    services.online_consents = domain_online.OnlineConsentStore(settings.paths.data_dir / "online_consents.json")
    if "agents" in active_features(settings):  # a reduced profile without the agents: none imported (I217 M2)
        domain_agents.install(services)       # main-loop tools of the domain agents (keyword-only); none = no change
    services.context_builder.history_ceiling = services.memory_planner.history_ceiling   # grow before compaction
    services.context_builder.frame_labeler = _frame_labeler(lambda: services.settings)   # interface.camera_frame_labels (off: {})
    if services.settings.audio.native_input:            # A63-11 direct audio input (off: not imported)
        from engine.llm.context.audio_input import AudioInput
        services.context_builder.audio_input = AudioInput(lambda: services.settings.audio,
                                                          record=services.conversations.set_attachments)
    if services.memory_planner.policy.one_context:        # one context per loaded model (llm/context/context_hold.py)
        services.ollama.context_floor = services.memory_planner.need_floor_for
    if getattr(settings.memory, "memory_files", False):     # RG-5: the memories as files, both ways (off: not imported)
        from engine.memory.long_term_memory.files import install as install_memory_files
        install_memory_files(services)
    if ((settings.integrations or {}).get("connectors") or {}).get("services"):   # none configured: nothing imported
        from engine.integrations.connectors.hub import keyword_entries
        for pattern, names in keyword_entries(services.tools):   # keyword-only connector tools: offered when named
            services.tool_selector.add_keyword_tools(pattern, names)
    _attach_remote_models(services)           # remote_models.enabled: the user's own endpoints as main models
    _attach_model_folders(services)           # model_folders.scan / .mlx (UNS-27): nothing when both are off
    _attach_residency(services)
    for part in [name for name in ("memory_reuse", "throughput") if getattr(settings.engines, name)]:  # RT-7, RT-9
        import_module(f"engine.llm.engines.{part}").attach(services)   # their switches off: never imported
    from engine.security.privacy.sensitive import attach_database
    attach_database(services.database)        # confidential chats marked by chat id are persisted with the chat
    services.permissions.grants.attach_database(services.database)   # impact grants of 1 hour / per project survive restarts
    return services


def _configure_net_block(services: ConversationStorage) -> None:
    """engine/core/platform/net_block.py: its saved state, the framework owner (a turn without a user), the sockets."""
    from engine.core.platform import net_block
    from engine.security.auth.access_policy import ROLE_ADMIN

    try:
        owner = next((user["id"] for user in services.users.list_users() if user.get("role") == ROLE_ADMIN), "")
    except Exception:                                   # no user store (tests, a reduced profile): None is the owner
        owner = ""
    net_block.configure(services.settings.paths.data_dir, owner)
    net_block.install(trap="engine.sandbox.network.trap")   # WEB red: programs run inside the network trap
    from engine.core.platform import agents_block      # the Agenti button: the same owner, the same data folder
    agents_block.configure(services.settings.paths.data_dir, owner)


def _attach_telemetry(settings: Settings) -> None:
    """The OpenTelemetry exporter (engine/core/telemetry), its collector headers from the secret store, and the metric
    store of GET /metrics (telemetry.prometheus)."""
    from engine.core import telemetry

    if not settings.telemetry.enabled:
        telemetry.reset()
        if settings.telemetry.prometheus:
            telemetry.configure(settings)
        return
    from engine.integrations.channels.common import SecretStore

    headers = SecretStore(Path(settings.paths.data_dir) / "secrets", "otlp_headers", settings.telemetry.headers_env_var)
    telemetry.configure(settings, headers=headers.token)


def _attach_remote_models(services: ModelAccess) -> None:
    """The OpenAI-compatible backend, its secrets from the store and the confidential-chat gate (None when off): the
    owner's endpoints (remote_models.enabled), the panel's provider connections (remote_models.anthropic ...) and the
    model servers on this computer (remote_models.colibri / .vllm / .strata .enabled)."""
    from engine.core.settings.models import LOCAL_SERVER_SETTINGS

    remote = services.settings.remote_models            # read here: nothing is imported while all of it is off
    local_on = any(getattr(getattr(remote, name, None), "enabled", False) for name in LOCAL_SERVER_SETTINGS)
    if not (remote.enabled or remote.anthropic or remote.openrouter or local_on):
        return
    from engine.agents.loop.remote_gate import attach_settings, backend_hooks
    from engine.integrations.remote_model_secrets import reader
    from engine.llm.backends.openai_compatible import attach_remote_models

    attach_settings(services.settings)        # a call outside a turn: what the owner assigned to a person
    services.remote_models = attach_remote_models(services, credentials=reader(services.settings),
                                                  **backend_hooks())   # gate, effort, the cloud step's watch


def _attach_model_folders(services: ModelAccess) -> None:
    """UNS-27: the convertible Hugging Face folders in the model list, and MLX on Apple silicon (both off by default)."""
    config = services.settings.model_folders
    if config.scan:
        from engine.llm.loaders.folders import attach_model_folders
        attach_model_folders(services)
    if config.mlx:
        from engine.llm.loaders.mlx import attach_mlx
        services.mlx = attach_mlx(services)


def _attach_residency(services: ResidencyWiring) -> None:
    """One residency policy shared by every component that runs auxiliary models."""
    from engine.llm.residency.residency import ResidencyPolicy
    config = services.settings.residency
    services.residency = ResidencyPolicy(services.ollama, services.models, enabled=config.enabled,
                                         idle_seconds=config.idle_seconds,
                                         defer_side_calls=getattr(config, "defer_side_calls", True),
                                         chat_quiet_seconds=getattr(config, "chat_quiet_seconds", 0),
                                         extend_chat_prefix=str(getattr(config, "extend_chat_prefix", "auto")),
                                         second_slot=str(getattr(config, "second_slot", "auto")),
                                         rewarm_chat_cache=str(getattr(config, "rewarm_chat_cache", "off")),
                                         side_calls_yield=bool(getattr(config, "side_calls_yield", True)))
    services.residency.backend = services.llamacpp   # the model CarlEgid's llama-server serves counts as loaded
    services.residency.remote = services.remote_models   # a remote model takes no memory here
    services.residency.max_loaded_setting = getattr(services.settings.ollama, "max_loaded_models", None)
    # Embeddings on the CPU while the VRAM is tight (performance.embedding_device): "fits beside" is residency's answer
    performance = getattr(services.settings, "performance", None)
    services.ollama.embedding_device = str(getattr(performance, "embedding_device", "auto") or "auto").lower()
    services.ollama.embed_fits = services.residency.fits_alongside
    if server := str(getattr(services.settings.memory, "embedding_server", "") or "").strip():   # "" = Ollama
        services.ollama.embedding_servers = {services.settings.memory.embedding_model: server}
    for component in (services.short_term_memory, services.memory_extractor, services.title_generator, services.router,
                      services.chat_topics, services.knowledge):
        if component is not None:
            component.residency = services.residency
    if services.knowledge is not None:
        from engine.app.document_sources import attach_document_sources
        from engine.security.auth.user_groups import collection_gate

        # Mailbox, Browsing and document-connector sources (PC-4.5): their syncers and mirror folders
        attach_document_sources(services.knowledge, services.settings)
        # The groups' limit on the collections other accounts share (FEAT-19): listed and searched only when allowed
        services.knowledge.collection_gate = collection_gate(services)
        services.knowledge.reranker_llama = lambda: import_module("engine.knowledge.reranker_server").llama_config(
            services.settings, services.llamacpp)    # the reranker's llama-server: imported at the first rerank


def _chat_database(settings: Settings) -> Database:
    """The chats' database: the framework's file with the conversations file attached (person_split.py)."""
    return Database(settings.paths.database_file, settings.paths.conversations_file)


def _build_core_services(settings: Settings) -> EngineServices:
    paths = settings.paths
    from engine.storage import media_home, media_places
    import engine.agents.tool_choice.toolbox  # noqa: F401  (gives the sandbox the presets' network switch)
    from engine.formats.photos.convert import configure as configure_photos
    configure_photos(getattr(settings, "photos", None))     # PSD / RAW / EXR / HEIC previews for the vision models
    from engine.formats.graphics import configure as configure_graphics
    configure_graphics(getattr(settings, "graphics", None))  # limits of the graphics readers (engine/formats/graphics)
    database = _chat_database(settings)
    files = FileStore(database, paths.files_dir)
    ollama = OllamaClient(settings.ollama.base_url, settings.ollama.request_timeout_s, settings.ollama.keep_alive)
    # Context guard (engine/llm/context/call_context.py) and the learned token correction kept across restarts
    ollama.context_guard = bool(getattr(settings.ollama, "context_overflow_guard", True))
    ollama.schema_subset = bool(getattr(settings.agent, "tool_schema_subset", True))   # schema_subset.py (Ollama)
    from engine.llm.catalogue.ollama_template_copies import copies_for
    ollama.template_copies = copies_for(settings)      # the owner's chat templates on Ollama models (UNS-13)
    from engine.llm.context.context_builder import configure_token_calibration
    configure_token_calibration(paths.data_dir / "token_calibration.json"
                                if getattr(settings.ollama, "persist_token_calibration", True) else None)
    models = ModelRegistry(ollama, paths.models_dir)
    from engine.llm.residency.memory_planner import query_gpu_memory
    vision = VisionService(ollama, models, files, settings.ollama.vision_model, settings.ollama.vision_model_quality,
                           settings.ollama.vision_quality_min_vram_mb, gpu_probe=query_gpu_memory,
                           owner_framing=settings.ollama.vision_owner_framing)
    long_term = LongTermMemory(database, ollama, settings.memory.embedding_model, mirror_dir=paths.memory_dir,
                               review_days_fact=settings.memory.review_days_fact, review_days_feedback=settings.memory.review_days_feedback)
    long_term.plan_labels, long_term.dated = (bool(getattr(settings.memory, key, False))   # the index: plans dated,
                                              for key in ("plan_dates", "dated_memory"))  # expired facts out (EV-4)
    conversations = ConversationStore(database)
    users = UserStore(database, settings)
    from engine.storage import media_accounts
    media_accounts.use_store(users)            # the accounts' folders: a user's own media (his voice, his watch)
    from engine.integrations.webhooks import WebhookStore
    comfy, comfy_server = _comfyui(settings)

    services = EngineServices(
        settings=settings, database=database,
        conversations=conversations,
        # Injection taint survives restarts: rebuilt from the stored transcript of the chat
        guard=InjectionGuardStore(loader=conversations.list_messages, notes_loader=lambda conversation_id: list(
            load_turn_notes(database, conversation_id).values())),
        files=files,
        ollama=ollama,
        models=models,
        context_builder=ContextBuilder(settings.ollama.num_ctx, image_describer=vision.describe_attachment,
                                       cold_after_s=_cold_notes_after(settings)),
        vision=vision,
        permissions=PermissionManager(settings.agent.permissions,
                                      confirm_external=getattr(settings.agent, "confirm_external_actions", True),
                                      confirm_installs=getattr(settings.agent, "confirm_installs", True)),
        tools=_tool_registry(settings),
        comfy=comfy,
        comfy_server=comfy_server,
        working_memory=WorkingMemory(database),
        investigations=Investigations(database),
        short_term_memory=ShortTermMemory(database, ollama, settings.memory.summary_model),
        long_term_memory=long_term,
        memory_extractor=MemoryExtractor(ollama, settings.ollama.title_model, long_term, settings=settings.memory),
        user_instructions=UserInstructions(paths.memory_dir / "INSTRUCTIONS.md"),
        profiles=BehaviorProfileStore(paths.data_dir / "behavior_profiles.json"),
        personas=PersonaStore(paths.data_dir / "personas.json"),
        output_styles=OutputStyleStore(paths.data_dir / "output_styles.json"),
        title_generator=TitleGenerator(ollama, settings.ollama.title_model),
        stt=SpeechToText(settings.speech, speed_file=paths.data_dir / "stt_speed.json", models_dir=paths.models_dir),
        tts=TextToSpeech(settings.speech, aligned_dir=media_home.media_of(media_home.system_home(paths.data_dir))
                         / media_places.PIPER, lexicon_dir=paths.data_dir,
                         aligned_legacy=paths.data_dir / "cache" / "piper_aligned"),
        location=LocationAwareness(settings.location, store=paths.data_dir / "location_last.json"),
        memory_planner=MemoryPlanner(ollama, settings.ollama.num_ctx, settings.ollama.gpu_layers,
                                     overrides_file=settings.paths.data_dir / "context_overrides.json",
                                     policy=ContextPolicy.from_settings(settings)),
        users=users,
        audit=AuditLog(database),
        backups=BackupManager(settings, database),
        kernels=KernelManager(),
        projects=ProjectStore(database),
        wake_word=WakeWordDetector(settings.speech.wake_word_model, settings.speech.wake_words),
        calendar=CalendarStore(database, {"url": settings.calendar.get("caldav_url"), **settings.calendar}),
        knowledge=_knowledge(settings, database, ollama, vision),
        skills=SkillLibrary(database, ollama, settings.memory.embedding_model, paths.data_dir / "skills"),
        router=ModelRouter(ollama, settings.router.fast_model, settings.router.agent_model) if settings.router.enabled else None,
        checkpoints=CheckpointStore(paths.data_dir / "checkpoints"),
        lessons=LessonStore(database),
        recall=ConversationRecall(database, ollama, settings.memory.embedding_model),
        artifacts=ArtifactStore(database, paths.data_dir / "artifacts"),
        push=PushService(database, paths.data_dir / "push", settings=settings),
        shares=ShareStore(database),
        api_keys=ApiKeyStore(database, users),
        webhooks=WebhookStore(database, paths.data_dir / "secrets"),
        browser_tokens=_browser_tokens(settings, database),
        mcp_config=McpConfigStore(paths.data_dir / "mcp_servers.json", plugins=_plugin_servers(settings)),
        mcp_oauth=build_mcp_oauth(paths.data_dir),
        usage=UsageStats(database, paths.data_dir / "bench" / "results.jsonl"),
        path_rules=PathRuleStore(database),
        worktrees=WorktreeManager(paths.data_dir / "worktrees"),
        arenas=ArenaStore(paths.data_dir / "arenas"),
        instruction_packs=InstructionPackLibrary(PROJECT_ROOT / "config" / "instruction_packs", paths.data_dir / "instruction_packs",
                                                 settings=lambda: settings),
    )
    if ((settings.integrations or {}).get("connectors") or {}).get("services"):   # none configured: nothing imported
        from engine.integrations.connectors import hub as connectors
        connectors.install(services.tools, services.permissions, settings)   # the ones turned on (no I/O)
    return services
