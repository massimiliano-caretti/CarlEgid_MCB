"""
Named profiles of one connector: several stores behind one tool (owner's choice 2026-10-29, S3 first).

    integrations:
      connectors:
        services:
          s3:
            enabled: true
            permission: ask               # the default of every profile
            options:
              default_profile: aws        # the profile of a call that names none (default: the first)
              profiles:
                aws:    {provider: aws, region: eu-south-1, account: AKIA...}
                minio:  {provider: custom, endpoint: "http://127.0.0.1:9000", account: carlegid, permission: auto}
                b2:     {provider: b2, region: eu-central-003, account: 0031...}

Each profile is a connector configuration of its own (account, url, permission, verify_tls, ca_file, timeout_s,
secret_env_var; every other key is an option merged over the connector's options), named `<connector>_<profile>`:
its secret is CARLEGID_CONNECTOR_S3_MINIO or data/secrets/connector_s3_minio, never another profile's. The tool
gets one more argument, `profile` (the names configured, so the model picks among them and nothing else).

Trusted reads stay per profile: the tool's reads policy is auto when at least one profile is `permission: auto`,
and every call to a profile left at `ask` then shows its dialog (ConnectorTool.always_confirm); with no profile on
auto the tool simply asks. A connector without `options.profiles` works exactly as before (one store, its schema
unchanged).
"""

from __future__ import annotations

import re
from typing import Any

from engine.integrations.connectors.config import PERMISSIONS, ServiceConfig

PROFILE_CONNECTORS = ("s3",)
PROFILE_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
OWN_FIELDS = ("account", "url", "permission", "verify_tls", "ca_file", "timeout_s", "secret_env_var")
MAX_PROFILES = 16


def raw_profiles(config: ServiceConfig) -> dict[str, Any]:
    value = config.options.get("profiles") if config.name in PROFILE_CONNECTORS else None
    return value if isinstance(value, dict) else {}


def profiles(config: ServiceConfig) -> dict[str, ServiceConfig]:
    """The valid profiles of a connector, by name, in the owner's order (empty = no profiles)."""
    base_options = {key: value for key, value in config.options.items() if key not in ("profiles", "default_profile")}
    found: dict[str, ServiceConfig] = {}
    for name, values in raw_profiles(config).items():
        name = str(name).strip().lower()
        if not PROFILE_NAME.match(name) or not isinstance(values, dict) or len(found) >= MAX_PROFILES:
            continue
        own = {key: values[key] for key in OWN_FIELDS if key in values}
        permission = str(own.get("permission") or config.permission).strip().lower()
        merged = ServiceConfig.from_settings(f"{config.name}_{name}", {
            "enabled": True, "writes": config.writes, "url": config.url, "account": config.account,
            "verify_tls": config.verify_tls, "ca_file": config.ca_file, "timeout_s": config.timeout_s, **own,
            "permission": permission if permission in PERMISSIONS else config.permission,
            "options": {**base_options, **{key: value for key, value in values.items() if key not in OWN_FIELDS}}})
        found[name] = merged
    return found


def problems(config: ServiceConfig) -> list[str]:
    """What is wrong with the profiles section (names, shapes, the default), "" items never."""
    raw = raw_profiles(config)
    if config.name in PROFILE_CONNECTORS and "profiles" in config.options and not raw:
        return ["options.profiles must be a mapping of profile names to their settings"]
    issues = [f"profile {name!r}: the name must be lowercase letters, digits, - or _ (at most 32)"
              for name in raw if not PROFILE_NAME.match(str(name).strip().lower())]
    issues += [f"profile {name!r}: its settings must be a mapping" for name, values in raw.items()
               if PROFILE_NAME.match(str(name).strip().lower()) and not isinstance(values, dict)]
    if len(raw) > MAX_PROFILES:
        issues.append(f"at most {MAX_PROFILES} profiles (the others are ignored)")
    default = str(config.options.get("default_profile") or "").strip().lower()
    if raw and default and default not in profiles(config):
        issues.append(f"options.default_profile {default!r} is not a profile")
    return issues


def default_profile(config: ServiceConfig, found: dict[str, ServiceConfig]) -> str:
    default = str(config.options.get("default_profile") or "").strip().lower()
    return default if default in found else next(iter(found), "")


def tool_policy(config: ServiceConfig, found: dict[str, ServiceConfig]) -> str:
    """The tool's reads policy: auto when one profile trusts its reads (the others then confirm each call)."""
    if not found:
        return config.permission
    return "auto" if any(profile.permission == "auto" for profile in found.values()) else "ask"


def with_profile_argument(schema: dict[str, Any], names: list[str], default: str) -> dict[str, Any]:
    """An operation's argument schema with the `profile` choice added (not required: the default is used)."""
    properties = {"profile": {"type": "string", "enum": names,
                              "description": f"Which store (profile); default {default}"},
                  **schema.get("properties", {})}
    return {**schema, "properties": properties}


def profile_secret_hint(config: ServiceConfig) -> str:
    return f"{config.env_var} or data/secrets/connector_{config.name}"
