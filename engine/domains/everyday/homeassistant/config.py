"""
Connection to Home Assistant: where the server is, its token, and who may use it.

Sources, the later winning:
  settings.yaml `homeassistant:`          defaults (HomeAssistantSettings in engine/core/settings/)
  data/homeassistant/connection.json      what the owner set in Settings (URL, TLS check, network users)
The token is a secret (SecretStore): the CARLEGID_HA_TOKEN environment variable, else data/secrets/homeassistant_token
(mode 600). It is never returned by an API, written to settings.yaml, put in a prompt or logged.

Local vs remote: a URL on this computer or the home network (private / loopback / link-local address, a single-label
host name, or .local / .lan / .home / .internal / .home.arpa) is LOCAL; anything else (e.g. a Nabu Casa or DuckDNS
address) is REMOTE and is used only after the user's OK (the "homeassistant_remote" online service).

Network users: the agent is owner-only unless the owner lists a user under network_users with the areas and / or
entities that user may see and control (control: false = read only). Nothing else is visible to that user.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

TOKEN_FILE = "homeassistant_token"
TOKEN_ENV = "CARLEGID_HA_TOKEN"
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_\-.]{20,4096}$")
LOCAL_SUFFIXES = (".local", ".lan", ".home", ".internal", ".home.arpa", ".localhost")
CONNECTION_FILE = "connection.json"
_lock = threading.Lock()


@dataclass
class UserAccess:
    """What one network user may reach (the owner's list)."""
    areas: tuple[str, ...] = ()               # area ids or names (case-insensitive)
    entities: tuple[str, ...] = ()            # entity ids
    control: bool = True                      # False = states and history only

    def to_dict(self) -> dict[str, Any]:
        return {"areas": list(self.areas), "entities": list(self.entities), "control": self.control}


@dataclass
class Connection:
    url: str = ""
    verify_tls: bool = True
    timeout_s: float = 15.0
    network_users: dict[str, UserAccess] = field(default_factory=dict)
    ca_bundle: str = ""                       # homeassistant.ca_bundle: the authority checked (with verify_tls)

    @property
    def configured(self) -> bool:
        return bool(self.url)

    @property
    def local(self) -> bool:
        return is_local_url(self.url)


def options(settings: Any) -> Any:
    """settings.homeassistant with its defaults (an old settings object without the section works too)."""
    from engine.core.settings import HomeAssistantSettings

    return getattr(settings, "homeassistant", None) or HomeAssistantSettings()


def data_folder(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / "homeassistant"


def token_store(settings: Any):
    from engine.core.i18n import msg
    from engine.integrations.channels.base import SecretStore

    return SecretStore(Path(settings.paths.data_dir) / "secrets", TOKEN_FILE, TOKEN_ENV, TOKEN_PATTERN,
                       lambda: msg("This does not look like a Home Assistant long-lived access token"))


def normalize_url(url: str) -> str:
    """http(s)://host[:port][/path] without the trailing slash or a pasted /api; ValueError when it is not a URL."""
    text = str(url or "").strip().rstrip("/")
    if not text:
        return ""
    if text.endswith("/api"):
        text = text[:-4]
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("the address must start with http:// or https:// and name a host")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("the address must not hold a user name, a password, a query or a fragment")
    return text


def is_local_url(url: str) -> bool:
    host = (urlsplit(url or "").hostname or "").strip("[]").lower()
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
        return address.is_private or address.is_loopback or address.is_link_local
    except ValueError:
        pass
    return host == "localhost" or "." not in host or host.endswith(LOCAL_SUFFIXES)


def _users(raw: Any) -> dict[str, UserAccess]:
    users = {}
    for user_id, item in (raw or {}).items() if isinstance(raw, dict) else ():
        item = item if isinstance(item, dict) else {}
        users[str(user_id)] = UserAccess(tuple(str(a) for a in item.get("areas") or ()),
                                         tuple(str(e) for e in item.get("entities") or ()),
                                         bool(item.get("control", True)))
    return users


def _stored(settings: Any) -> dict:
    path = data_folder(settings) / CONNECTION_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as exc:
        logger.warning("Home Assistant connection file not readable: %s", exc)
        return {}


def load(settings: Any) -> Connection:
    defaults = options(settings)
    stored = _stored(settings)
    url = stored.get("url", defaults.url)
    try:
        url = normalize_url(url)
    except ValueError:
        logger.warning("Home Assistant URL ignored (not a valid address)")
        url = ""
    # the list saved from Settings replaces the one of settings.yaml (an emptied list stays empty)
    users = _users(stored["network_users"] if "network_users" in stored else defaults.network_users)
    return Connection(url, bool(stored.get("verify_tls", defaults.verify_tls)),
                      float(defaults.timeout_s or 15.0), users,
                      str(getattr(defaults, "ca_bundle", "") or "").strip())


def save(settings: Any, url: str | None = None, verify_tls: bool | None = None,
         network_users: dict | None = None) -> Connection:
    """Writes what the owner set in Settings (only the given fields change)."""
    with _lock:
        data = _stored(settings)
        if url is not None:
            data["url"] = normalize_url(url)
        if verify_tls is not None:
            data["verify_tls"] = bool(verify_tls)
        if network_users is not None:
            data["network_users"] = {key: value.to_dict() for key, value in _users(network_users).items()}
        folder = data_folder(settings)
        folder.mkdir(parents=True, exist_ok=True)
        temporary = folder / (CONNECTION_FILE + ".tmp")
        temporary.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        temporary.replace(folder / CONNECTION_FILE)
    return load(settings)


def user_access(settings: Any, user_id: str | None) -> UserAccess | None:
    """The network user's allowance (None = not allowed at all)."""
    if not user_id:
        return None
    try:
        access = load(settings).network_users.get(str(user_id))
    except Exception as exc:                      # never open the agent because of a broken file
        logger.warning("Home Assistant network users not read: %s", exc)
        return None
    return access if access and (access.areas or access.entities) else None


def network_access(settings: Any, user_id: str | None) -> bool:
    """DomainAgent.network_access: the owner listed this user with at least one area or entity."""
    return user_access(settings, user_id) is not None
