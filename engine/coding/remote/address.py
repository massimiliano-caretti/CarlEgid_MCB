"""
The address of a remote workspace (ssh://user@host[:port]/path) and the remote paths inside it.

Every path a tool is given is judged LEXICALLY here first (POSIX rules, the remote root as the base of the relative
paths): a path that leaves the root ("..", an absolute path elsewhere) is refused before anything is sent. The remote
side checks again with `realpath` in the same command (workspace.py), so a symbolic link out of the root is refused
too. Sensitive names (keys, .env, hidden folders) are judged by the rules of the local file tools
(engine/tools/files/files.py), on the part of the path below the root.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urlsplit

from engine.core.i18n import msg

HOST_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,252}$")
USER_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
SCP_FORM = re.compile(r"^(?:(?P<user>[^@\s/:]+)@)?(?P<host>[^@\s/:]+):(?P<path>/.*)$")


class RemoteAddressError(ValueError):
    """An ssh:// address that cannot be used (the message is for the user)."""


# --------------------------------------------------------------------------- #
# The address
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class RemoteAddress:
    host: str                   # an ~/.ssh/config alias or a host name / address
    root: str                   # absolute POSIX path of the remote folder
    user: str = ""              # "" = the one ~/.ssh/config (or the local user name) gives
    port: int = 0               # 0 = the one ~/.ssh/config (or 22) gives

    @property
    def target(self) -> str:
        """user@host (or host) as the ssh client takes it."""
        return f"{self.user}@{self.host}" if self.user else self.host

    @property
    def url(self) -> str:
        port = f":{self.port}" if self.port else ""
        return f"ssh://{self.target}{port}{self.root}"

    def with_root(self, root: str) -> "RemoteAddress":
        return RemoteAddress(self.host, root, self.user, self.port)


def parse(url: str) -> RemoteAddress:
    """RemoteAddress of ssh://[user@]host[:port]/absolute/path; RemoteAddressError otherwise."""
    text = (url or "").strip()
    parts = urlsplit(text)
    if parts.scheme != "ssh" or not parts.hostname:
        raise RemoteAddressError(msg("Not a remote folder: write ssh://user@host/path"))
    try:
        port = parts.port or 0
    except ValueError:
        raise RemoteAddressError(msg("Not a remote folder: write ssh://user@host/path")) from None
    user = unquote(parts.username or "")
    host = parts.hostname
    root = posixpath.normpath(unquote(parts.path or ""))
    if not HOST_NAME.match(host) or (user and not USER_NAME.match(user)) or parts.password or parts.query:
        raise RemoteAddressError(msg("Not a remote folder: write ssh://user@host/path"))
    if not root.startswith("/") or root == "/" or "\x00" in root or "\n" in root:
        raise RemoteAddressError(msg("The remote folder must be an absolute path below / (e.g. ssh://me@host/home/me/project)"))
    return RemoteAddress(host=host, root=root, user=user, port=port)


def expand(text: str, folders: dict | None = None) -> str:
    """The ssh:// address of what a user may type: ssh://user@host/path, [user@]host:/path, or a name of
    remote_workspace.folders (the terminal chat's and ACP's --remote); RemoteAddressError otherwise."""
    value = (text or "").strip()
    named = (folders or {}).get(value)
    if isinstance(named, str) and named.strip() and named.strip() != value:
        value = named.strip()
    if value.startswith("ssh://"):
        return value
    match = SCP_FORM.match(value)
    if not match:
        raise RemoteAddressError(msg("Not a remote folder: write host:/path, ssh://user@host/path or a name of "
                                     "remote_workspace.folders"))
    user = f"{match['user']}@" if match["user"] else ""
    return f"ssh://{user}{match['host']}{quote(match['path'], safe='/')}"


# --------------------------------------------------------------------------- #
# Paths inside the root
# --------------------------------------------------------------------------- #

def inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def resolve(raw: str | None, root: str, cwd: str | None = None) -> str | None:
    """The absolute remote path of `raw` (relative: from `cwd`, else the root), or None when it leaves the root."""
    text = str(raw or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    if "\x00" in text or "\n" in text:
        return None
    if text in ("", ".", "~"):
        text = cwd or root
    elif text.startswith("~/"):
        text = posixpath.join(root, text[2:])           # "~" of a remote workspace is its root, never the home
    path = posixpath.normpath(text if text.startswith("/") else posixpath.join(cwd or root, text))
    return path if inside(path, root) else None


def relative(path: str, root: str) -> str:
    """The path as the model should write it: relative to the root ("." for the root itself)."""
    return posixpath.relpath(path, root) if inside(path, root) else path


def is_sensitive(path: str, root: str) -> bool:
    """A secret-looking remote path (the local tools' rules), judged on the part below the root."""
    from engine.tools.files.files import SENSITIVE_NAME_PATTERN

    below = PurePosixPath(relative(path, root))
    hidden = any(part.startswith(".") and part not in {".", ".."} for part in below.parts)
    return hidden or bool(SENSITIVE_NAME_PATTERN.search(str(below)))


def outside_message(raw: object, address: RemoteAddress) -> str:
    """Model-facing (English): a path the remote workspace refuses."""
    return (f"path outside the remote workspace ({str(raw)[:200]}): this chat works only inside {address.url}; "
            "use a path relative to it")
