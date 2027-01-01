"""
DESK-14's optional local interface for external clients (desktop_agent.client_interface, off by default): an MCP
client (`carlegid desktop mcp`), an editor through ACP (`/desktop` in `carlegid acp`) or a script of THIS computer uses
the chat's desktop session with the token the owner created for it in Settings, and only the scopes the owner granted it.
A separate HTTP surface (/api/desktop-clients/, engine/api/routes/system/desktop_capture.py), never the MCP server of
`carlegid mcp-serve` (engine/integrations/mcp_server.py: its NEVER_EXPOSED and its tools are unchanged). Imported on
use only (those routes and the owner's client routes, with the switch on), never at start-up.

  clients     <data_dir>/desktop_agent/desktop_clients.json (folder 700, file 600): name, the ONE chat it is bound to,
              its scopes, the SHA-256 of its token (the token itself is shown once, at creation, never stored or
              logged), created / last used. Revoked = deleted
  scopes      observe, status (the default: read only), locate, verify, history (read only too), annotate and act
              (only when the owner grants them). pause and stop are never refused to a client the owner trusted (a
              stop only takes power away). NEVER, whatever the scopes: approve a card, resume a pause or a stop, turn
              the chip on, pick the mode, change scopes (the owner's routes only)
  admit()     loopback only (127.0.0.0/8, ::1: never the network, never a request a proxy forwarded, never a process
              CarlEgid shut in its sandbox), a known token, the command in its scopes; every request, admitted or
              refused, is written to <data_dir>/desktop_agent/desktop_clients.log.jsonl (600; the token never)
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path

SCOPES = ("observe", "status", "locate", "verify", "history", "annotate", "act")
DEFAULT_SCOPES = ("observe", "status")
READ_ONLY_SCOPES = ("observe", "status", "locate", "verify", "history")
ALWAYS = ("pause", "stop")                # never refused to a client the owner trusted
NEVER = ("approve", "resume", "mode", "grant", "scopes", "confirm")
COMMAND_SCOPE = {"observe": "observe", "status": "status", "start": "status", "doctor": "status",
                 "capabilities": "status", "locate": "locate", "verify": "verify", "history": "history",
                 "annotate": "annotate", "act": "act"}
TOKEN_PREFIX = "cdc_"
MAX_CLIENTS = 32
MAX_NAME = 60
LOG_MAX_BYTES = 1_000_000                 # the log is rotated once at this size (one older file kept)
FILE, LOG = "desktop_clients.json", "desktop_clients.log.jsonl"
NOT_LOOPBACK = "the desktop client interface answers only programs of this computer (loopback), never the network"
NO_TOKEN = "a desktop client needs its own token, created by the owner in Settings > Desktop clients"
NEVER_WHY = ("no client approves a desktop card, resumes a pause, turns Desktop on, picks the mode or changes its own "
             "scopes: only the owner, in the CarlEgid window")

_LOCK = threading.Lock()


def _private_folder(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    return folder


def _write_private(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + f".{uuid.uuid4().hex[:8]}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def clean_scopes(scopes) -> list[str]:
    """Only known scopes, in their order; anything else is dropped (never a power named by the caller)."""
    wanted = {str(scope) for scope in (scopes or ())}
    return [scope for scope in SCOPES if scope in wanted]


class Registry:
    def __init__(self, folder: Path, clock=time.time):
        self.folder = Path(folder)
        self.path, self.log_path = self.folder / FILE, self.folder / LOG
        self.clock = clock

    # ---- storage
    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [entry for entry in (data.get("clients") or []) if isinstance(entry, dict) and entry.get("id")]

    def _save(self, clients: list[dict]) -> None:
        _private_folder(self.folder)
        _write_private(self.path, json.dumps({"version": 1, "clients": clients}, indent=1))

    @staticmethod
    def view(entry: dict) -> dict:
        """What the owner's Settings show: never the token nor its digest."""
        return {"id": entry["id"], "name": entry.get("name", ""), "chat_id": entry.get("chat_id", ""),
                "scopes": clean_scopes(entry.get("scopes")), "created": entry.get("created"),
                "last_used": entry.get("last_used")}

    # ---- the owner's routes
    def list(self) -> list[dict]:
        with _LOCK:
            return [self.view(entry) for entry in self._load()]

    def create(self, name: str, chat_id: str, scopes=DEFAULT_SCOPES) -> tuple[dict, str]:
        name = " ".join(str(name or "").split())[:MAX_NAME]
        if not name or not chat_id:
            raise ValueError("a desktop client needs a name and the chat it may use")
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        entry = {"id": uuid.uuid4().hex[:12], "name": name, "chat_id": str(chat_id), "scopes": clean_scopes(scopes),
                 "token_sha256": digest(token), "created": round(self.clock(), 3), "last_used": None}
        with _LOCK:
            clients = self._load()
            if len(clients) >= MAX_CLIENTS:
                raise ValueError(f"at most {MAX_CLIENTS} desktop clients: revoke one first")
            clients.append(entry)
            self._save(clients)
        return self.view(entry), token

    def update(self, client_id: str, scopes) -> dict | None:
        with _LOCK:
            clients = self._load()
            entry = next((item for item in clients if item["id"] == client_id), None)
            if entry is None:
                return None
            entry["scopes"] = clean_scopes(scopes)
            self._save(clients)
            return self.view(entry)

    def revoke(self, client_id: str) -> bool:
        with _LOCK:
            clients = self._load()
            kept = [item for item in clients if item["id"] != client_id]
            if len(kept) == len(clients):
                return False
            self._save(kept)
            return True

    # ---- a client's request
    def authenticate(self, token: str | None) -> dict | None:
        if not token or not token.startswith(TOKEN_PREFIX):
            return None
        wanted, found = digest(token), None
        with _LOCK:
            for entry in self._load():                    # every entry compared: the time says nothing
                if hmac.compare_digest(str(entry.get("token_sha256") or ""), wanted) and found is None:
                    found = entry
        return found

    def touch(self, client_id: str) -> None:
        with _LOCK:
            clients = self._load()
            for entry in clients:
                if entry["id"] == client_id:
                    entry["last_used"] = round(self.clock(), 3)
                    self._save(clients)
                    return

    def log(self, **fields) -> None:
        record = {"t": round(self.clock(), 3), **{key: value for key, value in fields.items() if value is not None}}
        with _LOCK:
            _private_folder(self.folder)
            try:
                if self.log_path.exists() and self.log_path.stat().st_size > LOG_MAX_BYTES:
                    os.replace(self.log_path, self.log_path.with_suffix(".1.jsonl"))
                descriptor = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError:
                pass                                      # a full disk never opens a door: the request was decided

    def read_log(self, limit: int = 50) -> list[dict]:
        try:
            lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, limit):]
        except OSError:
            return []
        found = []
        for line in lines:
            try:
                found.append(json.loads(line))
            except ValueError:
                continue
        return found


def registry(settings) -> Registry:
    return Registry(Path(settings.paths.data_dir) / "desktop_agent")


# --------------------------------------------------------------------------- #
# Admission of one request
# --------------------------------------------------------------------------- #

def loopback(host: str | None) -> bool:
    try:
        address = ipaddress.ip_address(str(host or ""))
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


def peer_refusal(request) -> str:
    """"" when the request comes straight from a program of this computer that CarlEgid did not sandbox."""
    from engine.security.auth.access_policy import FORWARDED_SCOPE_KEY, from_sandbox

    host = request.client.host if request.client else None
    if not loopback(host) or request.scope.get(FORWARDED_SCOPE_KEY):
        return NOT_LOOPBACK
    if from_sandbox(request):
        return "a program CarlEgid shut in its sandbox is never a desktop client"
    return ""


def bearer(request) -> str | None:
    value = request.headers.get("authorization") or ""
    return value[7:].strip() if value[:7].lower() == "bearer " else None


def scope_refusal(client: dict, command: str) -> str:
    """"" when this client may run this command; else why (403)."""
    if command in NEVER:
        return NEVER_WHY
    if command in ALWAYS:
        return ""
    needed = COMMAND_SCOPE.get(command)
    if needed is None:
        return f"unknown desktop command {command!r}"
    if needed not in clean_scopes(client.get("scopes")):
        return f"this client was not granted the {needed} scope: the owner grants it in Settings > Desktop clients"
    return ""


def admit(settings, request, command: str) -> tuple[dict | None, int, str]:
    """(the client, 0, "") when admitted; else (client or None, HTTP status, why). Logged either way."""
    books = registry(settings)
    why = peer_refusal(request)
    client = None if why else books.authenticate(bearer(request))
    status = 403 if why else 0
    if not why and client is None:
        status, why = 401, NO_TOKEN
    if not why:
        why = scope_refusal(client, command)
        status = 403 if why else 0
    books.log(client=client["id"] if client else None, name=client.get("name") if client else None,
              command=str(command)[:40], peer=(request.client.host if request.client else "")[:60],
              outcome="admitted" if not why else f"refused {status}", why=why[:200] if why else None)
    if not why:
        books.touch(client["id"])
    return client, status, why


def capabilities(client: dict) -> dict:
    """What the client may call: its scopes' commands and the always-allowed stops."""
    scopes = clean_scopes(client.get("scopes"))
    commands = [command for command, scope in COMMAND_SCOPE.items() if scope in scopes and command != "capabilities"]
    return {"name": client.get("name", ""), "chat_id": client.get("chat_id", ""), "scopes": scopes,
            "commands": commands + list(ALWAYS), "never": list(NEVER)}
