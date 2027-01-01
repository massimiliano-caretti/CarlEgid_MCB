"""
Secrets sealed at rest (2026-11-28, security review gap #8): the credentials CarlEgid keeps in <data>/secrets (bot
tokens, API keys, the MCP OAuth vault's master key...) are written AES-256-GCM sealed, under a key that lives OUTSIDE
the data folder, readable by the owner only:

    Linux    $XDG_CONFIG_HOME/carlegid/secrets.key (~/.config/carlegid/secrets.key)
    macOS    ~/Library/Application Support/CarlEgid/secrets.key
    Windows  %APPDATA%\\CarlEgid\\secrets.key
    CARLEGID_SECRETS_KEY_FILE overrides the place (the tests use their own)

So a copy of data/ (a backup, a synced folder, a stolen disk image of that folder alone) carries no readable
credential. Off by default (safety.seal_secrets, the switch in Settings > Backups): off, the files are written in clear
as before, and a sealed one is still read (its key is there) and written back in clear. Each sealed file is "carlegid-sealed:v1:" + base64(nonce + ciphertext), bound to its file name (a sealed
value moved under another name does not open). A file written before (plain text) is still read, and sealed the next
time it is saved (SecretStore.token seals it on the first read). A sealed file whose key is gone cannot be opened: it
reads as empty and is logged, never guessed.
"""

from __future__ import annotations

import base64
import logging
import os
import sys
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

PREFIX = "carlegid-sealed:v1:"
KEY_BYTES = 32
NONCE_BYTES = 12
_LOCK = threading.Lock()


def key_path() -> Path:
    override = os.environ.get("CARLEGID_SECRETS_KEY_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home()) / "CarlEgid" / "secrets.key"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CarlEgid" / "secrets.key"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "carlegid" / "secrets.key"


def _key(create: bool) -> bytes | None:
    path = key_path()
    with _LOCK:
        try:
            raw = path.read_bytes()
            key = base64.urlsafe_b64decode(raw.strip())
            if len(key) == KEY_BYTES:
                return key
            logger.warning("The secrets key %s is not %d bytes: not used", path, KEY_BYTES)
            return None
        except FileNotFoundError:
            if not create:
                return None
        except (OSError, ValueError) as exc:
            logger.warning("The secrets key %s cannot be read: %s", path, exc)
            return None
        key = os.urandom(KEY_BYTES)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(base64.urlsafe_b64encode(key))
        from engine.core.platform.os_support import protect_secret_file
        try:
            protect_secret_file(path)
        except OSError:
            pass
        logger.info("Created the secrets key %s (keep it with you: without it the sealed secrets cannot be read)", path)
        return key


_DERIVED: dict[tuple[str, str], bytes] = {}


def derived_key(purpose: str) -> bytes:
    """A key for one purpose (SEC-2: the audit chain's HMAC) derived from the secrets key, created when missing; kept
    in memory after the first read. RuntimeError when the secrets key cannot be read."""
    import hashlib
    import hmac

    cache_key = (str(key_path()), purpose)
    if cache_key not in _DERIVED:
        key = _key(create=True)
        if key is None:
            raise RuntimeError(f"the secrets key {key_path()} cannot be read")
        _DERIVED[cache_key] = hmac.new(key, purpose.encode("utf-8"), hashlib.sha256).digest()
    return _DERIVED[cache_key]


def forget_derived() -> None:
    """The derived keys read again (a test's own key file, a key replaced by the owner)."""
    _DERIVED.clear()


def is_sealed(text: str) -> bool:
    return text.startswith(PREFIX)


def seal(name: str, value: str) -> str:
    """The sealed form of `value`, bound to the file `name` (a new key is created on the first seal)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = _key(create=True)
    if key is None:
        raise OSError(f"the secrets key {key_path()} cannot be used")
    nonce = os.urandom(NONCE_BYTES)
    sealed = AESGCM(key).encrypt(nonce, value.encode("utf-8"), name.encode("utf-8"))
    return PREFIX + base64.urlsafe_b64encode(nonce + sealed).decode("ascii")


def unseal(name: str, text: str) -> str | None:
    """The value of a sealed text (None: no key, another key, another file name, or damaged)."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = _key(create=False)
    if key is None:
        logger.warning("A sealed secret (%s) cannot be opened: the secrets key %s is missing", name, key_path())
        return None
    try:
        blob = base64.urlsafe_b64decode(text[len(PREFIX):].strip())
        return AESGCM(key).decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], name.encode("utf-8")).decode("utf-8")
    except (ValueError, InvalidTag):
        logger.warning("A sealed secret (%s) does not open with the secrets key %s", name, key_path())
        return None


def enabled() -> bool:
    """safety.seal_secrets (off by default); False when the settings cannot be read."""
    try:
        from engine.core.settings import get_settings
        return bool(getattr(get_settings().safety, "seal_secrets", False))
    except Exception:  # noqa: BLE001 - a script without configuration: as before, in clear
        return False


def convert_folder(folder: Path, sealed: bool) -> dict[str, int]:
    """Every file of `folder` sealed (sealed=True) or opened back to clear text: {"changed", "kept", "failed"}."""
    from engine.core.platform.os_support import protect_secret_file

    counts = {"changed": 0, "kept": 0, "failed": 0}
    for path in sorted(Path(folder).iterdir()) if Path(folder).is_dir() else []:
        if not path.is_file() or path.name.startswith("."):
            continue
        try:
            text = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            counts["failed"] += 1
            continue
        if not text or is_sealed(text) == sealed:
            counts["kept"] += 1
            continue
        value = seal(path.name, text) if sealed else unseal(path.name, text)
        if value is None:
            counts["failed"] += 1
            continue
        temporary = path.with_name(f".{path.name}.tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(value)
        protect_secret_file(temporary)
        os.replace(temporary, path)
        counts["changed"] += 1
    return counts


__all__ = ["PREFIX", "convert_folder", "enabled", "is_sealed", "key_path", "seal", "unseal"]
