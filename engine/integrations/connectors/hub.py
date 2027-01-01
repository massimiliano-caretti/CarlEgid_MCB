"""
The connectors the owner turned on: their tools in the registry, their state, their doctor rows.

    settings integrations.connectors.services.<name>   (config.py: enabled, url, account, writes, permission...)

install(registry, permissions, settings) runs once when the services are built: for each connector that is
`enabled: true`, native in the catalogue and complete enough to be called (a self-hosted one has its address), ONE
tool `connector_<name>` is registered, with the connector's permission as its default policy (the owner's own
agent.permissions entry wins). It opens no connection, resolves no name and reads no secret: a connector is off
until called, and a call that cannot work (no credential, a missing library, the service down) is a failed tool
result naming why, never an exception into the engine. Nothing is registered when no connector is on, so the tool
schemas of a CarlEgid without connectors are byte-identical to before (the schema-token ratchet sees no change).

keyword_entries(registry) gives the tool selector the pattern of each keyword-only connector tool registered
(build_services adds them: the tool is offered when the request names its service).

connector_checks() gives the doctor one row per connector in use (group "connectors"): which ones go online, a
missing secret, option or library (named with its install command and size), TLS verification switched off, writes
asked of a read-only connector, an unknown or not yet written (planned) name.
"""

from __future__ import annotations

import importlib.util
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from engine.integrations.connectors import catalog, catalog_cloud, profiles
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.drivers import INSTALL
from engine.integrations.connectors.spec import DRIVER, LOCAL, NATIVE
from engine.integrations.connectors.tool import ConnectorTool

logger = logging.getLogger(__name__)
SECTION = "connectors"


def configured(settings: Any) -> dict[str, ServiceConfig]:
    """Every connector named in settings, on or off, by name."""
    from engine.core.settings import integration_options

    services = integration_options(settings, SECTION).get("services") or {}
    if not isinstance(services, dict):
        return {}
    return {str(name).lower(): ServiceConfig.from_settings(str(name).lower(), values)
            for name, values in services.items()}


def secrets_dir(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / "secrets"


def problem_of(config: ServiceConfig) -> str:
    """Why an enabled connector gets no tool ("" = it gets one)."""
    spec = catalog.get(config.name)
    if spec is None:
        return "not in the connector catalogue"
    if spec.status != NATIVE:
        return f"planned, not written yet ({spec.notes})"
    issues = profiles.problems(config)
    if issues:
        return "; ".join(issues)
    named = profiles.profiles(config)
    if named:                                              # several stores (profiles.py): each one must be usable
        return "; ".join(f"profile {name}: {problem}" for name, profile in named.items()
                         for problem in [problem_of(profile_config(spec, profile))] if problem)
    if catalog_cloud.is_cloud_spec(spec):                  # S3, AWS, Azure, GCP: their own options and endpoints
        return catalog_cloud.problem(spec, config)
    over_http = all(op.runner not in (LOCAL, DRIVER) for op in spec.operations)
    if spec.self_hosted and over_http and not config.url:
        return f"no address (url) configured, e.g. {spec.default_url}"
    if spec.name == "obsidian" and not (config.options.get("vault") or config.url):
        return "no vault folder (options.vault) configured"
    if spec.name == "smb" and not str(config.options.get("share") or "").strip():
        return "no share (options.share) configured"
    return option_problem(spec, config)


def profile_config(spec, profile: ServiceConfig) -> ServiceConfig:
    """A profile checked as the connector it belongs to (its own name only names its secret)."""
    from dataclasses import replace

    return replace(profile, name=spec.name, options={k: v for k, v in profile.options.items() if k != "profiles"})


def protocol_notes(spec, config: ServiceConfig) -> tuple[list[str], list[str]]:
    """(warnings, facts) of the SSH connector for its doctor row: its known_hosts file and its command allow-list."""
    if spec.name != "ssh":
        return [], []
    from engine.integrations.connectors.sftp import (                     # no asyncssh import
        agent_socket, allowed_commands, known_hosts_path, uses_agent,
    )

    path = known_hosts_path(config)
    warnings = [] if path.is_file() else [f"no known_hosts file at {path}: every host is refused until its key is "
                                          "added (the first call shows the fingerprint)"]
    if uses_agent(config) and not agent_socket():
        warnings.append("options.agent is on but no ssh-agent is reachable (SSH_AUTH_SOCK)")
    commands = allowed_commands(config)
    facts = [f"commands: {', '.join(commands)}" if commands else "no commands allowed (options.commands)"]
    if uses_agent(config):
        facts.append("key from ssh-agent")
    return warnings, facts


def agent_signs(spec, config: ServiceConfig) -> bool:
    """An SSH connector signing in with the owner's ssh-agent needs no secret of its own."""
    if spec.name != "ssh":
        return False
    from engine.integrations.connectors.sftp import uses_agent

    return uses_agent(config)


def option_problem(spec, config: ServiceConfig) -> str:
    """A missing or wrong option the address needs (a Zotero library, a Shopify shop), "" when there is none."""
    options = {**spec.defaults, **{k: v for k, v in config.options.items() if v not in (None, "")}}
    templates = [spec.base_url, *(op.base for op in spec.operations)]
    needed = {name for template in templates for name in re.findall(r"\{(\w+)\}", template)} - {"url"}
    missing = sorted(name for name in needed if name not in options)
    account_needed = spec.auth.kind == "basic" and not (spec.auth.optional or spec.auth.bearer_without_account)
    if account_needed and not config.account:
        missing.insert(0, "account")
    if missing:
        return "no " + ", ".join(name if name == "account" else f"options.{name}" for name in missing) + " configured"
    for name, allowed in spec.choices.items():
        if options.get(name) not in allowed:
            return f"options.{name} must be one of {', '.join(allowed)}"
    return ""


def build_tools(settings: Any, transport=None) -> list[ConnectorTool]:
    """The tools of the enabled, usable connectors (no I/O)."""
    tools = []
    for name, config in configured(settings).items():
        if not config.enabled:
            continue
        problem = problem_of(config)
        if problem:
            logger.warning("Connector %s is on but gets no tool: %s", name, problem)
            continue
        tools.append(ConnectorTool(catalog.get(name), config, Credential(config, secrets_dir(settings)),
                                   transport=transport))
    return tools


def install(registry: Any, permissions: Any, settings: Any) -> list[str]:
    """Registers the tools of the enabled connectors; returns their names. Never raises."""
    names = []
    try:
        tools = build_tools(settings)
    except Exception:                                   # a broken section never stops the engine
        logger.exception("Connectors not installed")
        return []
    for tool in tools:
        if registry.get(tool.name) is not None:
            logger.warning("Connector tool %s not registered: the name is taken", tool.name)
            continue
        registry.register(tool)
        if permissions is not None:
            permissions.set_default_policy(tool.name, tool.policy)
        names.append(tool.name)
    return names


def apply(registry: Any, permissions: Any, settings: Any, name: str, selector: Any = None) -> str | None:
    """
    One connector again after a change in Settings > Connectors (on / off, address, writes, trusted reads, secret):
    its old tool goes (with the access token it kept in memory), the new one is registered when the connector is
    on and usable. The reads' policy follows the connector's `permission` unless the owner's own agent.permissions
    names the tool (that entry wins); the writes keep their dialog on every call whatever the policy
    (ConnectorTool.always_confirm). Returns the tool's name, None when it has none now. No I/O.
    """
    spec = catalog.get(name)
    if spec is None:
        return None
    tool_id = f"connector_{spec.name}"
    current = registry.get(tool_id)
    if current is not None and not isinstance(current, ConnectorTool):
        logger.warning("Connector tool %s not registered: the name is taken", tool_id)
        return None
    registry.unregister(tool_id)
    config = configured(settings).get(spec.name)
    if config is None or not config.enabled or problem_of(config):
        return None
    tool = ConnectorTool(spec, config, Credential(config, secrets_dir(settings)))
    registry.register(tool)
    owner_policies = getattr(getattr(settings, "agent", None), "permissions", None) or {}
    if permissions is not None and tool.name not in owner_policies:
        permissions.set_policy(tool.name, tool.policy)
    if selector is not None and tool.keyword_only:
        selector.add_keyword_tools(spec.keywords, (tool.name,))
    return tool.name


def keyword_entries(registry: Any) -> list[tuple[str, tuple[str, ...]]]:
    """(pattern, (tool name,)) of every keyword-only connector tool registered, for ToolSelector.add_keyword_tools."""
    return [(tool.spec.keywords, (tool.name,)) for tool in registry.all()
            if isinstance(tool, ConnectorTool) and tool.keyword_only]


def statuses(registry: Any) -> list[dict[str, Any]]:
    return [tool.status() for tool in registry.all() if isinstance(tool, ConnectorTool)]


def goes_online(spec, config: ServiceConfig) -> bool:
    """A cloud API, or a self-hosted one at an address outside this computer and the home network."""
    if spec.online:
        return True
    from engine.core.platform.net_activity import is_local

    url = catalog_cloud.reached_address(spec, config) if catalog_cloud.is_cloud_spec(spec) else config.url
    return bool(url) and not url.startswith("unix://") and not is_local(urlsplit(url).hostname or "")


def _dependency_missing(module: str) -> bool:
    return bool(module) and importlib.util.find_spec(module) is None       # never imports it


def connector_rows(settings: Any) -> list[tuple[str, str, str, str]]:
    """(id, level, label, detail) per connector in use: the doctor's rows without the formatting."""
    rows = []
    online = []
    for name, config in configured(settings).items():
        if not config.enabled:
            continue
        spec = catalog.get(name)
        label = spec.label if spec else name
        problem = problem_of(config)
        if problem:
            rows.append((name, "warn", label, f"on but unused: {problem}"))
            continue
        notes = []
        named = profiles.profiles(config)
        needs_secret = spec.auth.kind != "none" and not spec.auth.optional and not agent_signs(spec, config)
        for profile in (named.values() if named else [config]):
            if needs_secret and not Credential(profile, secrets_dir(settings)).configured():
                notes.append(f"no credential: set {profile.env_var} or data/secrets/connector_{profile.name} "
                             f"({spec.secret_hint})")
        if _dependency_missing(spec.dependency):
            notes.append(f"library {spec.dependency} missing ({INSTALL.get(spec.dependency, '')}, about "
                         f"{spec.dependency_mb:g} MB)")
        if not config.verify_tls:
            notes.append("TLS certificate verification is OFF (verify_tls: false)")
        warnings, facts = protocol_notes(spec, config)
        notes += warnings
        ignored = " (writes: true ignored: read-only in CarlEgid)" if config.writes and spec.read_only else ""
        online_here = any(goes_online(spec, profile_config(spec, profile)) for profile in named.values()) \
            if named else goes_online(spec, config)
        if named:
            facts = [*facts, "profiles: " + ", ".join(
                f"{key}{' (trusted reads)' if value.permission == 'auto' else ''}" for key, value in named.items())]
        if online_here:
            online.append(label)
        writes = ("reads and writes" if config.writes and not spec.read_only else "read-only") + ignored
        extra = "".join(f", {fact}" for fact in facts)
        detail = "; ".join(notes) if notes else f"ready ({writes}{', online' if online_here else ''}{extra})"
        rows.append((name, "warn" if notes else "ok", label, detail))
    if online:
        rows.append(("online", "info", "Connectors online", "These connectors talk to services on the Internet: "
                     + ", ".join(online)))
    return rows
