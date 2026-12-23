"""
Response contracts of the engine's own settings pages (engine/api/routes/system/system.py): the interface's
configuration, Ollama tuning, language servers, usage statistics, tools, the MCP catalog and the connectors' sign-in.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract
from engine.api.contracts.system import McpServerEntry


class ConfigAccess(Contract):
    owner: bool
    local: bool
    login_required: bool
    registration: bool
    ai_disclosure: bool          # the network user is told he talks to an AI (GR11)
    invite_required: bool        # a network sign-up needs the owner's invite code (UNS-22)
    local_proof_missing: bool | None = None   # SEC-16b: this computer without its proof (only sent then)


class InterfaceConfig(Contract):
    """GET /api/config: what the web interface needs at start (version, access, the person, voices, features)."""

    version: str
    access: ConfigAccess
    network: dict[str, Any] | None           # how other devices reach CarlEgid (owner only, else null)
    assistant_name: str
    person: dict[str, Any] | None            # the user's reference person, null before he has one
    default_model: str
    router: dict[str, Any] | None
    auto_open_canvas_min_lines: int
    voices: list[Any]
    default_voice: str
    wake_word: bool
    first_run_wizard: bool
    memory_clock: bool
    html_preview_network: bool
    features: list[str]
    presence_diary: bool
    auto_mode: bool = False                  # the chat permission mode "auto" is offered (agent.auto_mode)
    update_notice: dict[str, Any] | None = None   # FEAT-2: {version, head, behind} of a new version (updates.notify)
    engine_selector: bool = False            # engines.selector: the model menu offers each model's engine
    continue_on_phone: bool = False          # RG-10: the chat menu offers "Continue on the phone" (the owner only)
    artifact_live_preview: bool = True       # interface.artifact_live_preview: an artifact builds up as it is written
    artifact_live_push: bool = True          # interface.artifact_live_push: new versions reach the open viewers
    artifact_answer_offer: bool = True       # interface.artifact_answer_offer: "Open as artifact" under a long answer
    # interface.artifact_run*: {on, seconds, memory_mb, python (the local Pyodide is there)}
    artifact_run: dict[str, Any] | None = None
    applice_install: bool = False            # interface.applice_install with the artifacts origin on: "Install as an app"
    mods: bool = False                       # interface.mods (RG-9), the owner only: Settings > Mods, the mods
    entity_avatar: bool = False              # interface.entity_avatar (F063): default of the top bar's living form
    desktop_agent: bool = False              # desktop_agent.enabled (DESK-02), the local owner only: the chat's Desktop chip
    desktop_voice: dict[str, Any] | None = None   # DESK-10 (desktop_agent.voice): {continuous, reply}; None = off
    desktop_clients: bool = False            # desktop_agent.client_interface (DESK-14), the local owner only: Settings > Desktop clients
    desktop_overlay: bool = False                  # DESK-05 (desktop_agent.overlay): the floating bar and the ink
    settings_view: str = "expert"            # UX-1 P3: "simple" while the install is new (engine/api/settings_view.py)
    switched_off: list[str] = []             # UX-1 P2: the More entries whose own setting is off now
    container: bool | None = None            # extensions.container.url set (the owner only; else not sent)


class OllamaTuning(Contract):
    """GET /api/system/ollama-tuning (engine/llm/residency/ollama_tuning.py): the context cache and how to tune it."""

    status: str                  # tuned | not_tuned | unknown
    install: str                 # how Ollama is installed (remote: another computer)
    command: str                 # the tuning command (dry_run, environment, missing... pass through undeclared)
    message: str


class LanguageServers(Contract):
    """GET /api/system/language-servers: the language servers of the open projects (engine/coding/lsp)."""

    enabled: bool
    projects: list[str]
    languages: list[dict[str, Any]]
    running: list[dict[str, Any]]


class UsageStatistics(Contract):
    """GET /api/stats (engine/maintenance/usage_stats.py summary)."""

    days: int
    totals: dict[str, Any]
    per_day: list[dict[str, Any]]
    per_model: list[dict[str, Any]]    # model, turns, prompt / output tokens, tokens per second, cost (null: no price)
    per_user: list[dict[str, Any]] = []   # FEAT-21, scope=all (owner): one row per account with its tokens and cost
    per_group: list[dict[str, Any]] = []  # scope=all: one row per group of accounts (a shared member counts in each)
    groups: list[dict[str, Any]] = []     # scope=all: every group (id, name), for the group filter
    group: str | None = None              # the group the figures are restricted to (scope=all&group=...)
    per_agent: list[dict[str, Any]] = []  # the sub-agents' telemetry: runs, share completed, seconds, steps, tokens
    tools: list[dict[str, Any]]
    benchmark: list[dict[str, Any]]


class UsagePrices(Contract):
    """GET / PUT /api/stats/prices: the owner's prices, {model pattern: [USD per million input, per million output]}."""

    models: dict[str, list[float]]


class McpCatalogEntry(Contract):
    """A connector of the catalog (engine/integrations/mcp_catalog.py catalog)."""

    id: str
    name: str
    description: str
    fields: list[Any]
    oauth: bool
    replaced_by: str
    command: str
    available: bool              # the program that starts it is installed
    sandbox: bool = False        # a new connector of this entry starts in the sandbox here (SR26-28)


class McpDiagnosis(Contract):
    """POST /api/mcp/servers/{name}/diagnose (engine/integrations/mcp_bridge.py diagnose_server): each step."""

    name: str
    ok: bool
    transport: Any
    steps: list[Any]
    server: Any
    tools: Any
    stderr: Any
    error: str | None
    total_ms: int
    env_file: bool


class OAuthStarted(Contract):
    authorization_url: str


class OAuthCompleted(Contract):
    server: str
    servers: list[McpServerEntry]


class ToolEntry(Contract):
    """A CarlEgid tool (engine/tools/framework/registry.py describe) and its permission policy."""

    name: str
    group: str
    description: str
    policy: str                  # ask | auto
