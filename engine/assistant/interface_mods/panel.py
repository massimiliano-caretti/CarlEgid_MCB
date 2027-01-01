"""
The "panel" kind of an interface mod (RG-9): one HTML page shown beside the chat (in a column of its own, never in or
over the message box), framed exactly like an AppliCE page: served by the engine under /a/ with the policy of an
artifact's page (engine/assistant/artifacts/serving.py: sandboxed, an opaque origin, no network, no frames, no
forms) and the runtime bridge first in its <head> (runtime/bridge.py: window.carlegid). The interface frames it with
sandbox="allow-scripts" and answers its bridge calls with interface_mods_bridge.js: only the reads its manifest
declares, nothing else (no ask, no storage, no publish, no connector, no write).

    /a/_mod/<account>/<name>/@<expiry>.<signature>/     the page; the key is signed with this engine's secret
                                                        (data/.interface_mods_key) over account, name and expiry

  READS                         what a panel may declare in its manifest's "reads": "todos" (the account's open
                                "To do for you" items, read only, as carlegid.db.list("todos"))
  check_html(html) -> str       the page; ValueError with the reason (empty, too large, not text)
  check_reads(raw) -> list      the declared reads, each one of READS; ValueError otherwise
  frame_path(settings, user_id, name)   the page's address with a fresh key (valid KEY_SECONDS)
  page(settings, rest)          (the page with the bridge, its scope for the policy) or None: anything else is 404
  todos(items)                  the to-do items as the bridge's db.list answer {"documents": [...], "next": None}
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

PREFIX = "_mod"                       # /a/_mod/...: never an artifact's id (those are hex ids)
FILE = "panel.html"
MAX_HTML = 200_000
READS = ("todos",)
KEY_SECONDS = 12 * 3600
KEY_STEP_SECONDS = 3600               # the expiry rounded up: every open within the hour gets the same address
TODO_FIELDS = ("title", "details", "priority", "due", "due_ts", "status", "created_at")
_ACCOUNT = re.compile(r"^[\w-]{1,80}$")
_KEY = re.compile(r"^(\d{1,12})\.([A-Za-z0-9_-]{32})$")


def check_html(html: Any) -> str:
    if not isinstance(html, str) or not html.strip():
        raise ValueError("a panel needs its page (html)")
    if len(html) > MAX_HTML:
        raise ValueError(f"the panel's page is larger than {MAX_HTML} characters")
    if "\x00" in html:
        raise ValueError("the panel's page is not text")
    return html


def check_reads(raw: Any) -> list[str]:
    if raw in (None, "", []):
        return []
    if not isinstance(raw, list) or len(raw) > len(READS):
        raise ValueError(f"reads: a list, each one of {', '.join(READS)}")
    reads = []
    for item in raw:
        if item not in READS:
            raise ValueError(f"reads: {str(item)[:40]} is not one of {', '.join(READS)}")
        if item not in reads:
            reads.append(item)
    return reads


def _secret(settings: Any) -> bytes:
    path = Path(settings.paths.data_dir) / ".interface_mods_key"
    data = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
    if len(data) < 32:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = secrets.token_bytes(32)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
    return data


def _signature(settings: Any, account: str, name: str, expires: int) -> str:
    digest = hmac.new(_secret(settings), f"{account}\n{name}\n{expires}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")[:32]


def frame_path(settings: Any, user_id: str | None, name: str, now: float | None = None) -> str:
    from engine.assistant.interface_mods.store import account

    start = (time.time() if now is None else now) + KEY_SECONDS
    expires = int(-(-start // KEY_STEP_SECONDS) * KEY_STEP_SECONDS)
    owner = account(user_id)
    return f"/a/{PREFIX}/{owner}/{name}/@{expires}.{_signature(settings, owner, name, expires)}/"


def page(settings: Any, rest: str, now: float | None = None) -> tuple[str, str] | None:
    """(the panel's page with window.carlegid first, its scope "_mod/<account>/<name>") for a valid address of a
    panel mod while interface.mods is on; None for anything else (an expired or wrong key, another kind, a path)."""
    from engine.assistant.artifacts.runtime import bridge
    from engine.assistant.interface_mods import store

    parts = str(rest or "").split("/")
    if not store.on(settings) or len(parts) != 4 or parts[3] or not parts[2].startswith("@"):
        return None
    owner, name, key = parts[0], parts[1], _KEY.match(parts[2][1:])
    if not (_ACCOUNT.match(owner) and store.NAME.match(name) and key):
        return None
    expires = int(key.group(1))
    if expires < (time.time() if now is None else now) or \
            not hmac.compare_digest(key.group(2).encode(), _signature(settings, owner, name, expires).encode()):
        return None
    folder = Path(settings.paths.data_dir) / owner / "mods" / name
    try:
        if store.read_manifest(folder).get("kind") != "panel":
            return None
        html = (folder / FILE).read_text(encoding="utf-8")
    except (OSError, ValueError, AttributeError):
        return None
    return bridge.inject(html, "panel"), f"{PREFIX}/{owner}/{name}"


def todos(items: list[dict]) -> dict:
    documents = [{"collection": "todos", "id": str(item.get("id") or ""),
                  "data": {field: item.get(field) for field in TODO_FIELDS}} for item in items if item.get("id")]
    return {"documents": documents, "next": None}
