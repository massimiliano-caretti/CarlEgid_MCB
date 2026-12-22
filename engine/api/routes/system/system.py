"""
System routes: engine status, configuration for the interface, tools.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from engine.agents.prompts.identity import FRAMEWORK_NAME
from engine.api.dependencies import get_access, get_services, require_owner, recent_sign_in
from engine.security.auth import ai_disclosure
from engine.security.auth.access_policy import Access, proof_missing
from engine.core.features import active as _active_features
from engine.core.i18n import msg
from engine.core.platform.network import lan_ipv4_addresses
from engine.integrations.mcp_catalog import build_config, catalog, masked
from engine.integrations.mcp_oauth import uses_oauth
from engine.llm.residency import ollama_tuning as ollama_tuning_check
from engine.api.contracts.engine_admin import (
    InterfaceConfig, LanguageServers, McpCatalogEntry, McpDiagnosis, OAuthCompleted, OAuthStarted, OllamaTuning, ToolEntry,
    UsagePrices, UsageStatistics,
)
from engine.api.contracts.system import Health, McpServerEntry, ReadyReport, Resources
from engine.api.contracts import typed
from engine.core.service_views import ChatActivity, ConversationStorage, EngineReadiness, McpAccess, McpTools, \
    MediaBackends, ModelAccess, ModelMedia, SettingsView

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health", **typed(Health))
async def health(services: EngineReadiness = Depends(get_services)):
    """
    Liveness only (AR-35): never waits for an outbound probe. "ollama" / "comfyui" are the last cached probe results
    (null before the first one), refreshed in the background; per-component readiness is GET /api/ready.
    """
    readiness = services.readiness
    readiness.refresh_soon(services)
    return {"engine": "ok", "ollama": readiness.cached("ollama"), "comfyui": readiness.cached("comfyui")}


@router.get("/ready", dependencies=[Depends(require_owner)], **typed(ReadyReport))
async def ready(services: EngineReadiness = Depends(get_services)):
    """Readiness per component (engine/app/readiness.py): HTTP 503 while starting or when a required one failed."""
    from fastapi.responses import JSONResponse

    from engine.app.readiness import FAILED, STARTING

    report = await services.readiness.report(services)
    return JSONResponse(report, status_code=503 if report["status"] in (FAILED, STARTING) else 200)


def network_info(services: SettingsView) -> dict:
    """How to reach CarlEgid from the other devices (shown only to the owner)."""
    server = services.settings.server
    scheme = "https" if server.tls_enabled else "http"
    return {
        "lan_access": server.lan_access,
        "https": server.tls_enabled,
        "addresses": [f"{scheme}://{ip}:{server.interface_port}" for ip in lan_ipv4_addresses()] if server.lan_access else [],
        "engine_addresses": [f"{scheme}://{ip}:{server.engine_port}" for ip in lan_ipv4_addresses()] if server.lan_access else [],
        "remote_registration": server.remote_registration,
        "registration_invites": bool(getattr(server, "registration_invites", False)),     # UNS-22
    }


@router.get("/features")
async def features(services: SettingsView = Depends(get_services)):
    """The profile and the features that run (engine/app/features.py): the interface hides what is not there."""
    from engine.app.features import describe

    return describe(services.settings)


def _person_of(settings, access: Access) -> dict:
    """The name the interface shows: CarlEgid, person null; with storage.legacy_persons on, the account's legacy
    profile when one exists (persons.main_of is None otherwise)."""
    from engine.core import persons

    main = persons.main_of(settings.paths.data_dir, access.user_id)
    if main is None:
        return {"assistant_name": FRAMEWORK_NAME, "person": None}
    return {"assistant_name": main.name, "person": {"id": main.id, "name": main.name, "full_name": main.full_name,
                                                     "first_name": main.first_name, "last_name": main.last_name,
                                                     "gender": main.gender,
                                                     # the default portrait (assets/person-192.png) is the default
                                                     # legacy profile's (engine/core/legacy_ids.py), others a shield
                                                     "default_portrait": main.id == persons.DEFAULT_MAIN}}


def _reading_voice(services: MediaBackends, access: Access) -> str:
    """The voice the interface reads with: speech.tts_default_voice; with storage.legacy_persons on, the user's own
    legacy profile's (person.json "voice") when it can speak here. A saved voice needs its declaration of consent and
    the voice environment."""
    from engine.core import persons

    default = services.settings.speech.tts_default_voice
    main = persons.main_of(services.settings.paths.data_dir, access.user_id)
    voice = (getattr(main, "voice", "") or "") if main is not None else ""
    if not voice:
        return default
    from engine.assistant.style.personas import SAVED_VOICE_PREFIX
    if voice.startswith(SAVED_VOICE_PREFIX):
        from engine.assistant.speech.cloned_voice import any_installed, consented_voices

        usable = any_installed() and voice[len(SAVED_VOICE_PREFIX):] in consented_voices(
            services.settings.paths.data_dir, access.user_id)
        return voice if usable else default
    return voice if voice in services.tts.available_voices() else default


@router.get("/config", **typed(InterfaceConfig))
async def interface_config(request: Request, services: ModelMedia = Depends(get_services),
                           access: Access = Depends(get_access)):
    settings = services.settings
    from engine.core import version as carlegid_version

    import asyncio
    running = _active_features(settings)
    # the first call runs `import kokoro` in the voice environment (204 ms, 12-50 s on a busy machine): only when the
    # voice feature runs (T57: a profile without it has no speech routes, so no voice to offer)
    voice_on = "voice" in running
    voices = await asyncio.to_thread(services.tts.available_voices) if voice_on else []
    from engine.api import settings_view                 # UX-1: read here, nothing more at start-up
    return {
        "version": carlegid_version.current(),           # compared by the interface with the one it was built with
        "access": {
            "owner": access.owner,
            "local": access.local,
            "login_required": not access.local or bool(getattr(settings.server, "account_required", False)),
            "registration": access.local or settings.server.remote_registration,
            # UNS-22: the sign-up form asks for the owner's invite code (a code is still accepted when not required)
            "invite_required": not access.local and bool(getattr(settings.server, "registration_invites", False)),
            "ai_disclosure": ai_disclosure.shown_to(settings, access.owner),   # network users only (GR11)
            "oidc": _oidc_state(settings),                                    # FEAT-20: the sign-in button
            # SEC-16b: from this computer without its proof, the sign-in dialog says how to open CarlEgid as its owner
            **({"local_proof_missing": True} if proof_missing(request) else {}),
        },
        "network": network_info(services) if access.owner else None,
        # CarlEgid before sign-in and for a user with no person yet; his reference person's name once he has one
        **_person_of(settings, access),
        "default_model": "auto" if services.router else settings.ollama.default_model,
        "router": {"fast_model": settings.router.fast_model, "agent_model": settings.router.agent_model} if services.router else None,
        "auto_open_canvas_min_lines": settings.interface.auto_open_canvas_min_lines,
        "voices": voices,
        "default_voice": _reading_voice(services, access) if voice_on else settings.speech.tts_default_voice,
        "wake_word": services.wake_word.available if services.wake_word else False,
        "first_run_wizard": bool(getattr(settings.interface, "first_run_wizard", True)) and access.owner,
        "memory_clock": bool(getattr(settings.interface, "memory_clock", True)),
        "entity_avatar": getattr(settings.interface, "entity_avatar", False) is True,   # F063: the top bar's living form
        "html_preview_network": bool(getattr(settings.interface, "html_preview_network", False)),
        # live artifacts (docs/ARTIFACTS.md §7): the preview while one is written, new versions pushed to open viewers
        "artifact_live_preview": getattr(settings.interface, "artifact_live_preview", True) is not False,
        "artifact_live_push": getattr(settings.interface, "artifact_live_push", True) is not False,
        # "Open as artifact" under a long answer
        "artifact_answer_offer": getattr(settings.interface, "artifact_answer_offer", True) is not False,
        "artifact_run": _artifact_run(settings),      # "Run" on a code artifact: on, its limits, Python fetched
        "features": sorted(running),                             # what runs (I217): the interface hides the rest
        "presence_diary": bool(settings.presence.diary),         # /diary says it is off without spending a turn
        # the chat permission mode "auto" (Claude Code's Auto) is offered: agent.auto_mode, off by default
        "auto_mode": access.owner and getattr(settings.agent, "auto_mode", False) is True,
        # FEAT-2: "a new version is available" (updates.notify on, the owner only), read from the engine's daily check
        # (engine/app/updates.py), never a request to GitHub of its own; null when off or nothing new
        "update_notice": _update_notice(settings) if access.owner else None,
        # the engine of each chat model (engines.selector, engine/llm/engines/): the model menu offers the choice
        "engine_selector": bool(getattr(getattr(settings, "engines", None), "selector", False)),
        # RG-11 "Install as an app" on an AppliCE: its switch, and the artifacts origin it needs (install_app.py)
        "applice_install": getattr(settings.interface, "applice_install", False) is True
        and bool(getattr(settings.server, "artifacts_port", 0)),
        # RG-10: the chat menu offers "Continue on the phone" (integrations.telegram.continue_on_phone, the owner only)
        "continue_on_phone": access.owner and bool((settings.integrations.get("telegram") or {}).get("continue_on_phone")),
        # DESK-02: the chat's Desktop chip in the top bar (desktop_agent.enabled), the local owner only
        "desktop_agent": access.owner and access.local and getattr(getattr(settings, "desktop_agent", None), "enabled", False) is True,
        # DESK-10: the Desktop voice next to the chip (desktop_agent.voice), its continuous mode and spoken reply
        "desktop_voice": _desktop_voice(settings) if access.owner and access.local else None,
        # DESK-14: Settings > Desktop clients (desktop_agent.client_interface inside enabled), the local owner only
        "desktop_clients": access.owner and access.local and getattr(getattr(settings, "desktop_agent", None), "enabled", False) is True
        and getattr(settings.desktop_agent, "client_interface", False) is True,
        # RG-9: the owner's interface mods (interface.mods): Settings > Mods and the enabled mods read at start
        "mods": access.owner and getattr(settings.interface, "mods", False) is True,
        # UX-1 (engine/api/settings_view.py): the first Settings view of a new browser, the More entries switched off
        "settings_view": settings_view.settings_view(getattr(services, "database", None)), "switched_off": settings_view.switched_off(settings),
    }


def _desktop_voice(settings) -> dict | None:
    section = getattr(settings, "desktop_agent", None)
    if getattr(section, "enabled", False) is not True or getattr(section, "voice", False) is not True:
        return None
    return {"continuous": section.voice_continuous is True, "reply": section.voice_reply is not False}


def _artifact_run(settings) -> dict:
    """{on, seconds, memory_mb, python}: the Run panel's switch and limits, and whether the local Pyodide is there."""
    from engine.assistant.artifacts.run import pyodide, runner

    found = runner.limits(settings)
    return {**found, "python": found["on"] and pyodide.available(settings.paths.data_dir)}


def _update_notice(settings) -> dict | None:
    from engine.app import updates
    from engine.core import version as carlegid_version

    if not updates.notify_on(settings):
        return None
    return updates.notice(settings.paths.data_dir, carlegid_version.current())


@router.get("/system/resources", dependencies=[Depends(require_owner)], **typed(Resources))
async def resources(services: ModelAccess = Depends(get_services)):
    """VRAM, RAM and GPU/CPU split of the loaded models (owner only: they describe this computer)."""
    return await services.memory_planner.resources()


@router.get("/system/ollama-tuning", dependencies=[Depends(require_owner)], **typed(OllamaTuning))
async def ollama_tuning(refresh: bool = False, services: ModelAccess = Depends(get_services)):
    """Whether Ollama runs with the recommended settings (scripts/install/ollama_tuning.sh) and the command to apply them."""
    return await ollama_tuning_check.check(services.ollama, services.settings.ollama.base_url, force=refresh)


@router.get("/system/browser-agent", dependencies=[Depends(require_owner)])
async def browser_agent_policy(services: SettingsView = Depends(get_services)):
    """
    The browser agent's address policy (read-only): the browser benchmark (scripts/bench/run_browser_bench.py) runs only
    against an engine whose browser can open nothing but this computer's own addresses.
    """
    import asyncio

    from engine.integrations.browser.backend import detect_backend

    config = services.settings.browser_agent
    availability = await asyncio.to_thread(detect_backend)
    return {"enabled": str(config.enabled).lower() != "off", "available": bool(availability.ok),
            "backend": availability.backend, "reason": availability.reason, "headless": bool(config.headless),
            "allowed_domains": list(config.allowed_domains or []), "blocked_domains": list(config.blocked_domains or []),
            "allow_private_network": bool(config.allow_private_network)}


MAX_LSP_STATUS_ROOTS = 12


def open_code_roots(services: ConversationStorage) -> list[str]:
    """Code folders of the projects and of the recent chats that still exist (newest first, a few at most)."""
    import os

    rows = services.database.query(
        "SELECT folder AS path FROM projects WHERE folder IS NOT NULL AND folder != '' UNION ALL SELECT code_folder "
        "AS path FROM (SELECT code_folder FROM conversations WHERE code_folder IS NOT NULL AND code_folder != '' "
        "ORDER BY updated_at DESC LIMIT 50)")
    roots: list[str] = []
    for row in rows:
        path = str(row["path"])
        if path not in roots and os.path.isdir(path):
            roots.append(path)
    return roots[:MAX_LSP_STATUS_ROOTS]


@router.get("/system/language-servers", dependencies=[Depends(require_owner)], **typed(LanguageServers))
async def language_servers(services: ConversationStorage = Depends(get_services)):
    """Language servers for the languages of the open projects: available ones, how to install the missing ones."""
    import asyncio
    from pathlib import Path

    from engine.coding.lsp import get_manager, server_status

    manager = get_manager(services.settings)
    roots = open_code_roots(services)
    languages = await asyncio.to_thread(server_status, roots)
    return {"enabled": bool(manager.enabled), "projects": [Path(root).name for root in roots], "languages": languages,
            "running": manager.status()}


@router.get("/stats", **typed(UsageStatistics))
async def usage_statistics(days: int = 30, scope: str = "mine", group: str = "", access: Access = Depends(get_access),
                           services: ChatActivity = Depends(get_services)):
    """Usage statistics of the user; with scope=all (owner only) of every user, plus the benchmark history and the
    groups of accounts; `group` (scope=all) keeps the members of one group."""
    import asyncio

    from engine.core.settings import integration_options

    everyone = scope == "all" and access.owner
    prices = integration_options(services.settings, "usage_prices").get("models") or {}
    return await asyncio.to_thread(services.usage.summary, access.user_id, days, everyone,
                                   prices if isinstance(prices, dict) else {}, group[:64] or None)


class UsagePricesBody(BaseModel):
    models: dict[str, list[float]] = Field(default_factory=dict)   # pattern -> [USD per M input, per M output]


@router.get("/stats/prices", dependencies=[Depends(require_owner)], **typed(UsagePrices))
async def usage_prices(services: SettingsView = Depends(get_services)):
    """The owner's prices of remote models (integrations.usage_prices.models), the valid entries in their order."""
    from engine.core.settings import integration_options
    from engine.maintenance.usage_stats import valid_prices

    return {"models": valid_prices(integration_options(services.settings, "usage_prices").get("models"))}


@router.put("/stats/prices", dependencies=[Depends(require_owner)], **typed(UsagePrices))
async def set_usage_prices(body: UsagePricesBody, services: SettingsView = Depends(get_services)):
    """Saves the owner's prices into config/settings.local.yaml (the old file kept in data/settings_backups); they
    apply at once: the next statistics are priced with them. An empty map removes every price."""
    import asyncio

    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path
    from engine.core.settings.local_edit import write_local_values
    from engine.maintenance.usage_stats import checked_prices

    try:
        models = checked_prices(body.models)
        await asyncio.to_thread(write_local_values, [(("integrations", "usage_prices", "models"), models)],
                                local_config_path(config_file()), services.settings.paths.data_dir / "settings_backups",
                                "usage-prices")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from None
    section = services.settings.integrations.get("usage_prices")
    services.settings.integrations["usage_prices"] = {**(section if isinstance(section, dict) else {}), "models": models}
    return {"models": models}


# --------------------------------------------------------------------------- #
# MCP connectors (owner only)
# --------------------------------------------------------------------------- #

class ConnectorBody(BaseModel):
    name: str
    template: str
    values: dict[str, str] = Field(default_factory=dict)
    permission: str = "ask"                 # "ask" before every use, or "auto"
    env_file: str = ""                      # optional credentials file (KEY=VALUE or JSON), re-read at every start


@router.get("/mcp/servers", dependencies=[Depends(require_owner)], **typed(list[McpServerEntry]))
async def mcp_servers(services: McpAccess = Depends(get_services)):
    """
    Running connectors with their tools; the ones added from the interface are marked removable. Connectors added
    from the interface but disabled (e.g. installed from a package, waiting for their secrets) are listed too, and
    the ones that sign in with OAuth say whether a sign-in is stored.
    """
    from engine.integrations.mcp_bridge import STATUS_DISABLED, oauth_account

    from_interface = services.mcp_config.load()
    running = services.mcp.describe() if services.mcp else []
    names = {server["name"] for server in running}
    running += [{"name": name, "status": STATUS_DISABLED, "error": None, "tools": []}
                for name, config in from_interface.items()
                if name not in names and isinstance(config, dict) and not config.get("enabled", True)]
    every = services.mcp_config.merged_with(services.settings.mcp_servers)
    from engine.integrations.mcp_isolation import entry_fields
    from engine.integrations.mcp_stats import summary
    connections = {c.name: c for c in (getattr(services.mcp, "connections", None) or [])}
    for server in running:
        server["removable"] = server["name"] in from_interface
        server["stats"] = summary(server["name"])          # calls, failure rate, median / p95 (mcp_stats.py)
        server["config"] = masked(from_interface[server["name"]]) if server["name"] in from_interface else None
        config = every.get(server["name"])
        connection = connections.get(server["name"])
        # isolation (SR26-28: "not_sandboxed" for the ones added before), why a sandboxed one may fail, its program's pin
        server.update(entry_fields(server, config or getattr(connection, "config", None), connection))
        if uses_oauth(config) and services.mcp_oauth is not None:
            server["oauth"] = services.mcp_oauth.status(oauth_account(config), server["name"], str(config.get("url") or ""))
    return running


@router.get("/mcp/catalog", dependencies=[Depends(require_owner)], **typed(list[McpCatalogEntry]))
async def mcp_catalog(services: SettingsView = Depends(get_services)):
    """The catalog; sandbox = a new connector of that entry starts in the sandbox here (mcp_isolation.py)."""
    import asyncio

    from engine.core.settings.loading import integration_options
    from engine.integrations.mcp_isolation import isolation_works
    entries = catalog()
    on = bool(integration_options(services.settings, "mcp_bridge").get("sandbox_new_connectors", True)) \
        and any(entry["sandbox"] for entry in entries) and await asyncio.to_thread(isolation_works)
    return [{**entry, "sandbox": entry["sandbox"] and on} for entry in entries]


async def _reload_connectors(services: McpTools) -> list[dict]:
    from engine.integrations.mcp_project import connector_configs   # with the approved .mcp.json servers
    await services.mcp.reload(connector_configs(services), services.tools, services.permissions)
    return await mcp_servers(services)


@router.post("/mcp/servers", dependencies=[Depends(require_owner)], **typed(list[McpServerEntry]))
async def add_mcp_server(body: ConnectorBody, services: McpTools = Depends(get_services)):
    """Adds a connector from the catalog and starts it; its tools become CarlEgid tools at once."""
    try:
        config = build_config(body.template, body.values, body.permission, secrets_from_file=bool(body.env_file.strip()))
        if body.env_file.strip():
            from engine.integrations.mcp_bridge import CredentialsFileError, load_env_file
            try:
                load_env_file(body.env_file.strip())            # checked now; read again at every start
            except CredentialsFileError as exc:
                raise ValueError(msg("Credentials file not readable: {path}", path=body.env_file.strip())) from exc
            config["env_file"] = body.env_file.strip()
        from engine.integrations.mcp_isolation import enroll_new
        name = body.name.strip().lower()
        services.mcp_config.add(name, await enroll_new(name, config, services.settings))   # SR26-28: sandboxed
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return await _reload_connectors(services)


class CustomConnectorBody(BaseModel):
    """`carlegid mcp add` (Claude Code's `claude mcp add`): a server of the owner's own, not from the catalog."""
    name: str
    url: str = ""                                            # Streamable HTTP; exactly one of url / command
    command: str = ""                                        # stdio: a program on the PATH or an absolute path
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)        # stored 0600, masked when listed
    headers: dict[str, str] = Field(default_factory=dict)    # e.g. Authorization of an HTTP server, masked too
    permission: str = "ask"
    roots: list[str] = Field(default_factory=list)           # folders it may work in (MCP roots)


@router.post("/mcp/servers/custom", dependencies=[Depends(require_owner), Depends(recent_sign_in)],
             **typed(list[McpServerEntry]))
async def add_custom_mcp_server(body: CustomConnectorBody, services: McpTools = Depends(get_services)):
    """Adds the owner's own connector (custom_config checks it) and starts it, like a catalog one."""
    from engine.integrations.mcp_catalog import custom_config
    from engine.integrations.mcp_isolation import enroll_new
    try:
        name = body.name.strip().lower()
        services.mcp_config.add(name, await enroll_new(name, custom_config(body.model_dump()), services.settings))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return await _reload_connectors(services)


@router.delete("/mcp/servers/{name}", dependencies=[Depends(require_owner)], **typed(list[McpServerEntry]))
async def remove_mcp_server(name: str, services: McpTools = Depends(get_services)):
    from engine.integrations import mcp_pinning
    if not services.mcp_config.remove(name):
        raise HTTPException(status_code=404, detail=msg("Connector not found (connectors written in settings.yaml are removed there)"))
    mcp_pinning.forget(name)                               # added again later: its tools are approved anew
    return await _reload_connectors(services)


@router.post("/mcp/servers/{name}/diagnose", dependencies=[Depends(require_owner)], **typed(McpDiagnosis))
async def diagnose_mcp_server(name: str, services: McpAccess = Depends(get_services)):
    """Test start of a connector: process / connection, handshake, tool list, stderr, timing (the running one is untouched)."""
    from engine.core.settings.loading import integration_options
    from engine.integrations.mcp_bridge import diagnose_server

    config = services.mcp_config.merged_with(services.settings.mcp_servers).get(name)
    if not isinstance(config, dict):
        raise HTTPException(status_code=404, detail=msg("Connector not found"))
    # the handshake as the running connection opens it (integrations.mcp_bridge.discover_probe)
    return await diagnose_server(name, config, oauth=services.mcp_oauth,
                                 options=integration_options(services.settings, "mcp_bridge"))


class SandboxSwitchBody(BaseModel):
    on: bool


@router.post("/mcp/servers/{name}/sandbox", dependencies=[Depends(require_owner)], **typed(list[McpServerEntry]))
async def switch_mcp_sandbox(name: str, body: SandboxSwitchBody, services: McpTools = Depends(get_services)):
    """A connector's own sandbox switch (SR26-28): off = it runs outside, as before (the rollback); on = enrolled now."""
    from engine.integrations.mcp_isolation import switch_checked
    config = services.mcp_config.load().get(name)
    if not isinstance(config, dict):
        raise HTTPException(status_code=404, detail=msg("Connector not found"))
    try:
        services.mcp_config.add(name, await switch_checked(name, config, body.on, services.settings.paths.data_dir))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return await _reload_connectors(services)


class EnableConnectorBody(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)    # the secret fields left empty by the package
    permission: str = "ask"
    env_file: str = ""


@router.post("/mcp/servers/{name}/enable", dependencies=[Depends(require_owner)], **typed(list[McpServerEntry]))
async def enable_mcp_server(name: str, body: EnableConnectorBody, services: McpTools = Depends(get_services)):
    """
    Enables a connector added disabled (installed from a package): the values it kept plus the ones typed now
    build the configuration again from its catalog entry, then it starts.
    """
    config = services.mcp_config.load().get(name)
    if not isinstance(config, dict) or config.get("enabled", True) or not config.get("template"):
        raise HTTPException(status_code=404, detail=msg("Connector not found"))
    values = {**(config.get("values") or {}), **{k: v for k, v in body.values.items() if str(v).strip()}}
    try:
        built = build_config(config["template"], values, body.permission, secrets_from_file=bool(body.env_file.strip()))
        if body.env_file.strip():
            from engine.integrations.mcp_bridge import CredentialsFileError, load_env_file
            try:
                load_env_file(body.env_file.strip())
            except CredentialsFileError as exc:
                raise ValueError(msg("Credentials file not readable: {path}", path=body.env_file.strip())) from exc
            built["env_file"] = body.env_file.strip()
        from engine.integrations.mcp_isolation import enroll_new
        services.mcp_config.add(name, await enroll_new(name, built, services.settings))     # its first start: SR26-28
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return await _reload_connectors(services)


# --------------------------------------------------------------------------- #
# Sign-in of remote MCP servers (OAuth 2.1 + PKCE), owner only: engine/integrations/mcp_oauth.py
# --------------------------------------------------------------------------- #

class OAuthStartBody(BaseModel):
    origin: str                              # the interface's address as the browser sees it (location.origin)


class OAuthCompleteBody(BaseModel):
    state: str
    code: str = ""
    error: str = ""


def _oidc_state(settings) -> dict:
    from engine.security.auth.oidc import public_state

    return public_state(settings)


def _redirect_uri(origin: str, request: Request, services: SettingsView) -> str:
    """
    Where the authorization server sends the owner's browser back: the root of THIS CarlEgid's interface (its port,
    a host of this computer or the host the browser used to reach the engine), never an address chosen freely.
    """
    from urllib.parse import urlsplit

    from engine.core.platform.network import is_this_computer

    try:
        parts = urlsplit(origin.strip())
        port = parts.port
    except ValueError:
        parts, port = None, None
    host = (parts.hostname or "").lower() if parts else ""
    request_host = (request.url.hostname or "").lower()
    if (not parts or parts.scheme not in ("http", "https") or parts.username or parts.password or parts.path not in ("", "/")
            or parts.query or port != services.settings.server.interface_port
            or not (host == "localhost" or host == request_host or is_this_computer(host))):
        raise HTTPException(status_code=400, detail=msg("Invalid interface address"))
    return f"{parts.scheme}://{parts.netloc}/"


@router.post("/mcp/oauth/{name}/start", dependencies=[Depends(recent_sign_in)], **typed(OAuthStarted))
async def start_mcp_oauth(name: str, body: OAuthStartBody, request: Request, access: Access = Depends(require_owner),
                          services: McpAccess = Depends(get_services)):
    """Starts the sign-in of a connector: the authorization address the browser must open (bound to this account)."""
    from engine.integrations.mcp_oauth import OAuthError, user_key

    config = services.mcp_config.merged_with(services.settings.mcp_servers).get(name)
    if not uses_oauth(config) or services.mcp_oauth is None:
        raise HTTPException(status_code=404, detail=msg("Connector not found"))
    try:
        url = await services.mcp_oauth.start(name, config, user_key(access.user_id), _redirect_uri(body.origin, request, services))
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return {"authorization_url": url}


@router.post("/mcp/oauth/complete", **typed(OAuthCompleted))
async def complete_mcp_oauth(body: OAuthCompleteBody, access: Access = Depends(require_owner),
                             services: McpTools = Depends(get_services)):
    """
    The interface posts back what the authorization server returned. Accepted only from the account that started
    the flow (state bound to it, single use); the tokens are stored encrypted for that account.
    """
    from engine.integrations.mcp_oauth import OAuthError, user_key

    if services.mcp_oauth is None:
        raise HTTPException(status_code=404, detail=msg("Connector not found"))
    account = user_key(access.user_id)
    try:
        name = await services.mcp_oauth.complete(body.state, body.code, account, body.error)
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    config = services.mcp_config.load().get(name)
    if uses_oauth(config):
        services.mcp_config.add(name, {**config, "oauth": {**config["oauth"], "account": account}})
    return {"server": name, "servers": await _reload_connectors(services)}


@router.delete("/mcp/oauth/{name}", dependencies=[Depends(recent_sign_in)], **typed(list[McpServerEntry]))
async def sign_out_mcp_oauth(name: str, access: Access = Depends(require_owner), services: McpTools = Depends(get_services)):
    """Forgets the stored tokens of a connector (of this account); the connector stays, waiting for a new sign-in."""
    from engine.integrations.mcp_bridge import oauth_account

    config = services.mcp_config.merged_with(services.settings.mcp_servers).get(name)
    if not uses_oauth(config) or services.mcp_oauth is None:
        raise HTTPException(status_code=404, detail=msg("Connector not found"))
    services.mcp_oauth.sign_out(oauth_account(config), name)
    return await _reload_connectors(services)


@router.get("/tools", **typed(list[ToolEntry]))
async def list_tools(services: McpTools = Depends(get_services)):
    permissions = services.permissions
    return [{**tool, "policy": permissions.policy_for(tool["name"])} for tool in services.tools.describe()]
