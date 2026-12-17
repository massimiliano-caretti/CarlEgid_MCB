"""
SEC-16b: proof that a request from this computer comes from this computer's own user (server.local_owner_proof).

Without it, a request whose peer is this computer (the loopback or one of its addresses, not a sandboxed process) is
the owner with no sign-in. Reverse proxies are handled by server.trusted_proxy (access_policy.forwarded_client), but a
tunnel that adds NO header (ssh -R, socat, a container's port forward) delivers every remote request from 127.0.0.1:
each one would be the owner. With the proof on, "this computer" is the owner only with something no remote client can
have:

  the key       a random key in <data_dir>/run/local_owner.key, readable by this computer's user only (0600; an
                owner-only ACL on Windows), made at the engine's first start, never logged and never sent anywhere but
                to this engine on the loopback. Local programs (the terminal client, the VS Code extension, the MCP
                server of the CLI, scripts) read it and send it as "X-CarlEgid-Local-Proof: <key>" (a program that
                has only an API key slot, e.g. a coding agent started by `carlegid start AGENT` on /v1, may send it
                as "Authorization: Bearer <key>").
  a session     the web interface cannot read files: the launcher (start_carlegid.sh, open_carlegid.sh, `python -m
                engine.launch open`) asks the engine, with the key, for a one-time code (valid CODE_TTL_S, used once)
                and opens the interface at #local_code=<code>; the interface trades it for a local session
                (POST /api/auth/local/session) and sends that as the same header (?local_proof= on the links and
                WebSockets the browser opens itself: GET, HEAD and WebSocket only, never the key itself). A session is
                signed with a secret derived from the key and ends SESSION_MAX_AGE_S after it was made, like an
                account's (SEC-5); a new key (rotate) ends them all.

Without a proof such a request is treated exactly like one from the local network: it needs an account, and only an
administrator account has the owner's powers. Sandboxed processes and forwarded clients are decided before, as before.

server.local_owner_proof: auto (default) = on with server.lan_access or a server.trusted_proxy (the profiles where
other devices can reach CarlEgid), off otherwise, so the personal setup is unchanged | on = always | off = never.

Cost: off, nothing (one attribute read); on, one SHA-256 of the header (key) or one HMAC (session) per request, the key
held in memory as its digest (read once at start, again only when rotated through the engine).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import stat
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

HEADER = "x-carlegid-local-proof"
QUERY = "local_proof"
CODE_FRAGMENT = "local_code"                      # the interface's address: <interface>/#local_code=<code>
KEY_FILE = Path("run") / "local_owner.key"
KEY_BYTES = 32
SESSION_PREFIX = "cels1."
SESSION_MAX_AGE_S = 30 * 24 * 3600               # like an account's session (user_store.SESSION_MAX_AGE)
CLOCK_SKEW_S = 60
CODE_TTL_S = 60.0
MAX_CODES = 16                                    # codes waiting to be used at once (the oldest is dropped)
MAX_PROOF_CHARS = 256
MODES = ("auto", "on", "off")
_SESSION_LABEL = b"carlegid local session v1"
_KEY_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


# ---------------------------------------------------------------------------
# The setting
# ---------------------------------------------------------------------------

def mode_of(server: Any) -> str:
    """server.local_owner_proof as auto | on | off (YAML reads a bare on / off as true / false; unknown = auto)."""
    value = getattr(server, "local_owner_proof", "auto")
    if value is True:
        return "on"
    if value is False:
        return "off"
    text = str(value or "auto").strip().lower()
    return {"true": "on", "yes": "on", "false": "off", "no": "off"}.get(text, text if text in MODES else "auto")


def is_required(server: Any) -> bool:
    """Is the proof asked? auto: only where other devices can reach CarlEgid (lan_access, or a trusted proxy)."""
    mode = mode_of(server)
    if mode != "auto":
        return mode == "on"
    return bool(getattr(server, "lan_access", False)) or bool(getattr(server, "trusted_proxy", None))


# ---------------------------------------------------------------------------
# The key file
# ---------------------------------------------------------------------------

def key_path(data_dir: str | os.PathLike) -> Path:
    return Path(data_dir) / KEY_FILE


def valid_key(text: str | None) -> bool:
    return bool(text) and 40 <= len(text) <= 128 and set(text) <= _KEY_CHARS


def read_key(data_dir: str | os.PathLike) -> str | None:
    """The key as the local programs read it; None when the file is missing, unreadable or not a key."""
    try:
        text = key_path(data_dir).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text if valid_key(text) else None


def _private(path: Path) -> bool:
    """A regular file of this user that nobody else may read (POSIX; on Windows its ACL is set when written)."""
    try:
        status = path.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(status.st_mode):
        return False
    if os.name == "nt":
        return True
    return status.st_uid == os.getuid() and not status.st_mode & 0o077


def write_new_key(data_dir: str | os.PathLike) -> str:
    """A new random key, written readable by this user only from its creation, replacing the old one at once."""
    from engine.core.platform.os_support import protect_secret_file

    path = key_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(KEY_BYTES)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.unlink(missing_ok=True)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                         | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write(key + "\n")
    try:
        protect_secret_file(temporary)
    except OSError as exc:                         # chmod already 0600 from the creation on POSIX
        logger.warning("Local owner key not restricted further: %s", exc)
    os.replace(temporary, path)
    return key


def ensure_key(data_dir: str | os.PathLike) -> str:
    """The key of this data folder, made when missing; a file others could read (or not a key) is replaced."""
    path = key_path(data_dir)
    if _private(path):
        existing = read_key(data_dir)
        if existing:
            return existing
    elif path.exists() or path.is_symlink():
        logger.warning("The local owner key %s could be read by others: a new one is made", path)
    return write_new_key(data_dir)


# ---------------------------------------------------------------------------
# The proof
# ---------------------------------------------------------------------------

def _digest(text: str) -> bytes:
    return hashlib.sha256(text.encode("utf-8", "replace")).digest()


class LocalProof:
    """The engine's side: is the proof asked, and does a presented value prove it (the key or a local session)?"""

    def __init__(self, key: str | None, required: bool):
        self.required = required
        self._codes: dict[bytes, float] = {}
        self._use(key)

    @classmethod
    def from_settings(cls, settings: Any) -> "LocalProof":
        """The engine's proof (create_app). The key is read once, only when the proof is asked."""
        required = is_required(settings.server)
        key = None
        if required:
            try:
                key = ensure_key(settings.paths.data_dir)
            except OSError as exc:                  # fail closed: no request of this computer is proven
                logger.error("Local owner key not available (%s): this computer needs a sign-in", exc)
        return cls(key, required)

    def _use(self, key: str | None) -> None:
        self._key_digest = _digest(key) if key else None
        self._session_secret = hmac.new(key.encode("ascii"), _SESSION_LABEL, hashlib.sha256).digest() if key else None
        self._codes.clear()

    @property
    def has_key(self) -> bool:
        return self._key_digest is not None

    def rotate(self, data_dir: str | os.PathLike) -> None:
        """A new key on disk and in memory: every local session and code ends, every program reads the new key."""
        self._use(write_new_key(data_dir))

    # ----- checks (every request of this computer when the proof is asked) ----- #

    def is_key(self, presented: str | None) -> bool:
        if not presented or self._key_digest is None or len(presented) > MAX_PROOF_CHARS:
            return False
        return hmac.compare_digest(_digest(presented), self._key_digest)

    def is_session(self, presented: str | None, now: float | None = None) -> bool:
        if not presented or self._session_secret is None or len(presented) > MAX_PROOF_CHARS \
                or not presented.startswith(SESSION_PREFIX):
            return False
        parts = presented[len(SESSION_PREFIX):].split(".")
        if len(parts) != 3 or not parts[0].isdigit():
            return False
        age = (time.time() if now is None else now) - int(parts[0])
        if age > SESSION_MAX_AGE_S or age < -CLOCK_SKEW_S:
            return False
        return hmac.compare_digest(parts[2], self._mac(f"{parts[0]}.{parts[1]}"))

    def proves(self, presented: str | None) -> bool:
        """The key itself, or a valid local session."""
        if presented and presented.startswith(SESSION_PREFIX):
            return self.is_session(presented)
        return self.is_key(presented)

    # ----- sessions and one-time codes ----- #

    def _mac(self, body: str) -> str:
        digest = hmac.new(self._session_secret or b"", body.encode("ascii", "replace"), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest[:24]).decode("ascii")

    def new_session(self, now: float | None = None) -> str:
        if self._session_secret is None:
            raise ValueError("no local owner key")
        body = f"{int(time.time() if now is None else now)}.{secrets.token_urlsafe(12)}"
        return f"{SESSION_PREFIX}{body}.{self._mac(body)}"

    def issue_code(self) -> str:
        now = time.monotonic()
        for digest in [found for found, expiry in self._codes.items() if expiry < now]:
            del self._codes[digest]
        while len(self._codes) >= MAX_CODES:
            del self._codes[next(iter(self._codes))]
        code = secrets.token_urlsafe(24)
        self._codes[_digest(code)] = now + CODE_TTL_S
        return code

    def redeem_code(self, code: str | None) -> bool:
        """True once for a code issued less than CODE_TTL_S ago; a code is gone after its first use, right or late."""
        if not code or len(code) > MAX_PROOF_CHARS:
            return False
        expiry = self._codes.pop(_digest(code), None)
        return expiry is not None and expiry >= time.monotonic()


def at_start(settings: Any) -> None:
    """The engine's start (engine/app/main.py): the key is made whatever server.local_owner_proof says, so the local
    programs always find it and switching the proof on later needs nothing more. No data folder: nothing to do."""
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    try:
        if data_dir is not None:
            ensure_key(data_dir)
    except OSError as exc:
        logger.warning("Local owner key not written: %s", exc)
    if is_required(settings.server):
        logger.info("Requests from this computer need the local owner proof (server.local_owner_proof)")
