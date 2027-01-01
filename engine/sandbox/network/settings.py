"""
The "limited" network of the sandbox edited from Settings (owner only, engine/api/routes/system/sandbox_network.py).

Three engine settings of the agent section are edited here: sandbox_network_limited (off | offline | all),
sandbox_limited_presets (names of engine/sandbox/network/proxy.py PRESETS / PRESET_GROUPS) and sandbox_limited_hosts
(extra host names). The choice made in Settings is saved in <data_dir>/sandbox_network.json (written 0600, atomically)
and laid over config/settings.yaml (and its local overlay) when the engine starts and at once on the running
settings: the sandbox reads them at every run. Without that file the configuration files decide, as before.

Validation of the extra hosts (the proxy enforces the same boundaries at connection time; this keeps the list
honest and explains a mistake when it is typed):
  - a host name, or a URL / host:port reduced to its host; never a path or a CIDR range ("/")
  - "*." + a domain of at least two labels ("*.example.org"); no other wildcard ("*", "*.org", "a*.b.org")
  - never an address of this computer or of the local network: loopback, private, link-local, reserved IPs, and
    "localhost", single-label names ("nas") or local-only suffixes (.local, .lan, .home.arpa, .internal...)
  - a public IP address only when written literally; at most MAX_HOSTS entries

The limited network only replaces the network decided by the policy (see engine/sandbox/core/
limited_network_hosts): a run whose network the user approved explicitly keeps the full network, as before.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from engine.core.platform.os_support import protect_secret_file
from engine.core.i18n import msg
from engine.sandbox.network.proxy import PRESET_GROUPS, PRESETS, normalize_host, public_address

logger = logging.getLogger(__name__)

FILE_NAME = "sandbox_network.json"
MODES = ("off", "offline", "all")
MAX_HOSTS = 200
MAX_HOST_CHARS = 253
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
# Names that only resolve inside a local network (RFC 6762 / 8375 and common router / intranet suffixes)
LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".home", ".home.arpa", ".internal", ".intranet", ".corp",
                  ".localdomain", ".arpa", ".test", ".invalid", ".example")


class NetworkSettingsError(ValueError):
    """An invalid value from Settings; the message is shown to the user."""


def settings_file(data_dir: Path) -> Path:
    return Path(data_dir) / FILE_NAME


def validate_host(raw: Any) -> str:
    """The normalised host of one entry of the extra-hosts list, or NetworkSettingsError (message for the user)."""
    text = str(raw or "").strip()
    if not text:
        raise NetworkSettingsError(msg("Empty host name"))
    if "/" in text and "://" not in text:
        raise NetworkSettingsError(msg("Not a host name (no paths or address ranges): {host}", host=text))
    host = normalize_host(text)
    if not host or len(host) > MAX_HOST_CHARS:
        raise NetworkSettingsError(msg("Not a host name: {host}", host=text))
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if not public_address(str(ip)):
            raise NetworkSettingsError(msg("Addresses of this computer or of the local network are not allowed: {host}",
                                           host=text))
        return str(ip)
    wildcard = host.startswith("*.")
    name = host[2:] if wildcard else host
    if "*" in name:
        raise NetworkSettingsError(msg("Only a wildcard at the start is allowed, as in *.example.org: {host}", host=text))
    try:
        name = name.encode("idna").decode("ascii")          # internationalised names in their punycode form
    except UnicodeError:
        raise NetworkSettingsError(msg("Not a host name: {host}", host=text)) from None
    labels = name.split(".")
    if not all(_LABEL.match(label) for label in labels) or labels[-1].isdigit():
        raise NetworkSettingsError(msg("Not a host name: {host}", host=text))
    if wildcard and len(labels) < 2:
        raise NetworkSettingsError(msg("A wildcard needs a domain, as in *.example.org: {host}", host=text))
    if name == "localhost" or len(labels) < 2 or any(name.endswith(suffix) or name == suffix[1:]
                                                     for suffix in LOCAL_SUFFIXES):
        raise NetworkSettingsError(msg("Names of this computer or of the local network are not allowed: {host}",
                                       host=text))
    return f"*.{name}" if wildcard else name


def validate(mode: Any, presets: Any, hosts: Any) -> dict[str, Any]:
    """The checked {mode, presets, hosts}; NetworkSettingsError names the first invalid entry."""
    mode = str(mode or "").strip().lower()
    if mode not in MODES:
        raise NetworkSettingsError(msg("Unknown network mode: {mode}", mode=mode))
    known = set(PRESETS) | set(PRESET_GROUPS)
    chosen: list[str] = []
    for raw in presets or []:
        name = str(raw or "").strip().lower()
        if name not in known:
            raise NetworkSettingsError(msg("Unknown network preset: {name}", name=name))
        if name not in chosen:
            chosen.append(name)
    entries = [h for h in (hosts or []) if str(h or "").strip()]
    if len(entries) > MAX_HOSTS:
        raise NetworkSettingsError(msg("At most {count} extra hosts", count=MAX_HOSTS))
    valid: list[str] = []
    for raw in entries:
        host = validate_host(raw)
        if host not in valid:
            valid.append(host)
    return {"mode": mode, "presets": chosen, "hosts": valid}


def current(agent: Any) -> dict[str, Any]:
    """The values in force (from the running settings)."""
    mode = str(getattr(agent, "sandbox_network_limited", "off") or "off").strip().lower()
    return {"mode": mode if mode in MODES else "off",
            "presets": [str(p) for p in (getattr(agent, "sandbox_limited_presets", None) or [])],
            "hosts": [str(h) for h in (getattr(agent, "sandbox_limited_hosts", None) or [])]}


def apply(agent: Any, values: dict[str, Any]) -> None:
    agent.sandbox_network_limited = values["mode"]
    agent.sandbox_limited_presets = list(values["presets"])
    agent.sandbox_limited_hosts = list(values["hosts"])


def save(data_dir: Path, agent: Any, values: dict[str, Any]) -> None:
    """Writes the checked values (0600, atomically) and applies them to the running settings."""
    target = settings_file(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(values, ensure_ascii=False, indent=1))
            handle.flush()
            os.fsync(handle.fileno())
        protect_secret_file(temporary)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)          # our own temporary file, never a user file
        raise
    apply(agent, values)


def load_saved(settings: Any) -> bool:
    """At start: the values saved from Settings laid over the configuration. False = no (valid) file, nothing changed."""
    path = settings_file(settings.paths.data_dir)
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        values = validate(data.get("mode"), data.get("presets"), data.get("hosts"))
    except (OSError, ValueError, TypeError, AttributeError) as exc:     # TypeError: a hand-edited non-list value
        logger.warning("Ignoring %s: %s", path, exc)
        return False
    apply(settings.agent, values)
    return True


def presets_view() -> dict[str, Any]:
    """The presets offered in Settings, by group, with their hosts."""
    grouped = {member for members in PRESET_GROUPS.values() for member in members}
    groups = [{"name": group, "presets": [{"name": name, "hosts": list(PRESETS[name])} for name in members]}
              for group, members in PRESET_GROUPS.items()]
    others = [{"name": name, "hosts": list(hosts)} for name, hosts in PRESETS.items() if name not in grouped]
    if others:
        groups.append({"name": "other", "presets": others})
    return {"groups": groups}


def expanded_presets(presets: list[str]) -> list[str]:
    """Group names replaced by their members (the checkboxes of Settings are per preset)."""
    found: list[str] = []
    for name in presets:
        for member in PRESET_GROUPS.get(name, (name,)):
            if member in PRESETS and member not in found:
                found.append(member)
    return found
