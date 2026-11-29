"""
What Settings > Connectors shows (engine/api/routes/integrations/connectors.py): every catalogue entry with the
owner's settings for it, where its secret comes from (env | file | none: never the value), the options its address
or driver reads, whether the sign-in button serves it, and why an enabled one has no tool. Plus the archived entries
of the MCP catalogue with the entry to choose instead (`replaced_by`, engine/integrations/mcp_catalog.py).
"""

from __future__ import annotations

import re
from typing import Any

from engine.integrations.connectors import catalog, hub, profiles
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.oauth import signs_in
from engine.integrations.connectors.spec import DRIVER, GROUPS, ConnectorSpec


def option_names(spec: ConnectorSpec) -> list[str]:
    """The options this entry reads: its address placeholders, defaults, choices, option headers, driver / vault."""
    templates = [spec.base_url, spec.auth.oauth_authorize_url, spec.auth.oauth_token_url,
                 *(op.base for op in spec.operations)]
    names = {name for template in templates for name in re.findall(r"\{(\w+)\}", template)} - {"url"}
    names |= set(spec.defaults) | set(spec.choices) | set(spec.option_headers.values())
    if any(op.runner == DRIVER for op in spec.operations):
        names.add("database")
    if spec.name == "obsidian":
        names.add("vault")
    return sorted(names)


def row(spec: ConnectorSpec, config: ServiceConfig, settings: Any, registry: Any) -> dict[str, Any]:
    credential = Credential(config, hub.secrets_dir(settings))
    tool = registry.get(f"connector_{spec.name}") if registry is not None else None
    return {
        "name": spec.name, "label": spec.label, "group": spec.group, "status": spec.status, "summary": spec.summary,
        "docs": spec.docs, "self_hosted": spec.self_hosted, "default_url": spec.default_url,
        "read_only": spec.read_only, "has_writes": any(op.write for op in spec.operations),
        "auth": "oauth2" if spec.auth.oauth_token_url else spec.auth.kind, "oauth": signs_in(spec),
        "needs_secret": spec.auth.kind != "none" and not spec.auth.optional,
        "secret_hint": spec.secret_hint, "account_hint": spec.account_hint, "notes": spec.notes,
        "options_known": option_names(spec), "defaults": {key: str(value) for key, value in spec.defaults.items()},
        "choices": {key: list(values) for key, values in spec.choices.items()},
        "enabled": config.enabled, "url": config.url, "account": config.account,
        "writes": config.writes and not spec.read_only, "permission": config.permission,
        "verify_tls": config.verify_tls, "options": {key: ", ".join(map(str, value)) if isinstance(value, list) else str(value)
                                                   for key, value in config.options.items()
                                                   if not isinstance(value, dict)},
        "profiles": {name: {"permission": profile.permission, "secret_env": profile.env_var,
                            "secret": Credential(profile, hub.secrets_dir(settings)).source()}
                     for name, profile in profiles.profiles(config).items()},
        "secret": credential.source(), "secret_env": config.env_var,
        "problem": hub.problem_of(config) if config.enabled else "", "tool": tool.name if tool is not None else "",
    }


def archived_mcp() -> list[dict[str, str]]:
    """The MCP catalogue entries no longer maintained, with the one to choose instead."""
    from engine.integrations.mcp_catalog import catalog as mcp_catalog

    entries = mcp_catalog()
    names = {entry["id"]: entry["name"] for entry in entries}
    return [{"id": entry["id"], "name": entry["name"], "replaced_by": entry["replaced_by"],
             "replaced_by_name": names.get(entry["replaced_by"], entry["replaced_by"])}
            for entry in entries if entry.get("replaced_by")]


def view(settings: Any, registry: Any) -> dict[str, Any]:
    configured = hub.configured(settings)
    rows = [row(spec, configured.get(name) or ServiceConfig(name=name), settings, registry)
            for name, spec in catalog.entries().items()]
    groups = list(GROUPS) + (["imported"] if catalog.IMPORTED else [])
    return {"groups": groups, "connectors": rows, "archived_mcp": archived_mcp()}


def one(settings: Any, registry: Any, name: str) -> dict[str, Any]:
    spec = catalog.get(name)
    config = hub.configured(settings).get(spec.name) or ServiceConfig(name=spec.name)
    return row(spec, config, settings, registry)
