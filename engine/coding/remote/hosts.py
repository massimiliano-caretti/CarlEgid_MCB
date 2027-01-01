"""
The hosts a chat may be bound to: the owner's explicit allow-list (remote_workspace.hosts), each entry an
~/.ssh/config alias or [user@]host[:port]. The aliases of ~/.ssh/config are listed for the selector, but only the
allow-listed ones can be bound: having a host in ~/.ssh/config is not a permission.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.coding.remote.address import HOST_NAME, USER_NAME, RemoteAddress

DEFAULT_SSH_CONFIG = "~/.ssh/config"
ENTRY = re.compile(r"^(?:(?P<user>[^@\s]+)@)?(?P<host>[^:@\s]+)(?::(?P<port>\d{1,5}))?$")


@dataclass(frozen=True)
class HostEntry:
    host: str
    user: str = ""
    port: int = 0

    @property
    def text(self) -> str:
        return (f"{self.user}@" if self.user else "") + self.host + (f":{self.port}" if self.port else "")

    def covers(self, address: RemoteAddress) -> bool:
        return (self.host.lower() == address.host.lower() and (not self.user or self.user == address.user)
                and (not self.port or self.port == (address.port or 22)))


def parse_entry(text: Any) -> HostEntry | None:
    match = ENTRY.match(str(text or "").strip())
    if not match or not HOST_NAME.match(match["host"]) or (match["user"] and not USER_NAME.match(match["user"])):
        return None
    return HostEntry(match["host"], match["user"] or "", int(match["port"] or 0))


def allow_list(settings: Any) -> list[HostEntry]:
    raw = getattr(getattr(settings, "remote_workspace", None), "hosts", None) or []
    return [entry for entry in (parse_entry(item) for item in raw) if entry is not None]


def allowed(settings: Any, address: RemoteAddress) -> bool:
    return any(entry.covers(address) for entry in allow_list(settings))


def config_aliases(path: str | Path = DEFAULT_SSH_CONFIG) -> list[str]:
    """The concrete Host names of an ssh config file (no wildcards, no negations; Include files are not followed)."""
    try:
        lines = Path(path).expanduser().read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    names: list[str] = []
    for line in lines:
        words = line.strip().split()
        if len(words) >= 2 and words[0].lower() == "host":
            names += [name for name in words[1:] if not any(c in name for c in "*?!") and name not in names]
    return names


def listed(settings: Any, config_path: str | Path = DEFAULT_SSH_CONFIG) -> list[dict[str, Any]]:
    """The selector's hosts: the allow-list first (bindable), then the ~/.ssh/config aliases that are not in it."""
    entries = allow_list(settings)
    aliases = config_aliases(config_path)
    rows = [{"name": entry.text, "host": entry.host, "user": entry.user, "port": entry.port, "allowed": True,
             "in_ssh_config": entry.host in aliases} for entry in entries]
    taken = {entry.host for entry in entries}
    rows += [{"name": alias, "host": alias, "user": "", "port": 0, "allowed": False, "in_ssh_config": True}
             for alias in aliases if alias not in taken]
    return rows
