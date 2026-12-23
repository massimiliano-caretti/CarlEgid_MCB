"""The root Settings object and the server, paths and interface sections."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


from engine.core import legacy_ids
from engine.core.settings.agent import LoopSettings
from engine.core.settings.config_files import PROJECT_ROOT
from engine.core.settings.data import BatchJobSettings, KnowledgeSettings, StorageSettings
from engine.core.settings.features import FeaturesSettings
from engine.core.settings.performance import PerformanceSettings, TelemetrySettings
from engine.core.settings.everyday import (
    HistorySettings,
    PresenceSettings,
    WritingSettings,
)
from engine.core.settings.domain_agents import (
    AcademicSettings,
    CookingSettings,
    FitnessSettings,
    GarminSettings,
    MusicSettings,
    PersonalFinanceSettings,
    PsychologySettings,
    SocialScienceSettings,
    ArgusSettings,
    SocietySettings,
    TeacherSettings,
    TranslationSettings,
    TravelSettings,
)
from engine.core.settings.formats import (
    CadSettings,
    DiagramsSettings,
    FinanceSettings,
    FiscalSettings,
    FritzingSettings,
    GeoSettings,
    GraphicsSettings,
    HealthSettings,
    JuliaSettings,
    LangpacksSettings,
    LegalDocsSettings,
    LegislationSettings,
    MathSettings,
    MedImagingSettings,
    MidiSettings,
    Model3DSettings,
    Scene3DSettings,
    MusicFilesSettings,
    NotationSettings,
    PhotoSettings,
    PimSettings,
    PythonPackSettings,
    ScienceSettings,
    SignaturesSettings,
    SqliteSettings,
    SubtitleSettings,
    VideoSettings,
)
from engine.core.settings.integrations import (
    BrowserAgentSettings,
    CameraSettings,
    HomeAssistantSettings,
    LocationSettings,
    ScienceDbSettings,
)
from engine.core.settings.models import (
    EditorCompletionSettings,
    EnginesSettings,
    LlamaCppSettings,
    ModelFoldersSettings,
    RemoteModelsSettings,
    ResidencySettings,
    SteeringSettings,
    VirtualContextSettings,
    WebSettings,
)
from engine.core.settings.remote_workspace import RemoteWorkspaceSettings
from engine.core.settings.coding_harnesses import CodingHarnessesSettings
from engine.core.settings.sandbox_section import SandboxSettings
from engine.core.settings.agent_bridge import AgentBridgeSettings
from engine.core.settings.safety import AuthSettings, SafetySettings, ToolsSettings
from engine.core.settings.assets3d import Assets3DSettings
from engine.core.settings.lab import LabSettings, ReasoningSettings
from engine.core.settings.games import GamesSettings
from engine.core.settings.extensions import ExtensionsSettings
from engine.core.settings.llm_wiki import LlmWikiSettings
from engine.core.settings.agent_tool_runs import DesktopAgentSettings
from engine.core.settings.science_engineering import (
    AeronauticsSettings,
    AgricultureSettings,
    AstronauticsSettings,
    AstronomySettings,
    BioinformaticsSettings,
    BiologySettings,
    ChemistrySettings,
    ElectricalSettings,
    ElectronicsSettings,
    FabricationSettings,
    GeographySettings,
    MathematicsSettings,
    MlResearchSettings,
    OctaveSettings,
    PhysicsSettings,
    RoboticsSettings,
    SecurityAgentSettings,
    SysadminSettings,
    VehiclesSettings,
)
from engine.core.settings.voice import AudioSettings
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.core.settings.agent import AgentSettings
    from engine.core.settings.data import BackupSettings, MemorySettings
    from engine.core.settings.integrations import ComfyUISettings, EmailSettings
    from engine.core.settings.models import OllamaSettings, RouterSettings
    from engine.core.settings.voice import SpeechSettings


# ---------------------------------------------------------------------------
# Sections of the configuration
# ---------------------------------------------------------------------------

@dataclass
class UpdatesSettings:
    """Settings > Updates (engine/app/updates.py, docs/UPDATES.md)."""
    # FEAT-2: tell the owner when GitHub has a new version. Off by default because it contacts GitHub: when on, the
    # engine runs the same check as the button at most once a day, in the background, and the interface shows a small
    # notice from the saved result (GET /api/config: no request of its own)
    notify: bool = False


@dataclass
class MediaSettings:
    """The media CarlEgid generates (engine/storage/ai_mark.py)."""
    # LC-1 (EU AI Act Art. 50(2)): generated images, videos, music and speech carry a machine-readable "AI-generated"
    # mark in their metadata. Off = the owner's own generations are not marked (his personal use, Settings >
    # Generated media); a network user's always are
    ai_mark: bool = True


@dataclass
class ServerSettings:
    engine_host: str = "127.0.0.1"
    engine_port: int = 8780
    interface_port: int = 8781
    # The artifacts' own origin (docs/ARTIFACTS.md §2): the engine also listens here and serves ONLY the artifact
    # pages (/a/...), so a page is another origin than the interface without an opaque sandbox (the browser's HTTP cache
    # then keeps its libraries). 0 = off: pages served at the engine's / interface's address in an opaque sandbox
    artifacts_port: int = 8782
    # Multi-user: with lan_access CarlEgid is reachable from the other devices of the local network
    lan_access: bool = False
    https: bool = True                  # with lan_access: HTTPS (browsers give the microphone only over HTTPS)
    tls_local_authority: bool = True    # the certificate signed by CarlEgid's own local authority, installed once per device (engine/core/platform/tls.py); false = self-signed
    remote_registration: bool = True    # new accounts can be created from the network
    # registration_invites (UNS-22): true = an account from the network needs a valid invite code of the owner
    # (engine/security/auth/invites.py); false = a code is optional. Sign-in is never affected. True by default since
    # G:001.0622 (launch report point 5: the LAN is opened to invited colleagues only)
    registration_invites: bool = True
    # account_required (the owner, 2026-11-06): the web interface opens on the sign-in / sign-up dialog on THIS
    # computer too. Only the web interface: the local programs of this computer (the terminal client, VS Code, MCP,
    # the API on 127.0.0.1) keep the owner's access without a sign-in (measured: trial cpu-opt-in-checks).
    # False = the owner at his computer uses the interface without one (as before)
    account_required: bool = False
    max_parallel_turns: int = 3         # answers processed together (the others wait in a queue)
    max_turns_per_user: int = 2         # simultaneous answers for each user connected from the network
    temporary_chat_hours: float = 24    # a temporary chat untouched this long is removed with its TEMPORARY_CHAT folder
    # Two users on two models that cannot be loaded together (engine/llm/catalogue/model_queue.py): auto = the second user's
    # turn waits ("queued") instead of the GPU swapping models at every step | off = as before (no queue)
    model_queue: str = "auto"
    model_queue_max_wait_s: float = 900   # a queued turn starts anyway after this long
    # Several chats open at once (engine/agents/chat/chat_links.py). model_queue_scope: users = one person's chats never
    # wait for each other (the old behaviour) | chats = every chat queues like another person's, and a model busy with
    # as many turns as Ollama serves at once (OLLAMA_NUM_PARALLEL) makes the next chat's turn wait ("waiting for the
    # model"). Default chats: the queue is per chat
    model_queue_scope: str = "chats"
    # light_lane (3a, engine/llm/residency/cpu_lane.py): auto = a short conversation question that would wait for the
    # GPU held by another chat's model is answered at once on the CPU (no tools, slower) | off = it queues (as before).
    # light_lane_model: the lane's model when the chat's own is too big for the CPU ("" = only the chat's own)
    light_lane: str = "off"
    light_lane_model: str = ""
    # light_lane_beside (3a / AR-17, engine/llm/residency/beside_lane.py): off = as before | slot (also true) = such a
    # question runs at once on the busy model itself, in a parallel slot of the server (parallel_slot.py: same model,
    # same options, the slot's KV reserved at the load; never a second model, never a load or an eviction; no spare slot
    # = it queues) | model = SWITCHED OFF by the owner 2026-10-29 (kept): a small second model beside the busy one.
    # light_lane_slot_ctx: the light turn's context budget in tokens (0 = the measured need of the turn's own model);
    # a slot smaller than it is not used. light_lane_beside_models: the models of "model", in order
    light_lane_beside: str = "off"
    light_lane_slot_ctx: int = 0
    light_lane_beside_models: list[str] = field(default_factory=list)
    chat_messaging: bool = True           # list the open chats and send a message from one chat to another (interface)
    chat_messaging_tools: bool = False    # the same for the agent: list_open_chats / send_to_chat tools (changes prompts)
    chat_messaging_wake: bool = False     # an idle chat that receives a message from another chat starts a turn on it
    chat_messaging_max_hops: int = 6      # messages chained chat -> chat -> ... that may still wake a chat (no ping-pong)
    side_questions: bool = True           # /btw: a quick question answered apart, outside the running turn's context
    # Extra host names of this computer accepted in the Host header (e.g. a local DNS name used on the LAN); loopback
    # names, this computer's addresses and host name (+ ".local") are always accepted (DNS-rebinding protection)
    allowed_hosts: list[str] = field(default_factory=list)
    # Peers of a private VPN of this computer (Tailscale 100.64.0.0/10) count as local network: they still sign in
    # and, without an admin account, get no computer access (engine/core/platform/network.py)
    vpn_access: bool = True
    # Reverse proxies allowed to name the real client in X-Forwarded-For (addresses or networks, e.g. "127.0.0.1").
    # [] = none: a request from this computer with proxy headers is refused instead of counting as the owner
    trusted_proxy: list[str] = field(default_factory=list)
    # local_owner_proof (SEC-16b, engine/security/auth/local_proof.py): a request from this computer is the owner only
    # with a proof only this computer's user can have (the key in <data_dir>/run/local_owner.key, or the local session
    # of a browser opened by the launcher), so a tunnel that adds no header (ssh -R, socat, a port forward) is not taken
    # for the owner. auto = on with lan_access or a trusted_proxy, off otherwise | on = always | off = never
    local_owner_proof: str = "auto"
    # single_address (the owner, 2026-11-06): the page's address carries the engine too (interface/serve_interface.py
    # forwards /api/), so a device accepts ONE certificate; the engine then trusts the forwarding from this computer
    # only (127.0.0.1 / ::1 as trusted proxies). False = the page calls the engine at its own port (as before)
    single_address: bool = False
    # The web interface's own server answers only at this computer's addresses / names / allowed_hosts (DNS rebinding)
    interface_host_check: bool = True
    # Outbound DNS-rebinding guard: webhooks and network users' push notifications connect to the very address that
    # was checked; the browser agent drops a page served from a blocked address (a name that changed its address
    # after the check)
    rebinding_guard: bool = True
    # Limits for the users connected from the network (accounts without the admin role; engine/api/network_limits.py)
    network_tts_max_chars: int = 20_000      # longest text of one speech synthesis request (413 beyond)
    network_audio_max_mb: float = 50         # largest audio of one transcription request (413 beyond)
    network_heavy_jobs_per_user: int = 1     # speech, transcription, 3D / MIDI / table / diagram conversions and
                                             # image edits running at once per network user (429 beyond); 0 = no limit
    # A VISIBLE notice that they are talking to an AI system, for the network users only (engine/security/auth/
    # ai_disclosure.py; EU AI Act Art. 50(1)): a first-use dialog, a line under their message box, the first answer of
    # each chat on a messaging channel. The owner sees nothing new. On by default: a legal duty where it applies
    network_ai_disclosure: bool = True

    @property
    def bind_host(self) -> str:
        """Listening address: IPv4 only (0.0.0.0) on the local network, never public IPv6."""
        return "0.0.0.0" if self.lan_access else self.engine_host

    @property
    def tls_enabled(self) -> bool:
        return self.lan_access and self.https


@dataclass
class PathSettings:
    data_dir: Path = PROJECT_ROOT / "data"
    models_dir: Path = Path.home() / "models"
    person_id: str = field(default_factory=lambda: legacy_ids.MAIN_ID)   # the person these settings serve (persons.py)
    person_dir: Path | None = None           # its folder; None = found from data_dir (persons.person_dir)

    @property
    def person(self):
        """Where each part of the person these settings serve is kept (persons.Layout)."""
        from engine.core import persons
        return persons.of(self)

    @property
    def database_file(self) -> Path:
        return self.data_dir / "chat_history.sqlite3"

    @property
    def files_dir(self) -> Path:
        """Files uploaded by the user and generated by the agent, one folder per chat."""
        return self.data_dir / "files"

    @property
    def memory_dir(self) -> Path:
        """Readable copy of the person's memories (MEMORY.md + one file per memory) and INSTRUCTIONS.md."""
        return self.person.memories_dir

    @property
    def conversations_file(self) -> Path:
        """The profile's conversations (the same file as database_file until its own folder exists)."""
        return self.person.conversations_file

    @property
    def workspace_dir(self) -> Path:
        """Work folder where the agent writes and runs its scripts."""
        return self.data_dir / "workspace"


@dataclass
class InterfaceSettings:
    auto_open_canvas_min_lines: int = 20
    follow_up_suggestions: bool = True       # follow-up questions suggested under the answers
    notify_interrupted_turns: bool = False   # at start-up: notification (also push) for each turn cut by a crash/stop
    # Camera mode: frames attached to the messages (see engine/storage/camera_frames.py)
    camera_keep_frames: bool = False         # False = after the answer only a small thumbnail stays in the history
    camera_frame_max_px: int = 1024          # longest side of the frames sent to the model
    camera_thumbnail_px: int = 320           # longest side of the thumbnail kept in the history
    camera_commentary_min_interval_s: int = 10   # live commentary: at most one frame every N seconds per user
    camera_commentary_inactivity_s: int = 180    # live commentary stops by itself after this much inactivity
    # Screen sharing (the same camera mode with the browser's screen capture as the source): screens hold small text,
    # so their frames keep a larger longest side than the camera's (about 1600-2048 px)
    screen_frame_max_px: int = 1920
    # Highlight boxes: for "which one / where" questions on a camera or screen frame the vision model is asked for boxes
    # (one more vision call per such message), drawn over the frozen frame in the panel. Default of the per-user
    # switch in Settings > Camera; the answer itself never changes
    camera_highlight_boxes: bool = False
    # Frame labels: one line per camera / screen frame in the model's history, the latest message's frame named as the
    # one of now (with its time and the ages of the earlier ones), the earlier ones as earlier (time, thumbnail). A prompt
    # change: off until its A/B (eval/plans/f061-frame-labels.yaml)
    camera_frame_labels: bool = False
    # First-run model guide: opens by itself for the owner only while Ollama has NO chat model installed (a working
    # installation never sees it); it proposes models and shows the `ollama pull` commands, never downloads anything
    first_run_wizard: bool = True
    # Memory clock in the chat bar: how long the chat's model stays loaded (Ollama's own expiry, /api/ps) and whether
    # the conversation is still in the model's cache (warm = fast reply); read-only, never loads a model
    memory_clock: bool = True
    # HTML previews (canvas results, generated .html / .svg files) without network access: a Content-Security-Policy
    # blocks every load and request, so a page written by the model cannot send the chat's data out. true = allowed
    # (CDN scripts, web fonts, remote images); the canvas also has a per-preview switch
    html_preview_network: bool = False
    # An artifact asked for in the chat whose words name a list (lista, elenco, checklist, cose da fare...) and no
    # other kind is made as a tracker (a long numbered list as a page to filter, docs/ARTIFACTS.md §5); false = such a
    # turn names no kind, as before. artifact_publish(kind="lista" / "tracker") works either way
    artifact_list_guess: bool = False
    # "Fix" on the error bar of an artifact's page (engine/assistant/artifacts/autofix.py): after the user's click,
    # CarlEgid asks the model for a targeted change, publishes it and checks the page again for the same error, at
    # most this many attempts (0 = no one-click fix; at most 5). Nothing runs without the click
    artifact_fix_attempts: int = 2
    # Live artifacts (docs/ARTIFACTS.md §7), display only: the artifact being written builds up in the panel as the
    # model writes it (engine/assistant/artifacts/draft_stream.py), and an open artifact learns of a new version at once
    # (GET /api/artifacts/{id}/live) and changes in place, keeping scroll, focus and what was typed in its fields
    artifact_live_preview: bool = True
    artifact_live_push: bool = True
    # A long, self-contained answer (a document, a page, a diagram, code to keep, a table) gets "Open as artifact"
    # under it: one click copies it into an artifact of this chat (engine/assistant/artifacts/answer_offer.py). Only
    # after the click, so on; false = no button
    artifact_answer_offer: bool = True
    # Proactive artifacts: a request that asks for something long and self-contained (a letter, a report, a diagram,
    # a web page...) without naming an artifact is made an artifact turn of that kind, and a request to write something
    # gets one line saying such a result goes in an artifact. Acts without the user's choice: off until its trial
    # (scripts/trials/trial_artifact_proactive.py)
    artifact_proactive: bool = False
    # With artifact_proactive on, the four kinds of 2026-12-14 proposed too: a topic to schematise -> a concept map,
    # a history with its stages -> a timeline, a calculation to repeat with other numbers -> a form, tasks to plan ->
    # a board (engine/assistant/artifacts/proactive.py MORE_KINDS). Off until its trial gpu-artifact-proactive-more
    # (scripts/trials/trial_artifact_proactive.py --more-kinds); off, the routing is the one before
    artifact_proactive_more_kinds: bool = False
    # Answer now, AppliCE later: a turn that makes a new AppliCE first shows a short answer (what is being made, a
    # gist checked to say nothing the request does not say), then builds the AppliCE in the same turn; its card comes
    # when it is ready (engine/assistant/artifacts/answer_first.py). Off until its trial gpu-artifact-answer-first
    # (scripts/trials/trial_artifact_answer_first.py); off, the turn is the one before
    artifact_answer_first: bool = False
    # A comment on an artifact addressed to CarlEgid (its box ticked, or "@CarlEgid" in the text) by someone who may
    # edit the artifact is answered in its thread, and a change it asks for is made as a new version linked from the
    # answer (engine/assistant/artifacts/comment_answer.py). Runs only on that explicit mention, so on; false = only the
    # owner's notification, as before
    artifact_comment_answers: bool = True
    # "Run" on a code artifact (docs/ARTIFACTS.md §7): Python (the local Pyodide, scripts/install/fetch_pyodide.py) or
    # JavaScript runs in the browser, in a sandboxed worker with no network, only after the user's click; stopped
    # after artifact_run_seconds (5-600) or, for Python, above artifact_run_memory_mb of memory (128-4000)
    artifact_run: bool = True
    artifact_run_seconds: int = 60
    artifact_run_memory_mb: int = 1024
    # CodiCEBook, the notebook kind (engine/assistant/artifacts/kinds/notebook.py): a plain .ipynb read, edited and
    # commented in the page, running nothing; false = not offered in the Vetrina and refused when created
    notebook: bool = True
    # CodiCEBook cells run on this machine (engine/tools/code/notebook_kernel.py): a Jupyter kernel per notebook in the
    # agent's environment, under python_session's sandbox plan (no network, no secret variables, its own folder
    # data/codicebook/<id>/ the only writable one), started only by the owner's click on a notebook he allowed. Off
    # until the owner's live check. Its limits: the kernel's memory (512+ MB), a cell's time (minutes, 0 = none; then
    # interrupted), the idle minutes before it closes, how many notebooks may hold a kernel at once (a further one is
    # refused, never queued), and the size above which one output leaves the .ipynb and becomes an asset (MB)
    notebook_kernel: bool = False
    notebook_kernel_memory_mb: int = 4096
    notebook_kernel_cell_minutes: int = 120
    notebook_kernel_idle_minutes: int = 30
    notebook_kernel_budget: int = 1
    notebook_output_mb: float = 1.0
    # the backups copy data/codicebook/ (the notebooks' working folders) up to this size per file; a larger file is
    # listed by its name and size in the backup's manifest, not copied (engine/maintenance/backup_manager.py)
    notebook_backup_max_mb: float = 100.0
    # the model in the CodiCEBook cell editor (Ctrl+Space: a suggestion of the completion model, labelled as invented
    # and shown apart from the kernel's names) and a cell's "Ask CarlEgid" menu of code actions; off: neither is shown
    notebook_assistant: bool = False
    # the run records of a CodiCEBook's machine kernel (engine/assistant/artifacts/runtime/provenance.py, with
    # notebook_kernel only): per run the code's hash, the files it read and wrote with their hashes, the outputs'
    # hashes, the time, the kernel, the sandbox, the status and the cells it depended on; the environment once per
    # kernel. Kept beside the working folder (data/codicebook/<id>.runs.jsonl), at most this many per notebook (the
    # oldest go first); 0 = none recorded
    notebook_run_records: int = 200
    # a CodiCEBook's own environment (engine/assistant/artifacts/runtime/kernel_env.py, with notebook_kernel only): the
    # notebook declares its packages, its owner approves them once (recorded), CarlEgid builds a venv for it once (the
    # network reaches the package registries only while it builds) and its kernel runs there; CarlEgid's own
    # environment is never installed into. Off: the kernel runs in the agent's environment, read-only, as before
    notebook_environments: bool = False
    # CodiCEBook phase 3 (engine/tools/code/notebook_languages.py, with notebook_kernel only): a Julia or R notebook
    # runs its cells through the same kernel host, sandbox and rules as Python, in IJulia / IRkernel started from the
    # programs and folders below (never from a user's kernelspec); a missing one is named, never a crash. Off: a Julia
    # or R notebook runs nothing, as before
    notebook_julia_r: bool = False
    notebook_julia: str = "~/.juliaup/bin/julia"
    notebook_julia_project: str = "~/.local/share/carlegid/julia-kernel"
    notebook_r: str = "/usr/bin/R"
    notebook_r_library: str = "~/.local/share/carlegid/r-library"
    # CodiCEBook's second kernel, in the browser (engine/assistant/artifacts/runtime/browser_kernel.py): a notebook's
    # Python cells run in the viewer's browser through the Run panel's Pyodide worker (an opaque sandbox, no network,
    # nothing runs on this machine), only on a click; their outputs and run records say "in the browser". Needs
    # artifact_run on and the local Pyodide copy (scripts/install/fetch_pyodide.py); off: only the machine kernel
    notebook_browser_kernel: bool = False
    # CodiCEBook phase 8, widgets (engine/tools/code/notebook_comms.py, with notebook_kernel only): a Python kernel's
    # ipywidgets reach the page over the Jupyter comms and are drawn by the page's own controls; ipywidgets comes from
    # notebook_widgets_path (CarlEgid's own folder, bound read-only, on the kernel's PYTHONPATH only with this on;
    # never installed into the shared environments). Off: a widget output says it needs a running kernel, as before
    notebook_widgets: bool = False
    notebook_widgets_path: str = "~/.local/share/carlegid/notebook-widgets"
    # Installable apps (RG-11). share_target: the interface's manifest offers CarlEgid in the phone's share sheet (a
    # link, text or files land in a card above a new chat's message box, never sent by themselves; the interface
    # server, interface/pwa_manifest.py). applice_install: "Install as an app" on an AppliCE (its own manifest and
    # service worker on the artifacts origin, offline: engine/assistant/artifacts/install_app.py). Off until the
    # owner's live check on the phone
    share_target: bool = False
    applice_install: bool = False
    earth_live: bool = True                  # the Earth wallpaper's live data: the ISS's orbit, today's clouds (earth_live.py)
    # F063: the Entity's living form in the top bar (interface/js/components/entity_avatar.js): an abstract form of
    # light drawn in 3D in the browser, following CarlEgid's state. Default of each browser's switch in Settings >
    # Interface; its code and three.js load only when it is shown. Off: nothing loads, the top bar as before
    entity_avatar: bool = False
    # A status line from the owner's own script (engine/coding/workspace/status_line.py, like Claude Code's
    # statusLine): run through the hooks' sandbox with a JSON on stdin at every turn end and every interval while a
    # chat is open; its first stdout line is shown in the status bar. "" = none (nothing runs)
    status_line_command: str = ""
    status_line_timeout_s: float = 3.0       # the script is stopped after this long (at most 10 s)
    status_line_interval_s: float = 30.0     # refresh while a chat is open (0 = only at the end of the turns)
    # RG-9: interface mods of each account (engine/assistant/interface_mods/): design-token themes (one at a time),
    # panels beside the chat, "/" commands and status segments in the top bar, listed in Settings > Mods; the chat bar
    # never changes. Off = no Mods section, no panel page, no status line, the routes refuse
    mods: bool = False


@dataclass
class Settings:
    server: ServerSettings
    paths: PathSettings
    ollama: OllamaSettings
    router: RouterSettings
    agent: AgentSettings
    comfyui: ComfyUISettings
    email: EmailSettings
    backup: BackupSettings
    memory: MemorySettings
    speech: SpeechSettings
    interface: InterfaceSettings
    integrations: dict[str, Any] = field(default_factory=dict)
    mcp_servers: dict[str, Any] = field(default_factory=dict)
    calendar: dict[str, Any] = field(default_factory=dict)
    llamacpp: LlamaCppSettings = field(default_factory=LlamaCppSettings)
    remote_models: RemoteModelsSettings = field(default_factory=RemoteModelsSettings)
    engines: EnginesSettings = field(default_factory=EnginesSettings)
    model_folders: ModelFoldersSettings = field(default_factory=ModelFoldersSettings)
    residency: ResidencySettings = field(default_factory=ResidencySettings)
    performance: PerformanceSettings = field(default_factory=PerformanceSettings)
    telemetry: TelemetrySettings = field(default_factory=TelemetrySettings)
    features: FeaturesSettings = field(default_factory=FeaturesSettings)
    steering: SteeringSettings = field(default_factory=SteeringSettings)
    batch_jobs: BatchJobSettings = field(default_factory=BatchJobSettings)
    virtual_context: VirtualContextSettings = field(default_factory=VirtualContextSettings)
    knowledge: KnowledgeSettings = field(default_factory=KnowledgeSettings)
    storage: StorageSettings = field(default_factory=StorageSettings)
    editor_completion: EditorCompletionSettings = field(default_factory=EditorCompletionSettings)
    web: WebSettings = field(default_factory=WebSettings)
    browser_agent: BrowserAgentSettings = field(default_factory=BrowserAgentSettings)
    location: LocationSettings = field(default_factory=LocationSettings)
    model3d: Model3DSettings = field(default_factory=Model3DSettings)
    scene3d: Scene3DSettings = field(default_factory=Scene3DSettings)
    assets3d: Assets3DSettings = field(default_factory=Assets3DSettings)
    lab: LabSettings = field(default_factory=LabSettings)
    games: GamesSettings = field(default_factory=GamesSettings)
    reasoning: ReasoningSettings = field(default_factory=ReasoningSettings)
    midi: MidiSettings = field(default_factory=MidiSettings)
    fritzing: FritzingSettings = field(default_factory=FritzingSettings)
    safety: SafetySettings = field(default_factory=SafetySettings)
    auth: AuthSettings = field(default_factory=AuthSettings)
    geo: GeoSettings = field(default_factory=GeoSettings)
    notation: NotationSettings = field(default_factory=NotationSettings)
    musicfiles: MusicFilesSettings = field(default_factory=MusicFilesSettings)
    sqlite: SqliteSettings = field(default_factory=SqliteSettings)
    photos: PhotoSettings = field(default_factory=PhotoSettings)
    cad: CadSettings = field(default_factory=CadSettings)
    tools: ToolsSettings = field(default_factory=ToolsSettings)
    subtitles: SubtitleSettings = field(default_factory=SubtitleSettings)
    video: VideoSettings = field(default_factory=VideoSettings)
    pim: PimSettings = field(default_factory=PimSettings)
    health: HealthSettings = field(default_factory=HealthSettings)
    signatures: SignaturesSettings = field(default_factory=SignaturesSettings)
    diagrams: DiagramsSettings = field(default_factory=DiagramsSettings)
    medimaging: MedImagingSettings = field(default_factory=MedImagingSettings)
    science: ScienceSettings = field(default_factory=ScienceSettings)
    fiscal: FiscalSettings = field(default_factory=FiscalSettings)
    finance: FinanceSettings = field(default_factory=FinanceSettings)
    graphics: GraphicsSettings = field(default_factory=GraphicsSettings)
    legislation: LegislationSettings = field(default_factory=LegislationSettings)
    science_db: ScienceDbSettings = field(default_factory=ScienceDbSettings)
    math: MathSettings = field(default_factory=MathSettings)
    mathematics: MathematicsSettings = field(default_factory=MathematicsSettings)
    octave: OctaveSettings = field(default_factory=OctaveSettings)
    astronomy: AstronomySettings = field(default_factory=AstronomySettings)
    astronautics: AstronauticsSettings = field(default_factory=AstronauticsSettings)
    geography: GeographySettings = field(default_factory=GeographySettings)
    agriculture: AgricultureSettings = field(default_factory=AgricultureSettings)
    aeronautics: AeronauticsSettings = field(default_factory=AeronauticsSettings)
    chemistry: ChemistrySettings = field(default_factory=ChemistrySettings)
    physics: PhysicsSettings = field(default_factory=PhysicsSettings)
    bioinformatics: BioinformaticsSettings = field(default_factory=BioinformaticsSettings)
    audio: AudioSettings = field(default_factory=AudioSettings)
    legaldocs: LegalDocsSettings = field(default_factory=LegalDocsSettings)
    loops: LoopSettings = field(default_factory=LoopSettings)
    remote_workspace: RemoteWorkspaceSettings = field(default_factory=RemoteWorkspaceSettings)
    coding_harnesses: CodingHarnessesSettings = field(default_factory=CodingHarnessesSettings)
    sandbox: SandboxSettings = field(default_factory=SandboxSettings)   # the session container (PC-3.1)
    agent_bridge: AgentBridgeSettings = field(default_factory=AgentBridgeSettings)
    writing: WritingSettings = field(default_factory=WritingSettings)
    cameras: CameraSettings = field(default_factory=CameraSettings)
    homeassistant: HomeAssistantSettings = field(default_factory=HomeAssistantSettings)
    garmin: GarminSettings = field(default_factory=GarminSettings)
    society: SocietySettings = field(default_factory=SocietySettings)
    argus: ArgusSettings = field(default_factory=ArgusSettings)
    history: HistorySettings = field(default_factory=HistorySettings)
    fitness: FitnessSettings = field(default_factory=FitnessSettings)
    cooking: CookingSettings = field(default_factory=CookingSettings)
    teacher: TeacherSettings = field(default_factory=TeacherSettings)
    personal_finance: PersonalFinanceSettings = field(default_factory=PersonalFinanceSettings)
    travel: TravelSettings = field(default_factory=TravelSettings)
    security_agent: SecurityAgentSettings = field(default_factory=SecurityAgentSettings)
    translation: TranslationSettings = field(default_factory=TranslationSettings)
    academic: AcademicSettings = field(default_factory=AcademicSettings)
    presence: PresenceSettings = field(default_factory=PresenceSettings)
    biology: BiologySettings = field(default_factory=BiologySettings)
    socialscience: SocialScienceSettings = field(default_factory=SocialScienceSettings)
    music: MusicSettings = field(default_factory=MusicSettings)
    fabrication: FabricationSettings = field(default_factory=FabricationSettings)
    robotics: RoboticsSettings = field(default_factory=RoboticsSettings)
    julia: JuliaSettings = field(default_factory=JuliaSettings)
    langpacks: LangpacksSettings = field(default_factory=LangpacksSettings)
    electrical: ElectricalSettings = field(default_factory=ElectricalSettings)
    electronics: ElectronicsSettings = field(default_factory=ElectronicsSettings)
    vehicles: VehiclesSettings = field(default_factory=VehiclesSettings)
    psychology: PsychologySettings = field(default_factory=PsychologySettings)
    python: PythonPackSettings = field(default_factory=PythonPackSettings)
    sysadmin: SysadminSettings = field(default_factory=SysadminSettings)
    mlresearch: MlResearchSettings = field(default_factory=MlResearchSettings)
    llm_wiki: LlmWikiSettings = field(default_factory=LlmWikiSettings)
    desktop_agent: DesktopAgentSettings = field(default_factory=DesktopAgentSettings)
    updates: UpdatesSettings = field(default_factory=UpdatesSettings)
    media: MediaSettings = field(default_factory=MediaSettings)
    extensions: ExtensionsSettings = field(default_factory=ExtensionsSettings)   # the container add-on, off

    def ensure_directories(self) -> None:
        """Creates the data folder. The chats' files and working folders are made on demand in the media folder of
        their person or of CarlEgid (engine/storage/media_home.py): data/files and data/workspace, the places of
        before, are no longer made (each caller creates the folder it writes into). A new data folder is made 0700,
        the owner's only (SR26-10); an existing one keeps its mode (Settings > Security offers the fix)."""
        if not self.paths.data_dir.exists():
            self.paths.data_dir.mkdir(parents=True, exist_ok=True)
            try:
                self.paths.data_dir.chmod(0o700)
            except OSError:                                # a file system without POSIX modes: as it is
                pass
