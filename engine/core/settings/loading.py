"""Building the typed Settings from the raw configuration; the shared instance (get_settings)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any


from engine.core.settings.agent import AgentSettings, LoopSettings
from engine.core.settings.config_files import (
    DEFAULT_CONFIG_PATH,
    load_raw_config,
    resolve_executable,
    resolve_path,
)
from engine.core.settings.data import (BackupSettings, BatchJobSettings, KnowledgeSettings, MemorySettings,
                                       StorageSettings)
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
from engine.core.settings.assets3d import Assets3DSettings
from engine.core.settings.lab import LabSettings, ReasoningSettings
from engine.core.settings.games import GamesSettings
from engine.core.settings.extensions import ExtensionsSettings
from engine.core.settings.llm_wiki import LlmWikiSettings
from engine.core.settings.agent_tool_runs import DesktopAgentSettings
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
    ComfyUISettings,
    EmailSettings,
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
    OllamaSettings,
    ResidencySettings,
    RouterSettings,
    SteeringSettings,
    VirtualContextSettings,
    WebSettings,
)
from engine.core.settings.remote_workspace import RemoteWorkspaceSettings
from engine.core.settings.coding_harnesses import CodingHarnessesSettings
from engine.core.settings.sandbox_section import SandboxSettings
from engine.core.settings.agent_bridge import AgentBridgeSettings
from engine.core.settings.safety import AuthSettings, SafetySettings, ToolsSettings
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
from engine.core.settings.voice import AudioSettings, SpeechSettings
from engine.core.settings.root import (InterfaceSettings, MediaSettings, PathSettings, ServerSettings, Settings,
                                       UpdatesSettings)


# Defaults of the integrations subsections that are read through integration_options() (settings.yaml documents
# them): a missing section or key keeps today's behaviour
INTEGRATION_DEFAULTS: dict[str, dict[str, Any]] = {
    # Signed outbound webhooks at the end of an automation (engine/integrations/webhooks.py): off until turned on
    "webhooks": {"enabled": False, "max_attempts": 3, "timeout_s": 10, "max_report_chars": 2000},
    # FEAT-7: the automations kept in a Git repository (engine/assistant/scheduler/automation_git.py): off
    "automation_git": {"enabled": False, "folder": "", "remote": ""},
    # FEAT-21: the owner's prices for the usage dashboard's estimated costs ({pattern: [USD/M input, USD/M output]})
    "usage_prices": {"models": {}},
    "quotas": {"enabled": False, "messages_per_day": 0, "tokens_per_day": 0},   # PC-4.4 (security/auth/quotas.py)
    # FEAT-20: sign-in with an OpenID Connect provider (engine/security/auth/oidc.py): off
    # FEAT-20: SCIM 2.0 provisioning by the identity provider (engine/security/auth/scim.py): off
    "scim": {"enabled": False, "token_env_var": "CARLEGID_SCIM_TOKEN"},
    # FEAT-20: sign-in with the company directory's password (engine/security/auth/ldap_auth.py): off
    "ldap": {"enabled": False, "url": "", "start_tls": False, "ca_file": "", "bind_dn": "",
             "password_env_var": "CARLEGID_LDAP_BIND_PASSWORD", "base_dn": "", "user_filter": "(uid={username})",
             "create_accounts": False, "timeout_s": 10, "group_base_dn": "", "group_filter": "(member={dn})",
             "group_map": {}, "group_map_all": False},
    "oidc": {"enabled": False, "label": "", "issuer": "", "client_id": "", "secret_env_var": "CARLEGID_OIDC_CLIENT_SECRET",
             "scopes": "openid email profile", "create_accounts": False, "allowed_domains": [],
             "groups_claim": "groups", "group_map": {}, "group_map_all": False},   # PC-4.2: groups (sso_groups.py)
    # Inbound automation trigger POST /v1/triggers/{id} (engine/api/routes/integrations/triggers.py), with a "trigger" API key
    "triggers": {"max_per_minute": 6, "max_payload_bytes": 16384},
    # `carlegid mcp-serve` (engine/integrations/mcp_server.py): tools offered to MCP clients; empty = a read-only set,
    # a tool that can change something only when also named in allow_modifying. ask_agent: the custom agents, then the domain
    # agents, through one ask_agent tool (off = not offered); agents = names offered (empty = every active one); agents_modifying =
    # agents that keep their tools that change something (the others run with their read-only tools only). Every
    # call's arguments and structured result are always checked strictly (MCP requires it; docs/TOOL_MODEL.md).
    # codicebook = also the owner's CodiCEBooks (notebook_list / read / runs; notebook_edit / run need allow_modifying).
    # revision_2026 = also serve the stateless protocol revision 2026-07-28 (server/discover, per-request _meta,
    # permission dialogs as input_required results); off = server/discover is unknown, clients use initialize.
    # http = also the Streamable HTTP transport (`carlegid mcp-serve --http`, off: stdio only) on http_host:http_port
    # (loopback only unless http_allow_network), an owner's API key per request, http_origins = browser origins
    # allowed besides none, http_sessions = open sessions at most
    "mcp_serve": {"tools": [], "allow_modifying": [], "ask_agent": False, "codicebook": False, "agents": [], "agents_modifying": [],
                  "prompts": True, "revision_2026": True, "http": False, "http_host": "127.0.0.1", "http_port": 8789,
                  "http_origins": [], "http_allow_network": False, "http_sessions": 8},
    # MCP connectors (engine/integrations/mcp_bridge.py): reconnect = a connected server that stops is started again
    # (1, 2, 4... s, at most reconnect_max_s, at most reconnect_attempts times in a row; off = its tools stay removed);
    # follow_list_changed = notifications/tools/list_changed re-reads the server's tool list; description_chars = a
    # longer remote description is shortened for the model, saying so (0 = never; the full text on request);
    # destructive_hint_confirms = a tool whose server declares destructiveHint true also asks the deletion guard's
    # explicit confirmation (off, the default = CarlEgid's own classification by name, description and arguments
    # decides; the hint is still recorded and shown); discover_probe = open each session with server/discover first
    # (a server speaking only the stateless revision 2026-07-28 is reachable; an old server that never answers it costs
    # the SDK's 10 s probe timeout before initialize; off = initialize only); http_check_s = a connected Streamable
    # HTTP server is asked every this many seconds whether it still answers, its tools are removed when it does not
    # (0 = never asked) (engine/integrations/mcp_client_era.py); timeout_s = a call silent this long (no answer, no
    # progress notification) fails, each progress starts the wait again (at most an hour in all); parallel_reads = a
    # tool its server marks readOnlyHint and not destructive runs beside the other reads of one answer (scheduling
    # only, never a permission); both also per server in its mcp_servers.json entry; sampling / elicitation = what a
    # server may ask back during a call of its tools (engine/integrations/mcp_client_features.py): ask (the user
    # approves every request in the permission dialog) | auto (sampling only: answered by the chat model without asking)
    # | off (not declared); also per server (`sampling:` / `elicitation:`), with `roots: [folders]` it may work in
    # builtin_duplicates = an MCP tool doing a built-in's job: both offered | builtin only | mcp only (also per server);
    # duplicate_ranking = latency: of the connectors offering the same job only the best measured one is offered
    # (mcp_stats; one that fails often comes last) | off (engine/integrations/mcp_duplicates.py)
    # pin_programs = a local connector's program (path + SHA-256) is pinned like its tools, a changed one asks once
    # (mcp_provenance.py); sandbox_new_connectors = a local connector added by hand starts in the sandbox when
    # bubblewrap works, the ones added before stay as they are (mcp_isolation.py; each has its own switch)
    "mcp_bridge": {"reconnect": True, "reconnect_attempts": 6, "reconnect_max_s": 60, "follow_list_changed": True,
                   "description_chars": 600, "destructive_hint_confirms": False, "discover_probe": True,
                   "http_check_s": 30, "timeout_s": 300, "parallel_reads": True, "sampling": "ask", "elicitation": "ask",
                   "pin_tools": True, "pin_programs": True, "builtin_duplicates": "both", "duplicate_ranking": "latency",
                   "sandbox_new_connectors": True},
    # MCP-W, the MCP servers of the Internet (engine/integrations/mcp_web.py; the MCP-W chip of the interface):
    # enabled = CarlEgid may use them (the free Parallel Search for web_search, the official registry to find
    # servers, installing one the owner asked for into install_dir, default <data_dir>/MCP_W); search = auto
    # (Parallel first, the ddgs engines when it fails or is cooling down) | parallel | ddgs; timeout_s per request
    "mcp_web": {"enabled": True, "search": "auto", "parallel_url": "https://search.parallel.ai/mcp",
                "registry_url": "https://registry.modelcontextprotocol.io", "install_dir": "", "timeout_s": 20},
    # Package catalog from git repositories (engine/integrations/package_catalog.py): owner-listed https URLs
    "package_catalog": {"sources": [], "timeout_s": 120, "max_repo_mb": 50},
    # Browser extension (engine/api/routes/integrations/browser.py). browsing_memory: the pages sent with their text can be kept in
    # a "Browsing" document collection of each user who turns it on (engine/integrations/browsing_memory.py); off =
    # the switch is not offered and nothing is ever stored
    "browser_extension": {"browsing_memory": False, "annotations": False},
    # Forge watcher (engine/integrations/forge/watcher.py): local review of the new PRs of the repositories the owner
    # watches, as drafts posted only on the owner's click; off = nothing is polled or reviewed
    "forge_watch": {"enabled": False, "interval_s": 900, "min_severity": "high", "review_drafts": False,
                    "auto_merge": False},
    # Native connectors (engine/integrations/connectors, TODO CN-0 ... CN-7): services.<name> = one connector, off
    # until `enabled: true` (no tool, no connection before), read-only unless `writes: true`
    "connectors": {"services": {}},
    # The Model Hub's Hugging Face token (UNS-D1, engine/domains/science/mlresearch/model_hub/hub_token.py): built and
    # off; on = the owner may store a token, sent to huggingface.co only to download a file of a gated repository
    "huggingface": {"token_enabled": False},
}


def integration_options(settings: "Settings", name: str) -> dict[str, Any]:
    """An integrations subsection with its defaults filled in."""
    return {**INTEGRATION_DEFAULTS.get(name, {}), **(settings.integrations.get(name) or {})}


# ---------------------------------------------------------------------------
# Construction from the YAML sections
# ---------------------------------------------------------------------------

def _section(raw: dict, name: str) -> dict:
    value = raw.get(name) or {}
    return dict(value)


def unknown_keys(raw: dict) -> tuple[list[str], list[str]]:
    """
    (unknown sections, unknown keys "section.key") of a raw configuration: a typo ("agnet:", "max_stepz") or an
    option that no longer exists. Sections kept as free mappings (integrations, mcp_servers, calendar) accept any key
    here: integration_sections.config_problems() checks them as warnings. The local overlay's unknown keys never
    reach this check: config_files.without_unknown drops them with a warning.
    """
    import dataclasses

    sections = {item.name: item for item in dataclasses.fields(Settings)}
    unknown_sections = sorted(str(name) for name in raw if name not in sections)
    unknown: list[str] = []
    for name, item in sections.items():
        section_class = globals().get(str(item.type))
        values = raw.get(name)
        if not (isinstance(values, dict) and isinstance(section_class, type) and dataclasses.is_dataclass(section_class)):
            continue
        known = {member.name for member in dataclasses.fields(section_class)}
        unknown += [f"{name}.{key}" for key in values if key not in known]
    return unknown_sections, unknown


def _build_settings(raw: dict) -> Settings:
    """The typed settings; ValueError naming the unknown keys (instead of a bare "unexpected keyword argument")."""
    unknown_sections, unknown = unknown_keys(raw)
    if unknown_sections:
        import logging
        logging.getLogger("engine.core.settings").warning("Unknown sections in the configuration (ignored): %s",
                                            ", ".join(unknown_sections))
    if unknown:
        raise ValueError(f"Unknown settings in the configuration (a typo, or an option that no longer exists): "
                         f"{', '.join(unknown)}")
    settings = _construct_settings(raw)
    from engine.core.settings.integration_sections import config_problems
    problems = config_problems(settings)                # the free sections: warnings only (the doctor lists them)
    if problems:
        import logging
        logging.getLogger("engine.core.settings").warning("Settings to check (ignored or read as the default): %s",
                                                          "; ".join(problems))
    return settings


def _construct_settings(raw: dict) -> Settings:
    paths_raw = _section(raw, "paths")
    agent_raw = _section(raw, "agent")
    comfy_raw = _section(raw, "comfyui")
    speech_raw = _section(raw, "speech")

    paths = PathSettings(
        data_dir=resolve_path(paths_raw.get("data_dir", "data")),
        models_dir=resolve_path(paths_raw.get("models_dir", "~/models")),
    )

    agent = AgentSettings(**{k: v for k, v in agent_raw.items() if k not in {"python_executable", "pip_executable"}})
    agent.python_executable = resolve_executable(agent_raw.get("python_executable", "python3"))
    agent.pip_executable = resolve_executable(agent_raw.get("pip_executable", "pip3"))

    comfy = ComfyUISettings(**{k: v for k, v in comfy_raw.items() if k not in {"root_dir", "python_executable"}})
    comfy.root_dir = resolve_path(comfy_raw.get("root_dir", "~/ComfyUI"))
    comfy.python_executable = resolve_executable(comfy_raw.get("python_executable", "python3"))

    speech = SpeechSettings(**{k: v for k, v in speech_raw.items() if k not in {"tts_voices", "wake_word_model"}})
    speech.wake_word_model = resolve_path(speech_raw.get("wake_word_model", "~/vosk-model-small-it-0.22"))
    speech.tts_voices = {name: resolve_path(p) for name, p in (speech_raw.get("tts_voices") or {}).items()}

    return Settings(
        server=ServerSettings(**_section(raw, "server")),
        paths=paths,
        ollama=OllamaSettings(**_section(raw, "ollama")),
        router=RouterSettings(**_section(raw, "router")),
        agent=agent,
        comfyui=comfy,
        email=EmailSettings(**_section(raw, "email")),
        backup=BackupSettings(**_section(raw, "backup")),
        storage=StorageSettings(**_section(raw, "storage")),
        memory=MemorySettings(**_section(raw, "memory")),
        speech=speech,
        interface=InterfaceSettings(**_section(raw, "interface")),
        integrations=_section(raw, "integrations"),
        mcp_servers=_section(raw, "mcp_servers"),
        calendar=_section(raw, "calendar"),
        llamacpp=LlamaCppSettings(**_section(raw, "llamacpp")),
        remote_models=RemoteModelsSettings(**_section(raw, "remote_models")),
        engines=EnginesSettings(**_section(raw, "engines")),
        model_folders=ModelFoldersSettings(**_section(raw, "model_folders")),
        residency=ResidencySettings(**_section(raw, "residency")),
        performance=PerformanceSettings(**_section(raw, "performance")),
        telemetry=TelemetrySettings(**_section(raw, "telemetry")),
        features=FeaturesSettings(**_section(raw, "features")),
        steering=SteeringSettings(**_section(raw, "steering")),
        batch_jobs=BatchJobSettings(**_section(raw, "batch_jobs")),
        virtual_context=VirtualContextSettings(**_section(raw, "virtual_context")),
        knowledge=KnowledgeSettings(**_section(raw, "knowledge")),
        editor_completion=EditorCompletionSettings(**_section(raw, "editor_completion")),
        web=WebSettings(**_section(raw, "web")),
        browser_agent=BrowserAgentSettings(**_section(raw, "browser_agent")),
        location=LocationSettings(**_section(raw, "location")),
        model3d=Model3DSettings(**_section(raw, "model3d")),
        scene3d=Scene3DSettings(**_section(raw, "scene3d")),
        assets3d=Assets3DSettings(**_section(raw, "assets3d")),
        lab=LabSettings(**_section(raw, "lab")),
        games=GamesSettings(**_section(raw, "games")),
        reasoning=ReasoningSettings(**_section(raw, "reasoning")),
        midi=MidiSettings(**_section(raw, "midi")),
        fritzing=FritzingSettings(**_section(raw, "fritzing")),
        safety=SafetySettings(**_section(raw, "safety")),
        auth=AuthSettings(**_section(raw, "auth")),
        geo=GeoSettings(**_section(raw, "geo")),
        notation=NotationSettings(**_section(raw, "notation")),
        musicfiles=MusicFilesSettings(**_section(raw, "musicfiles")),
        sqlite=SqliteSettings(**_section(raw, "sqlite")),
        photos=PhotoSettings(**_section(raw, "photos")),
        cad=CadSettings(**_section(raw, "cad")),
        tools=ToolsSettings(**_section(raw, "tools")),
        subtitles=SubtitleSettings(**_section(raw, "subtitles")),
        video=VideoSettings(**_section(raw, "video")),
        pim=PimSettings(**_section(raw, "pim")),
        health=HealthSettings(**_section(raw, "health")),
        signatures=SignaturesSettings(**_section(raw, "signatures")),
        diagrams=DiagramsSettings(**_section(raw, "diagrams")),
        medimaging=MedImagingSettings(**_section(raw, "medimaging")),
        science=ScienceSettings(**_section(raw, "science")),
        fiscal=FiscalSettings(**_section(raw, "fiscal")),
        finance=FinanceSettings(**_section(raw, "finance")),
        graphics=GraphicsSettings(**_section(raw, "graphics")),
        legislation=LegislationSettings(**_section(raw, "legislation")),
        science_db=ScienceDbSettings(**_section(raw, "science_db")),
        math=MathSettings(**_section(raw, "math")),
        mathematics=MathematicsSettings(**_section(raw, "mathematics")),
        octave=OctaveSettings(**_section(raw, "octave")),
        astronomy=AstronomySettings(**_section(raw, "astronomy")),
        astronautics=AstronauticsSettings(**_section(raw, "astronautics")),
        geography=GeographySettings(**_section(raw, "geography")),
        agriculture=AgricultureSettings(**_section(raw, "agriculture")),
        aeronautics=AeronauticsSettings(**_section(raw, "aeronautics")),
        chemistry=ChemistrySettings(**_section(raw, "chemistry")),
        physics=PhysicsSettings(**_section(raw, "physics")),
        bioinformatics=BioinformaticsSettings(**_section(raw, "bioinformatics")),
        audio=AudioSettings(**_section(raw, "audio")),
        legaldocs=LegalDocsSettings(**_section(raw, "legaldocs")),
        loops=LoopSettings(**_section(raw, "loops")),
        remote_workspace=RemoteWorkspaceSettings(**_section(raw, "remote_workspace")),
        coding_harnesses=CodingHarnessesSettings(**_section(raw, "coding_harnesses")),
        sandbox=SandboxSettings(**_section(raw, "sandbox")),
        agent_bridge=AgentBridgeSettings(**_section(raw, "agent_bridge")),
        writing=WritingSettings(**_section(raw, "writing")),
        cameras=CameraSettings(**_section(raw, "cameras")),
        homeassistant=HomeAssistantSettings(**_section(raw, "homeassistant")),
        garmin=GarminSettings(**_section(raw, "garmin")),
        society=SocietySettings(**_section(raw, "society")),
        argus=ArgusSettings(**_section(raw, "argus")),
        history=HistorySettings(**_section(raw, "history")),
        fitness=FitnessSettings(**_section(raw, "fitness")),
        cooking=CookingSettings(**_section(raw, "cooking")),
        teacher=TeacherSettings(**_section(raw, "teacher")),
        personal_finance=PersonalFinanceSettings(**_section(raw, "personal_finance")),
        travel=TravelSettings(**_section(raw, "travel")),
        security_agent=SecurityAgentSettings(**_section(raw, "security_agent")),
        translation=TranslationSettings(**_section(raw, "translation")),
        academic=AcademicSettings(**_section(raw, "academic")),
        presence=PresenceSettings(**_section(raw, "presence")),
        biology=BiologySettings(**_section(raw, "biology")),
        socialscience=SocialScienceSettings(**_section(raw, "socialscience")),
        music=MusicSettings(**_section(raw, "music")),
        fabrication=FabricationSettings(**_section(raw, "fabrication")),
        robotics=RoboticsSettings(**_section(raw, "robotics")),
        julia=JuliaSettings(**_section(raw, "julia")),
        langpacks=LangpacksSettings(**_section(raw, "langpacks")),
        electrical=ElectricalSettings(**_section(raw, "electrical")),
        electronics=ElectronicsSettings(**_section(raw, "electronics")),
        vehicles=VehiclesSettings(**_section(raw, "vehicles")),
        psychology=PsychologySettings(**_section(raw, "psychology")),
        python=PythonPackSettings(**_section(raw, "python")),
        sysadmin=SysadminSettings(**_section(raw, "sysadmin")),
        mlresearch=MlResearchSettings(**_section(raw, "mlresearch")),
        llm_wiki=LlmWikiSettings(**_section(raw, "llm_wiki")),
        desktop_agent=DesktopAgentSettings(**_section(raw, "desktop_agent")),
        updates=UpdatesSettings(**_section(raw, "updates")),
        media=MediaSettings(**_section(raw, "media")),
        extensions=ExtensionsSettings(**_section(raw, "extensions")),
    )


@lru_cache(maxsize=1)
def get_settings(config_path: str | None = None) -> Settings:
    """Returns the configuration (read only once)."""
    path = Path(config_path or os.environ.get("CARLEGID_CONFIG", DEFAULT_CONFIG_PATH))
    settings = _build_settings(load_raw_config(path))
    settings.ensure_directories()
    return settings
