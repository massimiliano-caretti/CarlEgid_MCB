"""
What the connectors that speak their own protocol share (SSH / SFTP, NAS / SMB, MQTT: sftp.py, smb.py, mqtt.py).

    endpoint()        the owner's address (ssh://host:22, smb://nas.lan, mqtts://broker:8883 or a bare host[:port])
                      as (scheme, host, port); never a user:password@ inside it
    address_problem() the SSRF guard of the HTTP connectors (engine/security/guards/url_guard.url_problem, private
                      addresses allowed: the owner typed it) on that host and port: never a link-local / metadata
                      address, never CarlEgid's own ports
    remote_path()     a file path argument: no control character, no ".." segment, at most MAX_PATH characters
    content_of()      bytes for the model: text when it is UTF-8, else base64, both cut at a cap and saying so
    scrub()           a library's error text without the secret

The size cap of every file read is MAX_FILE_BYTES (2 MB), as rest.MAX_BYTES for the HTTP connectors.
"""

from __future__ import annotations

import base64
import re
from typing import Any
from urllib.parse import urlsplit

from engine.integrations.connectors.spec import ConnectorError

MAX_FILE_BYTES = 2_000_000
MAX_PATH = 1024
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
BINARY = re.compile(rb"[\x00-\x08\x0e-\x1a\x1c-\x1f]")      # text keeps tab, newlines, form feed, ESC


def endpoint(url: str, label: str, schemes: tuple[str, ...], default_port: int,
             tls_port: tuple[str, int] | None = None) -> tuple[str, str, int]:
    """(scheme, host, port) of the owner's address; ConnectorError when it is not usable."""
    text = str(url or "").strip()
    if not text:
        raise ConnectorError(f"{label}: no address (url) configured", kind="invalid_input")
    try:
        parts = urlsplit(text if "//" in text else f"//{text}")
        port = parts.port
    except ValueError:
        raise ConnectorError(f"{label}: not a valid address", kind="invalid_input") from None
    scheme = parts.scheme or schemes[0]
    if scheme not in schemes:
        raise ConnectorError(f"{label}: the address must start with {' or '.join(s + '://' for s in schemes)}",
                             kind="invalid_input")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ConnectorError(f"{label}: no user:password@ inside the address (account and secret instead)",
                             kind="invalid_input")
    if not parts.hostname:
        raise ConnectorError(f"{label}: the address has no host", kind="invalid_input")
    if port is None:
        port = tls_port[1] if tls_port and scheme == tls_port[0] else default_port
    return scheme, parts.hostname, port


async def address_problem(host: str, port: int) -> str | None:
    """The HTTP connectors' guard on (host, port), private addresses allowed (see the module docstring)."""
    from engine.security.guards.url_guard import url_problem

    literal = f"[{host}]" if ":" in host else host
    return await url_problem(f"http://{literal}:{port}", allow_private=True)


async def check_address(host: str, port: int, label: str) -> None:
    problem = await address_problem(host, port)
    if problem:
        raise ConnectorError(f"{label}: address refused: {problem}", kind="refused")


def remote_path(value: Any, name: str = "path", default: str = "") -> str:
    """A path on the remote side: no control character, no ".." segment ("/" and "\\" both separate)."""
    text = str(value if value not in (None, "") else default)
    if not text:
        raise ConnectorError(f"{name} is required", kind="invalid_input")
    if len(text) > MAX_PATH or CONTROL.search(text):
        raise ConnectorError(f"{name}: not a usable path ({text[:60]!r})", kind="invalid_input")
    if any(part == ".." for part in re.split(r"[\\/]", text)):
        raise ConnectorError(f"{name}: '..' is not allowed in a path", kind="invalid_input")
    return text


def content_of(raw: bytes, cap: int, size: int | None = None) -> dict[str, Any]:
    """{"text" | "base64", "bytes", "truncated"}: text when the bytes are UTF-8 without binary control characters
    (a character cut at the cap is dropped), else base64."""
    head = raw[:cap]
    total = len(raw) if size is None else size
    truncated = total > len(head)
    if not BINARY.search(head):
        for cut in ((0, 1, 2, 3) if truncated else (0,)):
            try:
                return {"text": head[:len(head) - cut].decode("utf-8"), "bytes": total, "truncated": truncated}
            except UnicodeDecodeError:
                continue
    return {"base64": base64.b64encode(head).decode("ascii"), "bytes": total, "truncated": truncated}


def scrub(text: str, secret: str) -> str:
    text = str(text)
    return text.replace(secret, "***") if secret and len(secret) >= 4 else text


def upload_bytes(arguments: dict[str, Any], label: str) -> bytes:
    """The content of an upload: `content` (text) or `base64`, at most MAX_FILE_BYTES."""
    if arguments.get("base64"):
        try:
            data = base64.b64decode(str(arguments["base64"]), validate=True)
        except ValueError:
            raise ConnectorError(f"{label}: base64 is not valid base64", kind="invalid_input") from None
    else:
        data = str(arguments.get("content") or "").encode("utf-8")
    if len(data) > MAX_FILE_BYTES:
        raise ConnectorError(f"{label}: at most {MAX_FILE_BYTES:,} bytes per upload", kind="invalid_input")
    return data
